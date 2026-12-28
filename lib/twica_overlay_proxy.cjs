// TwiCa overlay 用ローカルリバースプロキシ。
// TwiCa は X-Frame-Options: SAMEORIGIN を返すため、ゲームページへの iframe 直埋めが
// Chromium に拒否される。OBS ブラウザソースはトップレベルなので問題ないが、当環境の
// 直接配信は iframe 注入方式のため、同一オリジンのローカルプロキシ経由で
// X-Frame-Options/CSP を除去して表示する。Next.js の相対リソース・RSC リクエスト・
// WebSocket（https→wss 変換）も全て透過的に中継する。
const http = require('node:http');
const https = require('node:https');
const crypto = require('node:crypto');
const { URL } = require('node:url');

const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
const HTTP_UPSTREAM_TIMEOUT_MS = 20000;
const WS_HANDSHAKE_TIMEOUT_MS = 10000;
// HTML は head 末尾まで、CSS は透明化ルール追加のため本文をバッファする。
// 上限を超えた応答は書き換えずにそのまま流し、ローカルプロキシのメモリを固定化する。
const HTML_REWRITE_BUFFER_MAX_BYTES = 1024 * 1024;
const CSS_REWRITE_BUFFER_MAX_BYTES = 2 * 1024 * 1024;

// iframe 埋め込みを妨げるヘッダー。X-Frame-Options が主目的。
const STRIP_RESPONSE_HEADERS = new Set([
  'x-frame-options',
  'content-security-policy',
  'content-security-policy-report-only',
  'strict-transport-security',
  'upgrade-insecure-requests',
  'etag',
  'last-modified',
  'age',
  'expires',
  'vary',
]);

// HTML/CSS に追記（XFO 除去・透明化ルール）を行うため、キャッシュを無効化する。
// 特に CSS は静的ハッシュ付き URL で長期間キャッシュされるため、追記ルールが
// ライブ Chrome に届かない問題を防ぐ。
const NO_CACHE_HEADERS = {
  'cache-control': 'no-store, no-cache, must-revalidate',
  'pragma': 'no-cache',
};

// Next.js の静的 CSS はハッシュ付き URL でブラウザに長期間キャッシュされる。
// プロキシで CSS に透明化ルールを追記しても、ライブ Chrome が古いキャッシュを
// 読むと反映されない（CSS が空/未適用に見える）。HTML の <link> href に
// クエリを付与してキャッシュキーを変え、必ずプロキシ経由の新しい CSS を取得させる。
function bustCssLinkHref(html) {
  return String(html ?? '').replace(
    /(<link\b[^>]*rel=["']stylesheet["'][^>]*href=["'])([^"']+\.css)(["'])/gi,
    (m, pre, href, post) => `${pre}${href}${href.includes('?') ? '&' : '?'}twica=1${post}`,
  );
}

// クライアント→プロキシ間で意味を持たない hop-by-hop ヘッダー
const HOP_BY_HOP = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
]);

// TwiCa の body は白背景（var(--background)）を返すため、全画面 iframe で配信を覆ってしまう。
// Next.js は hydration 時に <head>/<body> を再構築するため、HTML への style/script 注入は
// 削除される。そこで、Next.js のグローバル CSS レスポンス自体に透明化ルールを追記する
// （同じ特異度なら後勝ち、!important で確実に上書き）。
const TRANSPARENT_CSS_RULE = '\nhtml,body{background:transparent !important;background-color:transparent !important;}\n';

function rewriteTwicaOverlayUrl(publicUrl, proxyPort) {
  if (!publicUrl) return '';
  const parsed = new URL(publicUrl);
  return `http://127.0.0.1:${proxyPort}${parsed.pathname}${parsed.search}`;
}

// origin-form `/path` だけを受け付ける。`//host/path` は URL パーサでは
// upstream とは別ホストへ解釈されうるため、中継先固定の reverse proxy では拒否する。
function resolveProxyTarget(requestUrl, upstreamBase) {
  if (typeof requestUrl !== 'string'
    || !requestUrl.startsWith('/')
    || requestUrl.startsWith('//')) {
    return null;
  }
  try {
    const target = new URL(requestUrl, upstreamBase);
    return target.origin === upstreamBase.origin ? target : null;
  } catch (_) {
    return null;
  }
}

