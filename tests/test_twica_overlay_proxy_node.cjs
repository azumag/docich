const { test } = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const net = require('node:net');
const crypto = require('node:crypto');
const {
  rewriteTwicaOverlayUrl,
  startTwicaOverlayProxy,
} = require('../lib/twica_overlay_proxy.cjs');

const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      resolve(server.address().port);
    });
  });
}

async function freePort() {
  const srv = http.createServer();
  const port = await listen(srv);
  await new Promise((resolve) => srv.close(resolve));
  return port;
}

test('rewriteTwicaOverlayUrl maps https public URL to local proxy preserving path and query', () => {
  assert.equal(
    rewriteTwicaOverlayUrl('https://twica.bluemoon.works/overlay/d1?pName=true', 18080),
    'http://127.0.0.1:18080/overlay/d1?pName=true',
  );
  assert.equal(rewriteTwicaOverlayUrl('', 18080), '');
});

test('proxy forwards path/query and strips X-Frame-Options and CSP', async () => {
  let seenPath = '';
  let seenSearch = '';
  let seenMethod = '';
  const upstream = http.createServer((req, res) => {
    seenPath = req.url.split('?')[0];
    seenSearch = req.url.split('?')[1] || '';
    seenMethod = req.method;
    res.writeHead(200, {
      'Content-Type': 'text/html; charset=utf-8',
      'X-Frame-Options': 'SAMEORIGIN',
      'Content-Security-Policy': "frame-ancestors 'self'",
      'Strict-Transport-Security': 'max-age=31536000',
      'X-Custom': 'kept',
    });
    res.end('<html>ok</html>');
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  const proxyPort = proxy.address().port;

  try {
    const res = await new Promise((resolve, reject) => {
      const preq = http.request(
        {
          host: '127.0.0.1',
          port: proxyPort,
          path: '/overlay/demo?pName=true',
          method: 'GET',
          headers: { Connection: 'close' },
          agent: false,
        },
        (pres) => {
          const chunks = [];
          pres.on('data', (c) => chunks.push(c));
          pres.on('end', () => {
            resolve({
              statusCode: pres.statusCode,
              headers: pres.headers,
              body: Buffer.concat(chunks).toString('utf8'),
            });
          });
        },
      );
      preq.on('error', reject);
      preq.end();
    });
    assert.equal(res.statusCode, 200);
    assert.equal(res.body, '<html>ok</html>');
    assert.equal(seenPath, '/overlay/demo');
    assert.equal(seenSearch, 'pName=true');
    assert.equal(seenMethod, 'GET');
    assert.equal(res.headers['x-frame-options'], undefined);
    assert.equal(res.headers['content-security-policy'], undefined);
    assert.equal(res.headers['strict-transport-security'], undefined);
    assert.equal(res.headers['x-custom'], 'kept');
    assert.match(res.headers['content-type'], /text\/html/);
  } finally {
    proxy.closeAllConnections?.();
    upstream.closeAllConnections?.();
    proxy.close();
    upstream.close();
  }
});

test('proxy relays WebSocket upgrade and echoes frames', async () => {
  const upstream = http.createServer();
  const upstreamSockets = new Set();
  upstream.on('upgrade', (req, socket) => {
    upstreamSockets.add(socket);
    socket.on('close', () => upstreamSockets.delete(socket));
    const accept = crypto
      .createHash('sha1')
      .update(`${req.headers['sec-websocket-key']}${WS_GUID}`)
      .digest('base64');
    socket.write(
      'HTTP/1.1 101 Switching Protocols\r\n'
      + 'Upgrade: websocket\r\n'
      + 'Connection: Upgrade\r\n'
      + `Sec-WebSocket-Accept: ${accept}\r\n`
      + (req.headers['sec-websocket-protocol'] ? `Sec-WebSocket-Protocol: ${req.headers['sec-websocket-protocol']}\r\n` : '')
      + '\r\n',
    );
    socket.on('data', (buf) => {
      // unmask the client frame and echo it back unmasked
      const b0 = buf[0];
      const opcode = b0 & 0x0f;
      const b1 = buf[1];
      const masked = (b1 & 0x80) !== 0;
      let len = b1 & 0x7f;
      let offset = 2;
      if (len === 126) {
        len = buf.readUInt16BE(2);
        offset = 4;
      } else if (len === 127) {
        len = Number(buf.readBigUInt64BE(2));
        offset = 10;
      }
      const mask = masked ? buf.subarray(offset, offset + 4) : null;
      offset += masked ? 4 : 0;
      const payload = Buffer.from(buf.subarray(offset, offset + len));
      if (mask) {
        for (let i = 0; i < payload.length; i += 1) payload[i] ^= mask[i % 4];
      }
      const header = Buffer.alloc(2);
      header[0] = 0x80 | opcode;
      header[1] = payload.length;
      socket.write(Buffer.concat([header, payload]));
    });
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
    wsHandshakeTimeoutMs: 30,
  });
  const proxyPort = proxy.address().port;

  const handshake = await new Promise((resolve, reject) => {
    const sock = net.connect(proxyPort, '127.0.0.1');
    const key = crypto.randomBytes(16).toString('base64');
    const expectedAccept = crypto
      .createHash('sha1')
      .update(`${key}${WS_GUID}`)
      .digest('base64');
    sock.on('connect', () => {
      sock.write(
        `GET /api/gacha/ws HTTP/1.1\r\n`
        + `Host: 127.0.0.1:${proxyPort}\r\n`
        + 'Upgrade: websocket\r\n'
        + 'Connection: Upgrade\r\n'
        + `Sec-WebSocket-Key: ${key}\r\n`
        + 'Sec-WebSocket-Version: 13\r\n'
        + 'Sec-WebSocket-Protocol: chat\r\n\r\n',
      );
    });
    let data = '';
    sock.on('data', (chunk) => {
      data += chunk.toString('latin1');
      if (data.includes('\r\n\r\n')) {
        sock.removeAllListeners('data');
        resolve({ sock, data, expectedAccept });
      }
    });
    sock.on('error', reject);
  });
  try {
    assert.match(handshake.data, /^HTTP\/1\.1 101 Switching Protocols/i);
    assert.ok(handshake.data.includes(handshake.expectedAccept));
    assert.match(handshake.data, /Sec-WebSocket-Protocol: chat\r\n/i);

    // 確立後の長時間 idle は正常なので、ハンドシェイク用 timeout が残っていないことを確認する。
    await new Promise((resolve) => setTimeout(resolve, 90));

    // masked text frame "hello"
    const payload = Buffer.from('hello');
    const mask = crypto.randomBytes(4);
    const masked = Buffer.from(payload);
    for (let i = 0; i < masked.length; i += 1) masked[i] ^= mask[i % 4];
    const frame = Buffer.concat([
      Buffer.from([0x81, 0x80 | payload.length]),
      mask,
      masked,
    ]);
    const echo = await new Promise((resolve, reject) => {
      let buf = Buffer.alloc(0);
      const onData = (chunk) => {
        buf = Buffer.concat([buf, chunk]);
        if (buf.length >= 7) {
          handshake.sock.removeListener('data', onData);
          resolve(buf.toString('utf8', 2));
        }
      };
      handshake.sock.on('data', onData);
      handshake.sock.write(frame);
      setTimeout(() => reject(new Error('ws echo timeout')), 3000);
    });
    assert.equal(echo, 'hello');
  } finally {
    handshake.sock.destroy();
    for (const sock of upstreamSockets) sock.destroy();
    upstreamSockets.clear();
    proxy.closeAllConnections?.();
    upstream.closeAllConnections?.();
    proxy.close();
    upstream.close();
  }
});

function closeServers(...servers) {
  for (const server of servers) {
    server.closeAllConnections?.();
    server.close();
  }
}

function requestHttp(port, path, method = 'GET') {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        path,
        method,
        headers: { Connection: 'close' },
        agent: false,
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({
          statusCode: res.statusCode,
          headers: res.headers,
          body: Buffer.concat(chunks).toString('utf8'),
        }));
      },
    );
    req.on('error', reject);
    req.end();
  });
}