// docich#8736 item9: バッファ済みチャンクの連続フラッシュなどで drain
// リスナーが多重登録され MaxListenersExceededWarning と多重 resume が
// 起きるのを防ぐ。ストリーム単位で pending を1つに制限する。
const drainPendingStreams = new WeakSet();

function writeWithBackpressure(source, destination, chunk) {
  if (destination.write(chunk)) return;
  source.pause();
  if (drainPendingStreams.has(destination)) return;
  drainPendingStreams.add(destination);
  destination.once('drain', () => {
    drainPendingStreams.delete(destination);
    source.resume();
  });
}

function indexOfAsciiCaseInsensitive(buffer, needle) {
  const lower = needle.toLowerCase();
  for (let i = 0; i + lower.length <= buffer.length; i += 1) {
    let matched = true;
    for (let j = 0; j < lower.length; j += 1) {
      let byte = buffer[i + j];
      if (byte >= 65 && byte <= 90) byte += 32;
      if (byte !== lower.charCodeAt(j)) {
        matched = false;
        break;
      }
    }
    if (matched) return i;
  }
  return -1;
}

// HTML は head 末尾までだけバッファして stylesheet link を書き換え、残りは
// ストリーミングする。`</head>` は ASCII なので、その直前で valid UTF-8 の
// マルチバイト文字が分断されることはなく、チャンク境界で文字を壊さない。
// `</head>` が無い小さなHTMLは完全な本文が揃ってから同じ書換えを行う。
function forwardHtmlRewrite(pres, res, log) {
  const chunks = [];
  const closeNeedle = '</head>';
  let bufferedBytes = 0;
  let scanTail = Buffer.alloc(0);
  let streamingRest = false;
  pres.on('data', (chunk) => {
    if (streamingRest) {
      writeWithBackpressure(pres, res, chunk);
      return;
    }
    // `</head>` がチャンクをまたぐことがあるため、直前最大6バイトと今回分だけを
    // 毎回走査する。全バッファをチャンクごとに連結すると O(n²) になるため避ける。
    const previousBufferedBytes = bufferedBytes;
    const tailBeforeBytes = scanTail.length;
    const scanWindow = Buffer.concat([scanTail, chunk]);
    const closeInWindow = indexOfAsciiCaseInsensitive(scanWindow, closeNeedle);
    chunks.push(chunk);
    bufferedBytes += chunk.length;
    scanTail = scanWindow.subarray(Math.max(0, scanWindow.length - closeNeedle.length + 1));
    if (closeInWindow >= 0) {
      const headEnd = previousBufferedBytes - tailBeforeBytes + closeInWindow + closeNeedle.length;
      const buffered = Buffer.concat(chunks);
      try {
        const head = buffered.subarray(0, headEnd).toString('utf8');
        writeWithBackpressure(pres, res, Buffer.from(bustCssLinkHref(head), 'utf8'));
      } catch (_) {
        log?.warn?.('twica proxy html rewrite failed');
        res.destroy();
        return;
      }
      if (headEnd < buffered.length) {
        writeWithBackpressure(pres, res, buffered.subarray(headEnd));
      }
      chunks.length = 0;
      streamingRest = true;
      return;
    }
    if (bufferedBytes > HTML_REWRITE_BUFFER_MAX_BYTES) {
      writeWithBackpressure(pres, res, Buffer.concat(chunks));
      chunks.length = 0;
      streamingRest = true;
    }
  });
  pres.on('end', () => {
    if (!streamingRest) {
      try {
        const body = Buffer.concat(chunks).toString('utf8');
        writeWithBackpressure(pres, res, Buffer.from(bustCssLinkHref(body), 'utf8'));
      } catch (_) {
        log?.warn?.('twica proxy html rewrite failed');
        res.destroy();
        return;
      }
    }
    res.end();
  });
}

// CSS は末尾へ透明化ルールを足す必要があるため完全な本文を待つ。上限超過時は
// 書換えを諦め、すでにバッファした分を raw bytes のまま流して以降は透過する。
function forwardBufferedRewrite(pres, res, rewriteBody, maxBytes, log, label) {
  const chunks = [];
  let bufferedBytes = 0;
  let passthrough = false;
  pres.on('data', (chunk) => {
    if (passthrough) {
      writeWithBackpressure(pres, res, chunk);
      return;
    }
    bufferedBytes += chunk.length;
    if (bufferedBytes > maxBytes) {
      passthrough = true;
      for (const buffered of chunks.splice(0)) {
        writeWithBackpressure(pres, res, buffered);
      }
      writeWithBackpressure(pres, res, chunk);
      return;
    }
    chunks.push(chunk);
  });
  pres.on('end', () => {
    if (passthrough) {
      res.end();
      return;
    }
    try {
      writeWithBackpressure(pres, res, rewriteBody(Buffer.concat(chunks)));
    } catch (e) {
      log?.warn?.(`twica proxy ${label} rewrite failed`);
      res.destroy();
      return;
    }
    res.end();
  });
}

async function startTwicaOverlayProxy({
  port,
  upstream,
  injectTransparentCss = true,
  log = console,
  httpTimeoutMs = HTTP_UPSTREAM_TIMEOUT_MS,
  wsHandshakeTimeoutMs = WS_HANDSHAKE_TIMEOUT_MS,
}) {
  const upstreamBase = new URL(upstream);
  const isTls = upstreamBase.protocol === 'https:';
  const client = isTls ? https : http;
  const server = http.createServer((req, res) => {
    const target = resolveProxyTarget(req.url, upstreamBase);
    if (!target) {
      req.resume();
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('invalid proxy target');
      return;
    }
    const headers = { ...req.headers };
    delete headers.host;
    delete headers.connection;
    // ブラウザは br/gzip 圧縮を要求する。上流（Cloudflare）が圧縮して返すと、
    // プロキシはデコードせずに書き換えるため HTML/CSS が壊れる。
    // 常に平文で取得してから書き換え・中継する。
    delete headers['accept-encoding'];
    const preq = client.request(
      {
        protocol: target.protocol,
        hostname: target.hostname,
        port: target.port || undefined,
        path: `${target.pathname}${target.search}`,
        method: req.method,
        headers,
      },
      (pres) => {
        const contentType = String(pres.headers['content-type'] || '').toLowerCase();
        const isHead = req.method === 'HEAD';
        const rewriteHtml = injectTransparentCss && !isHead && contentType.includes('text/html');
        const rewriteCss = injectTransparentCss && !isHead && contentType.includes('text/css');
        const outHeaders = {};
        for (const [name, value] of Object.entries(pres.headers)) {
          const lowerName = name.toLowerCase();
          if (HOP_BY_HOP.has(lowerName)) continue;
          if (STRIP_RESPONSE_HEADERS.has(lowerName)) continue;
          // 書換え本文は長さが変わるため Content-Length を無効化する。
          if (lowerName === 'content-length' && (rewriteHtml || rewriteCss)) continue;
          outHeaders[name] = value;
        }
        try {
          res.writeHead(pres.statusCode, { ...outHeaders, ...(injectTransparentCss ? NO_CACHE_HEADERS : {}) });
        } catch (_) {
          log?.warn?.('twica proxy writeHead failed');
          pres.destroy();
          res.destroy();
          return;
        }
        // クライアント切断時だけ上流応答を止める。正常終了済みの close では
        // 何も壊さない。
        res.on('close', () => {
          if (!res.writableFinished) pres.destroy();
        });
        pres.on('error', () => {
          log?.warn?.('twica proxy upstream response error');
          res.destroy();
        });
        if (rewriteHtml) {
          forwardHtmlRewrite(pres, res, log);
          return;
        }
        if (rewriteCss) {
          forwardBufferedRewrite(
            pres,
            res,
            (body) => Buffer.concat([body, Buffer.from(TRANSPARENT_CSS_RULE, 'utf8')]),
            CSS_REWRITE_BUFFER_MAX_BYTES,
            log,
            'css',
          );
          return;
        }
        pres.pipe(res);
      },
    );
    preq.setTimeout(httpTimeoutMs, () => {
      preq.destroy(new Error('twica upstream timeout'));
    });
    preq.on('error', () => {
      log?.warn?.('twica proxy upstream request error');
      if (res.destroyed) return;
      if (res.headersSent) {
        // docich#8736 item9: 送信済みの部分応答へエラー文字列を連結しない。
        res.destroy();
        return;
      }
      try {
        res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' });
      } catch (_) {}
      try {
        res.end('twica proxy upstream error');
      } catch (_) {}
    });
    res.on('close', () => {
      if (!res.writableFinished && !preq.destroyed) preq.destroy();
    });
    req.pipe(preq);
  });

  // WebSocket アップグレードの中継。ブラウザは ws://127.0.0.1:PORT へ接続し、
  // 上流（wss://）へヘッダーをそのまま転送して 101 を返す。
  server.on('upgrade', (req, clientSocket, head) => {
    const target = resolveProxyTarget(req.url, upstreamBase);
    if (!target) {
      clientSocket.destroy();
      return;
    }
    const headers = { ...req.headers };
    delete headers.host;
    headers.connection = 'Upgrade';
    headers.upgrade = 'websocket';
    let upgraded = false;
    let preq = null;
    clientSocket.on('error', () => {
      if (!upgraded) preq?.destroy();
      clientSocket.destroy();
    });
    clientSocket.on('close', () => {
      if (!upgraded) preq?.destroy();
    });
    preq = client.request({
      protocol: target.protocol,
      hostname: target.hostname,
      port: target.port || undefined,
      path: `${target.pathname}${target.search}`,
      method: 'GET',
      headers,
    });
    preq.setTimeout(wsHandshakeTimeoutMs, () => {
      preq.destroy(new Error('twica websocket handshake timeout'));
    });
    preq.on('response', (pres) => {
      // upgrade できなかった通常応答を握りつぶすとクライアントが待ち続ける。
      // WebSocket 確立前なので、両端を閉じて失敗を即座に確定させる。
      pres.destroy();
      clientSocket.destroy();
    });
    preq.on('upgrade', (pres, upstreamSocket, upstreamHead) => {
      upgraded = true;
      // request.setTimeout は同じ net.Socket に残る。101 確立後は長時間 idle が
      // 正常な WebSocket なので、ハンドシェイク用のタイムアウトを必ず解除する。
      upstreamSocket.setTimeout(0);
      if (clientSocket.destroyed) {
        upstreamSocket.destroy();
        return;
      }
      const accept = crypto
        .createHash('sha1')
        .update(`${req.headers['sec-websocket-key'] || ''}${WS_GUID}`)
        .digest('base64');
      // proxy はフレームを復号せず透過するだけなので、upstream が選択した
      // subprotocol/extensions もそのまま client へ返して end-to-end の契約を保つ。
      const negotiationHeaders = [];
      for (const name of ['sec-websocket-protocol', 'sec-websocket-extensions']) {
        const value = pres.headers[name];
        if (typeof value === 'string' && value) negotiationHeaders.push(`${name}: ${value}`);
        else if (Array.isArray(value) && value.length) negotiationHeaders.push(`${name}: ${value.join(', ')}`);
      }
      clientSocket.write(
        'HTTP/1.1 101 Switching Protocols\r\n'
        + 'Upgrade: websocket\r\n'
        + 'Connection: Upgrade\r\n'
        + `Sec-WebSocket-Accept: ${pres.headers['sec-websocket-accept'] || accept}\r\n`
        + (negotiationHeaders.length ? `${negotiationHeaders.join('\r\n')}\r\n` : '')
        + '\r\n',
      );
      if (upstreamHead && upstreamHead.length) upstreamSocket.unshift(upstreamHead);
      upstreamSocket.pipe(clientSocket);
      clientSocket.pipe(upstreamSocket);
      let tornDown = false;
      const teardown = () => {
        if (tornDown) return;
        tornDown = true;
        clientSocket.destroy();
        upstreamSocket.destroy();
      };
      for (const sock of [clientSocket, upstreamSocket]) {
        sock.on('error', teardown);
        sock.on('end', teardown);
        sock.on('close', teardown);
      }
    });
    preq.on('error', () => {
      log?.warn?.('twica proxy websocket upstream error');
      clientSocket.destroy();
    });
    try {
      if (head && head.length) preq.write(head);
      preq.end();
    } catch (_) {
      preq.destroy();
      clientSocket.destroy();
    }
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => resolve(server));
  });
  log?.log?.(`TwiCa overlay proxy on http://127.0.0.1:${port} -> ${upstreamBase.origin}`);
  return server;
}

module.exports = {
  rewriteTwicaOverlayUrl,
  startTwicaOverlayProxy,
};