function connectWebSocketish(port, path = '/ws') {
  const sock = net.connect(port, '127.0.0.1');
  sock.on('connect', () => {
    sock.write(
      `GET ${path} HTTP/1.1\r\n`
      + `Host: 127.0.0.1:${port}\r\n`
      + 'Upgrade: websocket\r\n'
      + 'Connection: Upgrade\r\n'
      + `Sec-WebSocket-Key: ${crypto.randomBytes(16).toString('base64')}\r\n`
      + 'Sec-WebSocket-Version: 13\r\n\r\n',
    );
  });
  return sock;
}

function waitSocketClose(sock, timeoutMs = 1000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('socket close timeout')), timeoutMs);
    sock.once('close', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

test('proxy rejects protocol-relative HTTP paths without contacting upstream', async () => {
  let upstreamHits = 0;
  const upstream = http.createServer((req, res) => {
    upstreamHits += 1;
    res.end('unexpected');
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  try {
    const res = await requestHttp(proxy.address().port, '//evil.example/overlay');
    assert.equal(res.statusCode, 400);
    assert.equal(upstreamHits, 0);
  } finally {
    closeServers(proxy, upstream);
  }
});

test('html rewrite keeps multibyte text intact across chunk boundaries', async () => {
  const html = '<html><head><link rel="stylesheet" href="/x.css"><title>あ</title></HEAD><body>字</body></html>';
  const bytes = Buffer.from(html, 'utf8');
  const relSplit = bytes.indexOf('stylesheet') - 2;
  const multibyteSplit = bytes.indexOf(Buffer.from('あ', 'utf8')) + 1;
  const headCloseSplit = bytes.indexOf('</HEAD>') + 3;
  const bodyMultibyteSplit = bytes.indexOf(Buffer.from('字', 'utf8')) + 1;
  const upstream = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.write(bytes.subarray(0, relSplit));
    res.write(bytes.subarray(relSplit, multibyteSplit));
    res.write(bytes.subarray(multibyteSplit, headCloseSplit));
    res.write(bytes.subarray(headCloseSplit, bodyMultibyteSplit));
    res.end(bytes.subarray(bodyMultibyteSplit));
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  try {
    const res = await requestHttp(proxy.address().port, '/');
    assert.equal(res.statusCode, 200);
    assert.equal(res.body, html.replace('/x.css', '/x.css?twica=1'));
    assert.ok(res.body.includes('あ'));
    assert.ok(res.body.includes('字'));
  } finally {
    closeServers(proxy, upstream);
  }
});

test('HEAD css responses are not injected with a body', async () => {
  const upstream = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/css' });
    res.end('body{color:red}');
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  const sock = net.connect(proxy.address().port, '127.0.0.1');
  try {
    const raw = await new Promise((resolve, reject) => {
      let data = '';
      sock.on('connect', () => {
        sock.write(`HEAD /x.css HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n`);
      });
      sock.on('data', (chunk) => { data += chunk.toString('utf8'); });
      sock.on('close', () => resolve(data));
      sock.on('error', reject);
    });
    assert.match(raw, /^HTTP\/1\.1 200/);
    assert.ok(!raw.includes('background:transparent'));
  } finally {
    sock.destroy();
    closeServers(proxy, upstream);
  }
});

test('upstream HTTP hang fails as 502 instead of hanging', async () => {
  const upstream = http.createServer(() => {});
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
    httpTimeoutMs: 30,
  });
  try {
    const started = Date.now();
    const res = await requestHttp(proxy.address().port, '/');
    assert.equal(res.statusCode, 502);
    assert.ok(Date.now() - started < 1000);
  } finally {
    closeServers(proxy, upstream);
  }
});

test('upstream non-101 websocket response closes the client instead of hanging', async () => {
  const upstream = http.createServer((req, res) => {
    res.writeHead(401, { 'Content-Type': 'text/plain' });
    res.end('unauthorized');
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  const sock = connectWebSocketish(proxy.address().port);
  try {
    await waitSocketClose(sock);
  } finally {
    sock.destroy();
    closeServers(proxy, upstream);
  }
});

test('websocket handshake timeout closes the client instead of hanging', async () => {
  const upstream = http.createServer(() => {});
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
    wsHandshakeTimeoutMs: 30,
  });
  const sock = connectWebSocketish(proxy.address().port);
  try {
    await waitSocketClose(sock);
  } finally {
    sock.destroy();
    closeServers(proxy, upstream);
  }
});

test('proxy rejects protocol-relative websocket paths without contacting upstream', async () => {
  let upstreamHits = 0;
  const upstream = http.createServer((req, res) => {
    upstreamHits += 1;
    res.end('unexpected');
  });
  const upstreamPort = await listen(upstream);
  const proxy = await startTwicaOverlayProxy({
    port: await freePort(),
    upstream: `http://127.0.0.1:${upstreamPort}`,
    log: { log() {}, warn() {} },
  });
  const sock = connectWebSocketish(proxy.address().port, '//evil.example/ws');
  try {
    await waitSocketClose(sock);
    assert.equal(upstreamHits, 0);
  } finally {
    sock.destroy();
    closeServers(proxy, upstream);
  }
});
