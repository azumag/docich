#!/usr/bin/env node
// tests/test_kick_chat_daemon.mjs - kick_chat_daemon.mjs の受信処理を、偽の realtime
// サーバに繋いで検証する。外部ネットワークには出ない。

import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import { once } from 'node:events';
import { pathToFileURL } from 'node:url';

const REPO_ROOT = path.resolve(import.meta.dirname, '..');
const DAEMON = path.join(REPO_ROOT, 'kick_chat_daemon.mjs');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const waitFor = async (predicate, timeoutMs = 8000) => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await sleep(50);
  }
  return false;
};

function acceptKey(key) {
  return crypto
    .createHash('sha1')
    .update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11')
    .digest('base64');
}

function encodeTextFrame(text) {
  return encodeFrame(Buffer.from(text, 'utf8'), 1);
}

function encodeFrame(payload, opcode = 1) {
  const len = payload.length;
  let header;
  if (len < 126) {
    header = Buffer.from([0x80 | opcode, len]);
  } else if (len < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | opcode;
    header[1] = 126;
    header.writeUInt16BE(len, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | opcode;
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(len), 2);
  }
  return Buffer.concat([header, payload]);
}

function attachClientFrameParser(sock, onText, onClose) {
  let buffer = Buffer.alloc(0);
  let fragments = [];
  let fragmentOpcode = 0;
  sock.on('data', (chunk) => {
    buffer = Buffer.concat([buffer, chunk]);
    for (;;) {
      if (buffer.length < 2) return;
      const b0 = buffer[0];
      const b1 = buffer[1];
      const fin = (b0 & 0x80) !== 0;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let length = b1 & 0x7f;
      let offset = 2;
      if (length === 126) {
        if (buffer.length < offset + 2) return;
        length = buffer.readUInt16BE(offset);
        offset += 2;
      } else if (length === 127) {
        if (buffer.length < offset + 8) return;
        length = Number(buffer.readBigUInt64BE(offset));
        offset += 8;
      }
      const maskLength = masked ? 4 : 0;
      if (buffer.length < offset + maskLength + length) return;
      let payload = buffer.subarray(offset + maskLength, offset + maskLength + length);
      if (masked) {
        const mask = buffer.subarray(offset, offset + 4);
        const unmasked = Buffer.alloc(length);
        for (let i = 0; i < length; i += 1) unmasked[i] = payload[i] ^ mask[i % 4];
        payload = unmasked;
      }
      buffer = buffer.subarray(offset + maskLength + length);

      if (opcode === 8) {
        onClose?.();
        continue;
      }
      if (opcode === 9) {
        sock.write(encodeFrame(payload, 10));
        continue;
      }
      if (opcode === 10) continue;
      if (opcode === 1 || opcode === 2) {
        if (fin) {
          if (opcode === 1) onText(payload.toString('utf8'));
        } else {
          fragmentOpcode = opcode;
          fragments = [payload];
        }
        continue;
      }
      if (opcode === 0) {
        fragments.push(payload);
        if (fin && fragmentOpcode === 1) onText(Buffer.concat(fragments).toString('utf8'));
        if (fin) {
          fragments = [];
          fragmentOpcode = 0;
        }
      }
    }
  });
}

function createRealtimeMock({ onHttp, onWebSocket, onWebSocketMessage }) {
  const server = http.createServer((req, res) => {
    let body = '';
    req.setEncoding('utf8');
    req.on('data', (chunk) => {
      body += chunk;
    });
    req.on('end', () => {
      try {
        onHttp?.(req, res, body);
      } catch (err) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: String(err?.message || err) }));
      }
    });
  });
  const sockets = new Set();
  const websockets = [];
  server.on('upgrade', (req, sock) => {
    sockets.add(sock);
    sock.on('close', () => sockets.delete(sock));
    sock.write(
      'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n' +
        `Sec-WebSocket-Accept: ${acceptKey(req.headers['sec-websocket-key'])}\r\n\r\n`,
    );
    const ws = {
      req,
      socket: sock,
      messages: [],
      send(obj) {
        sock.write(encodeTextFrame(typeof obj === 'string' ? obj : JSON.stringify(obj)));
      },
      close() {
        try {
          sock.write(encodeFrame(Buffer.alloc(0), 8));
          sock.end();
        } catch {
          /* already closed */
        }
      },
    };
    websockets.push(ws);
    attachClientFrameParser(
      sock,
      (text) => {
        ws.messages.push(text);
        onWebSocketMessage?.(ws, text);
      },
      () => {},
    );
    onWebSocket?.(ws);
  });
  return {
    server,
    sockets,
    websockets,
    async listen() {
      await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
      return server.address().port;
    },
    async close() {
      for (const sock of sockets) {
        try {
          sock.destroy();
        } catch {
          /* already closed */
        }
      }
      await new Promise((resolve) => server.close(() => resolve()));
    },
  };
}

function makeWorkDir(label) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `kick_daemon_test_${label}-`));
  const chatDir = path.join(dir, '.kick_chat');
  fs.mkdirSync(chatDir, { recursive: true });
  return { dir, chatDir, rawLog: path.join(chatDir, 'raw.log') };
}

function startDaemon(chatDir, extraEnv = {}, script = DAEMON) {
  const child = spawn('node', [script, 'testslug'], {
    cwd: REPO_ROOT,
    env: {
      ...process.env,
      KICK_CHAT_DIR: chatDir,
      CHAT_INGEST_OVERLAY_NOTIFY: '0',
      KICK_RECONNECT_INITIAL_SEC: '0.2',
      KICK_RECONNECT_MAX_SEC: '1',
      ...extraEnv,
    },
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  child.stderrText = '';
  child.stderr.on('data', (chunk) => {
    child.stderrText += chunk.toString();
  });
  return child;
}

async function stopDaemon(child) {
  if (!child || child.exitCode !== null) return;
  child.kill('SIGTERM');
  const exited = await Promise.race([
    once(child, 'exit').then(() => true),
    sleep(2000).then(() => false),
  ]);
  if (!exited && child.exitCode === null) {
    child.kill('SIGKILL');
    await Promise.race([once(child, 'exit'), sleep(1000)]);
  }
}

function rawLines(rawLog) {
  try {
    return fs.readFileSync(rawLog, 'utf8').split('\n').filter(Boolean);
  } catch {
    return [];
  }
}

function readState(chatDir) {
  return JSON.parse(fs.readFileSync(path.join(chatDir, 'daemon_state.json'), 'utf8'));
}

function pusherChat(id, username, slug, content, channel = 'chatrooms.999.v2', extraSender = {}) {
  return {
    event: 'App\\Events\\ChatMessageEvent',
    channel,
    data: JSON.stringify({ id, content, sender: { id: `uid-${slug}`, username, slug, ...extraSender } }),
  };
}

function centrifugoChat(id, username, slug, content, chatroomId = 999) {
  const event = 'App\\Events\\ChatMessageEvent';
  return {
    push: {
      channel: `chatrooms.${chatroomId}.v2`,
      pub: {
        data: {
          event,
          data: JSON.stringify({ id, content, sender: { id: `uid-${slug}`, username, slug } }),
        },
        tags: { event },
      },
    },
  };
}

async function testPusherOverrideCompatibility() {
  const work = makeWorkDir('pusher_override');
  let mock;
  let child;
  const subscribed = [];
  try {
    mock = createRealtimeMock({
      onWebSocket(ws) {
        ws.send({ event: 'pusher:connection_established', data: JSON.stringify({ socket_id: '1.1', activity_timeout: 120 }) });
      },
      onWebSocketMessage(ws, text) {
        let frame;
        try {
          frame = JSON.parse(text);
        } catch {
          return;
        }
        if (frame.event === 'pusher:subscribe') subscribed.push(frame.data?.channel);
      },
    });
    const port = await mock.listen();
    child = startDaemon(work.chatDir, {
      KICK_CHATROOM_ID: '999',
      KICK_PUSHER_URL_OVERRIDE: `ws://127.0.0.1:${port}/`,
    });

    assert.ok(await waitFor(() => mock.websockets.length > 0), 'daemon should connect to the pusher endpoint');
    assert.ok(await waitFor(() => subscribed.includes('chatrooms.999.v2')), 'daemon should subscribe to the chatroom');
    const socket = mock.websockets[0];
    await sleep(100);

    socket.send(pusherChat('m1', 'viewer1', 'viewer1', 'hello [emote:37226:KEKW] world'));
    // Nothing is sent to Kick, so the channel's own account is the broadcaster
    // commenting, not an echo. Dropping it lost real comments on 2026-08-26.
    socket.send(pusherChat('m2', 'DoCiAI', 'dociai', 'broadcaster comment'));
    socket.send(pusherChat('m1', 'viewer1', 'viewer1', 'hello [emote:37226:KEKW] world'));
    socket.send(pusherChat('m4', 'viewer2', 'viewer2', 'back`tick $(x) ;rm  spaced'));
    // 2026-09-17 に実測した広告スパム。受信段階で落ること。
    socket.send(pusherChat('m5', 'spam1', 'spam1', 'Kick viewbot, follower bot chat bot and more. Save 99% vs typical panels!'));
    socket.send(pusherChat('m6', 'spam2', 'spam2', 'Ad d me on d1s cord'));
    // #425: raw `di$c0rd` sanitizes to `dic0rd`; the filter sees the sanitized
    // form, so this lure must still be dropped and never persisted.
    socket.send(pusherChat('m12', 'spam4', 'spam4', 'Ad d me on di$c0rd'));
    // 2026-09-18 03:16 に実測した同系列の別文面 (末尾が宣伝違いでも先頭一致で落とす)。
    socket.send(pusherChat('m11', 'spam3', 'spam3', 'Kick viewbot, follower bot chat bot and more. Fair pricing, instant!'));
    // 難読化なしの普通の英文や URL はスパム判定しない。
    socket.send(pusherChat('m7', 'viewer3', 'viewer3', 'nice stream, check https://example.com/video'));
    socket.send(pusherChat('m8', 'viewer4', 'viewer4', 'Does this stream have a Discord server?'));
    socket.send(pusherChat('m9', 'viewer5', 'viewer5', 'Discordでゲームの攻略を話しています'));
    socket.send(pusherChat('m10', 'viewer6', 'viewer6', 'These viewbot ads are annoying, please block them.'));

    assert.ok(await waitFor(() => rawLines(work.rawLog).some((line) => line.startsWith('id=m10\t'))), 'normal discussion of Discord and spam should be received');
    await sleep(300);
    const lines = rawLines(work.rawLog);

    assert.equal(lines.length, 7, `expected exactly 7 kept lines, got ${lines.length}: ${JSON.stringify(lines)}`);
    assert.equal(
      lines[0],
      'id=m1\tuser-id=uid-viewer1\tlogin=viewer1\tdisplay=viewer1\tflags=\tviewer1: hello KEKW world',
      'emote markup becomes its bare name and stable identity stays on the same row',
    );
    assert.equal(
      lines[1],
      'id=m2\tuser-id=uid-dociai\tlogin=dociai\tdisplay=DoCiAI\tflags=\tDoCiAI: broadcaster comment',
      "the channel's own account is kept by default",
    );
    assert.equal(
      lines[2],
      'id=m4\tuser-id=uid-viewer2\tlogin=viewer2\tdisplay=viewer2\tflags=\tviewer2: backtick (x) rm spaced',
      'shell metacharacters are stripped and whitespace collapsed',
    );
    assert.equal(lines[3].split('\t').pop(), 'viewer3: nice stream, check https://example.com/video');
    assert.ok(lines.some((l) => l.endsWith('viewer4: Does this stream have a Discord server?')), 'plain Discord question is kept');
    assert.ok(lines.some((l) => l.endsWith('viewer5: Discordでゲームの攻略を話しています')), 'Japanese Discord mention is kept');
    assert.ok(lines.some((l) => l.endsWith('viewer6: These viewbot ads are annoying, please block them.')), 'complaining about viewbot ads is kept');

    // スパム4件は raw.log に現れず、daemon 自身の判断ログに記録される。
    const daemonLog = fs.readFileSync(path.join(work.chatDir, 'daemon.log'), 'utf8');
    assert.ok(/spam dropped \(author=spam1, reason=known-ad-template\)/.test(daemonLog), 'viewbot ad is dropped at ingest with a reason log');
    assert.ok(/spam dropped \(author=spam2, reason=known-ad-template\)/.test(daemonLog), 'obfuscated discord lure is dropped at ingest');
    assert.ok(/spam dropped \(author=spam3, reason=known-ad-template\)/.test(daemonLog), 'viewbot ad variant is dropped too');
    assert.ok(/spam dropped \(author=spam4, reason=known-ad-template\)/.test(daemonLog), 'sanitized di$c0rd lure is dropped at ingest');
    assert.equal(daemonLog.match(/spam dropped/g)?.length ?? 0, 4, 'exactly the four known ad templates are dropped');

    const state = readState(work.chatDir);
    assert.equal(state.provider, 'pusher');
    assert.equal(state.state, 'connected');
    assert.equal(state.chatroom_id, 999);
    assert.ok(state.last_connected_at, 'last_connected_at is recorded');
    assert.ok(state.last_subscribed_at, 'last_subscribed_at is recorded');
    assert.ok(state.last_message_at, 'last_message_at is recorded');
    assert.equal(state.consecutive_connect_failures, 0);
    assert.equal(state.last_error_code, null);
    console.log('  ok - Pusher override compatibility');
  } finally {
    await stopDaemon(child);
    await mock?.close();
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

async function testCentrifugoEndToEnd() {
  const work = makeWorkDir('centrifugo');
  let mock;
  let child;
  const apiCalls = { negotiation: [], auth: [] };
  const seen = { origin: null, connectToken: null, subscribeChannel: null, subscribeCount: 0, pong: false, refreshToken: null };
  try {
    mock = createRealtimeMock({
      onHttp(req, res, bodyText) {
        const url = new URL(req.url, 'http://localhost');
        if (req.method === 'GET' && url.pathname === '/api/v2/channels/testslug') {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ chatroom: { id: 999, chatable_id: 12345 } }));
          return;
        }
        if (req.method === 'POST' && url.pathname === '/api/v1/realtime/channels/12345/chat/connection') {
          const body = JSON.parse(bodyText);
          apiCalls.negotiation.push(body);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(
            JSON.stringify({
              data: {
                connections: [
                  {
                    provider: 'centrifugo',
                    credentials: { url: `ws://127.0.0.1:${mock.server.address().port}/centrifugo` },
                  },
                ],
                mode: 'websocket',
              },
              message: 'success',
            }),
          );
          return;
        }
        if (req.method === 'POST' && url.pathname === '/api/v1/realtime/auth/connection') {
          apiCalls.auth.push(JSON.parse(bodyText));
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ data: { token: `synthetic-guest-token-${apiCalls.auth.length}` } }));
          return;
        }
        res.writeHead(404, { 'Content-Type': 'application/json' });
        res.end('{}');
      },
      onWebSocketMessage(ws, text) {
        for (const line of text.split('\n')) {
          if (!line) continue;
          if (line === '{}') {
            seen.pong = true;
            continue;
          }
          let command;
          try {
            command = JSON.parse(line);
          } catch {
            continue;
          }
          if (command.connect) {
            seen.connectToken = command.connect.token; // secret-scan:allow -- synthetic protocol fixture
            ws.send({
              id: command.id,
              connect: { client: 'test-client', version: 'test', expires: true, ttl: 2, ping: 25, pong: true },
            });
          } else if (command.subscribe) {
            seen.subscribeChannel = command.subscribe.channel;
            seen.subscribeCount += 1;
            const messageId = `c${seen.subscribeCount}`;
            ws.send({ id: command.id, subscribe: {} });
            setTimeout(() => {
              ws.send('{}');
              ws.send(centrifugoChat(messageId, 'viewerC', 'viewerc', 'hello over centrifugo'));
            }, 60);
          } else if (command.refresh) {
            if (seen.refreshToken === null) seen.refreshToken = command.refresh.token; // secret-scan:allow -- synthetic protocol fixture
            ws.send({ id: command.id, refresh: { expires: true, ttl: 30 } });
          }
        }
      },
    });
    const port = await mock.listen();
    void port;

    child = startDaemon(work.chatDir, {
      KICK_CHANNEL_API_BASE_OVERRIDE: `http://127.0.0.1:${mock.server.address().port}/api/v2/channels`,
      KICK_WEB_API_BASE_OVERRIDE: `http://127.0.0.1:${mock.server.address().port}/api/v1`,
    });

    assert.ok(await waitFor(() => mock.websockets.length > 0), 'daemon should connect to the centrifugo endpoint');
    seen.origin = mock.websockets[0].req.headers.origin;
    assert.ok(
      await waitFor(() => rawLines(work.rawLog).some((line) => line.includes('viewerC: hello over centrifugo'))),
      `Centrifugo publication should reach raw.log; stderr=${child.stderrText}`,
    );
    assert.ok(await waitFor(() => seen.pong), 'client should answer the server ping with {}');
    assert.ok(await waitFor(() => seen.refreshToken !== null, 4000), 'client should refresh the Centrifugo token before TTL expiry');

    assert.equal(apiCalls.negotiation.length, 1);
    assert.deepEqual(apiCalls.negotiation[0].capabilities.accepted_providers, [{ provider: 'centrifugo' }]);
    assert.ok(apiCalls.auth.length >= 2, 'initial auth and refresh auth both call the token endpoint');
    assert.ok(apiCalls.auth.every((call) => call.client_id === apiCalls.negotiation[0].client.id), 'token refresh keeps the same client_id');
    assert.equal(seen.origin, 'https://kick.com');
    assert.equal(seen.connectToken, 'synthetic-guest-token-1');
    assert.equal(seen.refreshToken, 'synthetic-guest-token-2');
    assert.equal(seen.subscribeChannel, 'chatrooms.999.v2');

    mock.websockets[0].send({ push: { channel: 'chatrooms.999.v2', unsub: { code: 2500, reason: 'synthetic resubscribe request' } } });
    assert.ok(await waitFor(() => seen.subscribeCount >= 2, 3000), 'server unsub code 2500 should trigger one resubscribe');
    assert.ok(
      await waitFor(() => rawLines(work.rawLog).filter((line) => line.includes('viewerC: hello over centrifugo')).length >= 2, 3000),
      'chat should resume after the resubscribe',
    );

    const state = readState(work.chatDir);
    assert.equal(state.provider, 'centrifugo');
    assert.equal(state.state, 'connected');
    assert.equal(state.channel_id, 12345);
    assert.equal(state.chatroom_id, 999);
    assert.ok(state.last_connected_at, 'last_connected_at is recorded');
    assert.ok(state.last_subscribed_at, 'last_subscribed_at is recorded');
    assert.ok(state.last_message_at, 'last_message_at is recorded');
    assert.equal(state.consecutive_connect_failures, 0);
    assert.equal(state.last_error_code, null);

    const daemonLog = fs.readFileSync(path.join(work.chatDir, 'daemon.log'), 'utf8');
    assert.equal(daemonLog.includes('synthetic-guest-token'), false, 'guest token must not be logged');
    console.log('  ok - Centrifugo negotiation/auth/connect/subscribe/ping/refresh/resubscribe/message');
  } finally {
    await stopDaemon(child);
    await mock?.close();
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

async function testCentrifugoFailureFallsBackToDynamicPusher(failureMode = 'auth') {
  const work = makeWorkDir('dynamic_pusher');
  let mock;
  let child;
  const negotiationProviders = [];
  const authStatuses = [];
  const pusherSubscriptions = [];
  try {
    mock = createRealtimeMock({
      onWebSocket(ws) {
        if (ws.req.url.startsWith('/pusher/')) {
          ws.send({ event: 'pusher:connection_established', data: JSON.stringify({ socket_id: '9.9', activity_timeout: 120 }) });
        }
      },
      onHttp(req, res, bodyText) {
        const url = new URL(req.url, 'http://localhost');
        if (req.method === 'GET' && url.pathname === '/api/v2/channels/testslug') {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ chatroom: { id: 999, chatable_id: 12345 } }));
          return;
        }
        if (req.method === 'POST' && url.pathname === '/api/v1/realtime/channels/12345/chat/connection') {
          const body = JSON.parse(bodyText);
          const providers = body.capabilities.accepted_providers.map((item) => item.provider);
          negotiationProviders.push(providers);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          if (providers[0] === 'centrifugo') {
            res.end(
              JSON.stringify({
                data: {
                  connections: [
                    { provider: 'centrifugo', credentials: { url: `ws://127.0.0.1:${mock.server.address().port}/centrifugo` } },
                  ],
                },
              }),
            );
          } else {
            res.end(
              JSON.stringify({
                data: {
                  connections: [{ provider: 'pusher', credentials: { app_key: 'synthetic-app-key', cluster: 'local' } }],
                },
              }),
            );
          }
          return;
        }
        if (req.method === 'POST' && url.pathname === '/api/v1/realtime/auth/connection') {
          if (failureMode === 'auth') {
            authStatuses.push(500);
            res.writeHead(500, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ error: 'synthetic auth failure' }));
          } else {
            authStatuses.push(200);
            res.writeHead(200, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ data: { token: 'synthetic-centrifugo-token' } })); // secret-scan:allow -- synthetic protocol fixture
          }
          return;
        }
        res.writeHead(404, { 'Content-Type': 'application/json' });
        res.end('{}');
      },
      onWebSocketMessage(ws, text) {
        let frame;
        try {
          frame = JSON.parse(text);
        } catch {
          return;
        }
        if (frame.connect && failureMode === 'subscribe') {
          ws.send({ id: frame.id, connect: { client: 'test-client', expires: false, ping: 25, pong: true } });
          return;
        }
        if (frame.subscribe && failureMode === 'subscribe') {
          ws.send({ id: frame.id, error: { code: 109, message: 'synthetic subscribe token expiry', temporary: true } });
          return;
        }
        if (frame.event === 'pusher:subscribe') {
          pusherSubscriptions.push({ channel: frame.data?.channel, path: ws.req.url });
          ws.send(pusherChat('p1', 'viewerP', 'viewerp', 'dynamic pusher fallback works'));
        }
      },
    });
    const port = await mock.listen();

    child = startDaemon(work.chatDir, {
      KICK_CHANNEL_API_BASE_OVERRIDE: `http://127.0.0.1:${port}/api/v2/channels`,
      KICK_WEB_API_BASE_OVERRIDE: `http://127.0.0.1:${port}/api/v1`,
      KICK_PUSHER_WS_URL_TEMPLATE: `ws://127.0.0.1:${port}/pusher/{cluster}/{app_key}`,
    });

    assert.ok(
      await waitFor(() => rawLines(work.rawLog).some((line) => line.includes('viewerP: dynamic pusher fallback works'))),
      `dynamic Pusher fallback should receive chat; stderr=${child.stderrText}`,
    );

    assert.deepEqual(negotiationProviders.slice(0, 2), [['centrifugo'], ['pusher']]);
    assert.equal(authStatuses.length, 1);
    assert.equal(authStatuses[0], failureMode === 'auth' ? 500 : 200);
    assert.equal(pusherSubscriptions.length, 1);
    assert.equal(pusherSubscriptions[0].channel, 'chatrooms.999.v2');
    assert.ok(pusherSubscriptions[0].path.includes('/pusher/local/synthetic-app-key'), 'dynamic app_key/cluster are used in the websocket URL');

    const state = readState(work.chatDir);
    assert.equal(state.provider, 'pusher');
    assert.equal(state.state, 'connected');
    assert.ok(state.last_connected_at);
    assert.ok(state.last_subscribed_at);
    assert.ok(state.last_message_at);
    assert.equal(state.consecutive_connect_failures, 0);
    assert.equal(state.last_error_code, null);
    const daemonLog = fs.readFileSync(path.join(work.chatDir, 'daemon.log'), 'utf8');
    assert.ok(daemonLog.includes('Pusher dynamic fallback'), 'fallback is explicitly logged');
    console.log(`  ok - Centrifugo ${failureMode} failure falls back to dynamic Pusher`);
  } finally {
    await stopDaemon(child);
    await mock?.close();
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

async function testPusherAuthErrorClassification() {
  const work = makeWorkDir('pusher_auth_error');
  let mock;
  let child;
  try {
    mock = createRealtimeMock({
      onWebSocket(ws) {
        ws.send({ event: 'pusher:connection_established', data: JSON.stringify({ socket_id: '4.4', activity_timeout: 120 }) });
      },
      onWebSocketMessage(ws, text) {
        let frame;
        try {
          frame = JSON.parse(text);
        } catch {
          return;
        }
        if (frame.event === 'pusher:subscribe' && !ws.errorSent) {
          ws.errorSent = true;
          setTimeout(() => {
            ws.send({ event: 'pusher:error', data: JSON.stringify({ code: 4001, message: 'synthetic app key rejected' }) });
          }, 30);
        }
      },
    });
    const port = await mock.listen();
    child = startDaemon(work.chatDir, {
      KICK_CHATROOM_ID: '999',
      KICK_PUSHER_URL_OVERRIDE: `ws://127.0.0.1:${port}/`,
    });

    const degradedState = () => {
      try {
        const state = readState(work.chatDir);
        return state.state === 'reconnecting' && state.last_error_code === 4001;
      } catch {
        return false;
      }
    };
    assert.ok(await waitFor(degradedState), `4001 should be recorded in daemon_state; stderr=${child.stderrText}`);
    const state = readState(work.chatDir);
    assert.equal(state.provider, 'pusher');
    assert.ok(state.consecutive_connect_failures >= 1, 'auth failure increments consecutive_connect_failures');
    const daemonLog = fs.readFileSync(path.join(work.chatDir, 'daemon.log'), 'utf8');
    assert.ok(
      /upstream\/auth error \(provider=pusher, code=4001\)/.test(daemonLog),
      '4001 is explicitly classified as upstream/auth',
    );
    console.log('  ok - Pusher 4001 upstream/auth classification');
  } finally {
    await stopDaemon(child);
    await mock?.close();
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

function writeMonitorState(chatDir, stateSinceIso) {
  fs.writeFileSync(path.join(chatDir, 'daemon.pid'), `${process.pid}\n`);
  fs.writeFileSync(path.join(chatDir, 'raw.log'), '');
  fs.writeFileSync(path.join(chatDir, 'last_offset'), '0\n');
  fs.writeFileSync(
    path.join(chatDir, 'daemon_state.json'),
    JSON.stringify(
      {
        slug: 'testslug',
        pid: process.pid,
        state: 'reconnecting',
        state_since: stateSinceIso,
        updated_at: stateSinceIso,
        provider: 'centrifugo',
        chatroom_id: 999,
        channel_id: 12345,
        last_connected_at: null,
        last_subscribed_at: null,
        last_message_at: null,
        consecutive_connect_failures: 4,
        last_error_code: 4001,
      },
      null,
      1,
    ) + '\n',
  );
}

function testDegradedMonitoring() {
  const work = makeWorkDir('monitoring');
  try {
    const old = new Date(Date.now() - 10 * 60 * 1000).toISOString();
    writeMonitorState(work.chatDir, old);
    const env = {
      ...process.env,
      KICK_CHAT_DIR: work.chatDir,
      KICK_CHAT_DEGRADED_AFTER_SEC: '180',
      KICK_CHAT_ENABLED: '1',
      DOCICH_ROOT: path.join(REPO_ROOT, 'tests', 'fixtures', 'docich'),
    };
    const status = spawnSync('bash', ['./kick_chat.sh', 'status'], {
      cwd: REPO_ROOT,
      env,
      encoding: 'utf8',
      timeout: 10000,
    });
    assert.equal(status.status, 0, status.stderr);
    assert.ok(status.stdout.includes('health=DEGRADED'), `kick_chat.sh status should report DEGRADED: ${status.stdout}`);
    assert.ok(status.stdout.includes('state=reconnecting'), 'status includes daemon_state state');
    assert.ok(status.stdout.includes('provider=centrifugo'), 'status includes provider');

    const zshProbe = spawnSync('zsh', ['-c', 'print ok'], { encoding: 'utf8' });
    if (zshProbe.status === 0 && fs.existsSync(path.join(REPO_ROOT, 'show_status.sh'))) {
      const show = spawnSync('zsh', ['./show_status.sh', '--once'], {
        cwd: REPO_ROOT,
        env,
        encoding: 'utf8',
        timeout: 10000,
      });
      assert.equal(show.status, 0, show.stderr);
      const kickSection = show.stdout.split('KICK')[1]?.split('ROLLBACKS')[0] || '';
      assert.ok(kickSection.includes('DEGRADED'), `show_status Kick section should report DEGRADED: ${kickSection}`);
      assert.ok(kickSection.includes('err=4001'), `show_status Kick section should include the last upstream error: ${kickSection}`);
    } else {
      console.log('  note - zsh or show_status.sh unavailable; show_status.sh execution check skipped');
    }

    const recent = new Date(Date.now() - 10 * 1000).toISOString();
    writeMonitorState(work.chatDir, recent);
    const fresh = spawnSync('bash', ['./kick_chat.sh', 'status'], {
      cwd: REPO_ROOT,
      env,
      encoding: 'utf8',
      timeout: 10000,
    });
    assert.equal(fresh.status, 0, fresh.stderr);
    assert.ok(!fresh.stdout.includes('health=DEGRADED'), 'short reconnecting state is not yet DEGRADED');
    assert.ok(fresh.stdout.includes('health=CONNECTING'), 'short reconnecting state remains CONNECTING');
    console.log('  ok - daemon_state DEGRADED monitoring in kick_chat.sh/show_status.sh');
  } finally {
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

// 時計を注入した detector を作り、sanitize 後の本文と生本文に同じ文を渡して判定する
// (daemon と同じく層1・層5のあとに層2・層3)。
function makeDetector(api, cfg = {}, deps = {}) {
  const clock = { ms: 1_000_000 };
  const detector = api.createSpamDetector(cfg, { now: () => clock.ms, ...deps });
  const send = (uid, text) =>
    detector.classifyContent({ message: text })?.reason ??
    detector.classifyBehavior({ authorKey: `uid:${uid}`, content: text })?.reason ??
    null;
  return { detector, clock, send };
}

async function testSpamDetectorUnit() {
  const work = makeWorkDir('spam_unit');
  const previousChatDir = process.env.KICK_CHAT_DIR;
  try {
    // import は接続も signal 登録もしないこと。
    process.env.KICK_CHAT_DIR = work.chatDir;
    const sigterm = process.listenerCount('SIGTERM');
    const api = await import(pathToFileURL(DAEMON).href);
    assert.equal(process.listenerCount('SIGTERM'), sigterm, 'import must not install signal handlers');
    await sleep(100);
    assert.equal(fs.existsSync(path.join(work.chatDir, 'daemon.log')), false, 'import must not start the daemon');
    assert.equal(fs.existsSync(work.rawLog), false, 'import must not create raw.log');

    const content = (text, cfg) => makeDetector(api, cfg).detector.classifyContent({ message: text })?.reason ?? null;

    // 層1: 既存2種。難読化は sanitize 後の形で届く。content スイッチでは止まらない。
    for (const text of [
      'Kick viewbot, follower bot chat bot and more. Save 99% vs typical panels!',
      'Kick viewbot, follower bot chat bot and more. Fair pricing, instant!',
      'Ad d me on d1s cord',
      'Ad d me on dic0rd',
    ]) {
      assert.equal(content(text), 'known-ad-template', text);
      assert.equal(content(text, { contentEnabled: false }), 'known-ad-template', text);
    }

    // viewbot-sales: bot 名の近くの商取引語、または viewers/followers の販売文句。
    for (const text of [
      'Best viewbot, cheap pricing, instant delivery',
      'cheap follow bot here',
      'promo v1ewbot today',
      'viewbot, save 99% today',
      'Buy viewers!',
      'cheap viewbot!!',
      'buy v!ewbots',
      'Buy viewers at example dot com',
      'Cheap v1ewers and followers',
      'followers, SMM panel',
      'real viewers save 50% today',
      'ＢＵＹ　ｆｏｌｌｏｗｅｒｓ',
    ]) {
      assert.equal(content(text), 'viewbot-sales', text);
      assert.equal(content(text, { contentEnabled: false }), null, text);
    }
    assert.equal(content(`buy viewers ${'x'.repeat(200)}`), null, 'long text is out of scope for viewbot-sales');

    // dm-lure: 文頭の勧誘かつ短文。
    // `dicord` は `di$cord` が sanitize された形。
    for (const text of [
      'DM me on telegram for more',
      'message me via whatsapp',
      'hit me on dicord now',
      'contact me at insta',
      'Message me on Instagram for details',
      'DM me on d1s cord',
      'DM me on t e l e g r a m now',
      'message me via whats app',
    ]) {
      assert.equal(content(text), 'dm-lure', text);
    }
    assert.equal(content(`dm me on telegram ${'x'.repeat(60)}`), null, 'long text is out of scope for dm-lure');
    assert.equal(content('you can dm me on telegram'), null, 'lure must start the message');
    assert.equal(content('Message me on Insta360 firmware'), null, 'service prefix inside another word is not dm-lure');
    assert.equal(content('"DM me on telegram" is spam'), null, 'quoted spam report is not dm-lure');
    assert.equal(content('「DM me on telegram」ってスパム来た'), null, 'Japanese quoted spam report is not dm-lure');

    // gfx-sales は既定 OFF。
    const gfxAds = ['I design logo and overlay, cheap price, DM me', 'we make emotes, commission open', 'Banner design portfolio here'];
    for (const text of gfxAds) {
      assert.equal(content(text), null, `gfx rule is off by default: ${text}`);
      assert.equal(content(text, { gfxRuleEnabled: true }), 'gfx-sales', text);
    }

    // 陰性 (#428 の回帰防止)。gfx を ON にしても落ちないこと。
    const normal = [
      'hello KEKW world',
      'broadcaster comment',
      'backtick (x) rm spaced',
      'nice stream, check https://example.com/video',
      'Does this stream have a Discord server?',
      'Discordでゲームの攻略を話しています',
      'These viewbot ads are annoying, please block them.',
      'the chatbot replies instantly',
      'is this chatbot free?',
      'this chatbot is the best',
      'will the viewbot be stopped?',
      'the followers panel is broken',
      'can you add a panel for top followers?',
      'I hope your viewers grow!',
      "Let's grow our followers",
      'the overlay looks great',
      'I love the emote design',
      'how did you make that banner?',
      // 商取引語と viewers/followers/viewbot が離れているだけの通常会話・苦情。
      'hi viewers! is this game cheap on steam?',
      'I will buy this game, viewers should too',
      'followers here, the price of eggs is crazy',
      'thanks followers, there is a discount on steam today',
      'Buy the DLC viewers, it is on discount',
      'please promote this to your followers',
      'this mmm followers',
      'These viewbots are cheap tricks',
      'viewbot ban when? what is the price of that',
      'Please don’t buy viewbots.',
      'Don’t buy followers; it hurts the channel.',
      'Never buy cheap followers',
      'That game is cheap! Please don’t buy viewbots. Viewbots ruin chat.',
      'Message me on Insta360 firmware',
      '"DM me on telegram" is spam',
    ];
    for (const text of normal) {
      assert.equal(content(text), null, text);
      assert.equal(content(text, { gfxRuleEnabled: true }), null, text);
    }

    // author-repeat: 同じ文は3回まで。窓が切れれば戻る。
    {
      const { send, clock } = makeDetector(api);
      assert.deepEqual([1, 2, 3, 4].map(() => send('a', 'すごい')), [null, null, null, 'author-repeat']);
      clock.ms += 61_000;
      assert.equal(send('a', 'すごい'), null);
      const other = makeDetector(api);
      assert.deepEqual([1, 2, 3].map(() => other.send('b', 'nice')), [null, null, null]);
      other.clock.ms += 61_000;
      assert.equal(other.send('b', 'nice'), null);
    }

    // author-burst: 10秒に8件まで。エモートだけ・記号だけの投稿も数える。
    for (const make of [(i) => `message number ${i}`, () => '[emote:1:KEKW] [emote:1:KEKW]', () => '!!!']) {
      const { send, clock } = makeDetector(api);
      const results = Array.from({ length: 9 }, (_, i) => send('a', make(i)));
      assert.deepEqual(results, [...Array(8).fill(null), 'author-burst'], make(0));
      clock.ms += 11_000;
      assert.equal(send('a', make(9)), null);
    }

    // 窓は既定の単調時計で測る。壁時計が飛んで戻っても、1分に1件の投稿は連投にならない。
    {
      const base = Date.parse('2026-01-01T00:00:00Z');
      let monotonicMs = 1_000;
      let wallMs = base;
      // 後始末の delete が本来の now に戻せる前提。
      assert.equal(Object.hasOwn(performance, 'now'), false);
      performance.now = () => monotonicMs;
      try {
        const detector = api.createSpamDetector({}, { wallNow: () => wallMs });
        for (let i = 1; i <= 20; i += 1) {
          monotonicMs += 60_000;
          wallMs = base + i * 60_000 + (i % 2 ? 3_600_000 : 0);
          assert.equal(detector.classifyBehavior({ authorKey: 'uid:a', content: `message number ${i}` }), null, `post ${i}`);
        }
        // 表示する時刻は壁時計。
        assert.equal(detector.stats().since, new Date(base).toISOString());
        wallMs = base + 7_200_000;
        detector.classifyContent({ message: 'buy viewers' });
        assert.equal(detector.stats().last_dropped_at, new Date(wallMs).toISOString());
      } finally {
        delete performance.now;
      }
    }

    // 誤設定の下限: 0 や 1 を渡しても1件目は落とさない。
    {
      const text = 'follow me for free viewers now';
      const repeat = makeDetector(api, { repeatMax: 0, maxAuthors: 0, burstEnabled: false });
      assert.deepEqual([1, 2].map(() => repeat.send('a', text)), [null, 'author-repeat']);
      assert.equal(repeat.detector.size().authors, 1);
      const burst = makeDetector(api, { burstMax: 0, repeatEnabled: false });
      assert.deepEqual([1, 2].map(() => burst.send('a', text)), [null, 'author-burst']);
      const flood = makeDetector(api, { floodMinAuthors: 1, floodMinDistinctChars: 0, floodMinLen: 0, maxKeys: 0 });
      assert.deepEqual(['a', 'b'].map((uid) => flood.send(uid, text)), [null, 'cross-account-flood']);
    }

    // cross-account-flood: 5人目以降。同じ投稿者は1人と数える。
    {
      const flood = 'follow me for free viewers now';
      const { send, clock } = makeDetector(api);
      assert.deepEqual(
        [1, 2, 3, 4, 5, 6].map((i) => send(i, flood)),
        [null, null, null, null, 'cross-account-flood', 'cross-account-flood'],
      );
      clock.ms += 31_000;
      assert.equal(send(7, flood), null, 'flood window expires');

      const solo = makeDetector(api);
      assert.deepEqual(
        [1, 2, 3, 4, 5].map(() => solo.send('a', flood)),
        [null, null, null, 'author-repeat', 'author-repeat'],
      );
      assert.equal(solo.send('b', flood), null, 'one author counts once');
    }

    // 相槌・祝福は何人が打っても層3の対象外。
    {
      const { send } = makeDetector(api);
      const chants = [
        '草',
        'ww',
        'wwwwwwwwwwww',
        '8888888888',
        'GG',
        'こんにちは',
        'ナイス',
        'KEKW KEKW',
        '[emote:1:KEKW] [emote:1:KEKW]',
        'おめでとうございます！',
      ];
      chants.forEach((text, n) => {
        for (let i = 0; i < 20; i += 1) assert.equal(send(`${n}-${i}`, text), null, text);
      });
      for (let i = 0; i < 4; i += 1) assert.equal(send(`long-${i}`, '今日の配信めっちゃ面白かったです'), null);
    }

    // 層5: 運用フレーズ。短い行は無視し、正規表現は文字どおりに扱う。
    {
      const phrasesFile = path.join(work.chatDir, 'spam_phrases.txt');
      fs.writeFileSync(phrasesFile, '# comment\nfree viewers\nad\nfoo.*bar\n');
      const logs = [];
      const { detector, clock } = makeDetector(api, { phrasesFile }, { log: (msg) => logs.push(msg) });
      const check = (text) => detector.classifyContent({ message: text })?.reason ?? null;
      assert.equal(check('FrEe   v1ewers!!'), 'operator-phrase');
      assert.equal(check('ad'), null);
      assert.equal(check('foo and bar'), null, 'regex syntax is literal');
      assert.equal(detector.stats().phrases_loaded, 2);
      assert.deepEqual(logs, ['spam phrases reloaded (n=2, ignored_short=1)']);
      fs.writeFileSync(phrasesFile, 'gorilla giveaway\n');
      fs.utimesSync(phrasesFile, new Date(), new Date(Date.now() + 60_000));
      assert.equal(check('gorilla giveaway'), null, 'reload is throttled');
      clock.ms += 11_000;
      assert.equal(check('g0rilla giveaway'), 'operator-phrase');
      assert.equal(check('free viewers'), null, 'old phrase is gone');
      fs.rmSync(phrasesFile);
      clock.ms += 11_000;
      assert.equal(check('gorilla giveaway'), null, 'missing file means no phrases');
    }

    // 免除。
    {
      const exempt = (badges, username = 'viewer', slug = 'viewer') =>
        api.isExemptAuthor({ sender: { identity: { badges } } }, username, slug, {
          slug: 'TestSlug',
          exemptAuthors: ['helper1'],
          exemptBadges: ['broadcaster', 'moderator'],
        });
      assert.equal(exempt(undefined, 'TESTSLUG', 'testslug'), true);
      assert.equal(exempt(undefined, 'Helper1', 'x'), true);
      assert.equal(exempt([{ type: 'moderator' }]), true);
      assert.equal(exempt(['Broadcaster']), true);
      for (const badges of [[{ type: 'subscriber' }], ['vip'], 'moderator', null, undefined, [{}], [null, 1]]) {
        assert.equal(exempt(badges), false, JSON.stringify(badges));
      }
      assert.deepEqual([...api.parseBadges([{ name: 'OG' }, { text: 'vip' }])], ['og', 'vip']);
    }

    // 無効化。
    {
      const off = makeDetector(api, { enabled: false });
      for (let i = 0; i < 12; i += 1) assert.equal(off.send('a', 'Ad d me on d1s cord'), null);
      const noRepeat = makeDetector(api, { repeatEnabled: false });
      for (let i = 0; i < 8; i += 1) assert.equal(noRepeat.send('a', 'same'), null);
      assert.equal(noRepeat.send('a', 'same'), 'author-burst');
      const noBurst = makeDetector(api, { burstEnabled: false });
      for (let i = 0; i < 20; i += 1) assert.equal(noBurst.send('a', `text ${i}`), null);
      const noFlood = makeDetector(api, { floodEnabled: false });
      for (let i = 0; i < 10; i += 1) assert.equal(noFlood.send(i, 'follow me for free viewers now'), null);
    }

    // メモリ上限と掃除。
    {
      const { detector, send, clock } = makeDetector(api, { maxAuthors: 100, maxKeys: 100 });
      for (let i = 0; i < 10_000; i += 1) send(i, `a distinct enough sentence ${i}`);
      assert.deepEqual(detector.size(), { authors: 100, floods: 100 });
      clock.ms += 91_000;
      send('last', 'ok');
      assert.ok(detector.size().authors <= 1 && detector.size().floods <= 1, 'expired entries are pruned');
    }

    // 統計。
    {
      const { detector, send } = makeDetector(api);
      send('a', 'Ad d me on d1s cord');
      send('b', 'buy viewers');
      for (let i = 0; i < 4; i += 1) send('c', 'same');
      const stats = detector.stats();
      assert.equal(stats.dropped_by_reason['known-ad-template'], 1);
      assert.equal(stats.dropped_by_reason['viewbot-sales'], 1);
      assert.equal(stats.dropped_by_reason['author-repeat'], 1);
      assert.equal(stats.dropped_total, Object.values(stats.dropped_by_reason).reduce((a, b) => a + b, 0));
      assert.equal(stats.last_dropped_reason, 'author-repeat');
    }

    // ログ抑制は60秒に1行、件数と TTL に上限がある。
    {
      let ms = 0;
      const gate = api.createSpamLogGate({ now: () => ms, maxEntries: 3 });
      assert.equal(gate.check('a'), 0);
      assert.equal(gate.check('a'), null);
      assert.equal(gate.check('a'), null);
      ms += 60_000;
      assert.equal(gate.check('a'), 2);
      for (const key of ['b', 'c', 'd', 'e']) gate.check(key);
      assert.equal(gate.size(), 3);
      ms += 600_000;
      gate.check('f');
      assert.equal(gate.size(), 1);
    }
    console.log('  ok - spam detector unit rules, exemptions, limits');
  } finally {
    if (previousChatDir === undefined) delete process.env.KICK_CHAT_DIR;
    else process.env.KICK_CHAT_DIR = previousChatDir;
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

// 起動パスの判定 (相対パス・symlink) と、handleKickEvent 経由の挙動を確認する。
async function withPusherDaemon(label, script, extraEnv, run) {
  const work = makeWorkDir(label);
  let mock;
  let child;
  try {
    let subscribed = false;
    mock = createRealtimeMock({
      onWebSocket(ws) {
        ws.send({ event: 'pusher:connection_established', data: JSON.stringify({ socket_id: '2.2', activity_timeout: 120 }) });
      },
      onWebSocketMessage(_ws, text) {
        if (text.includes('pusher:subscribe')) subscribed = true;
      },
    });
    const port = await mock.listen();
    child = startDaemon(
      work.chatDir,
      { KICK_CHATROOM_ID: '999', KICK_PUSHER_URL_OVERRIDE: `ws://127.0.0.1:${port}/`, ...extraEnv },
      typeof script === 'function' ? script(work) : script,
    );
    assert.ok(await waitFor(() => subscribed), `daemon should connect and subscribe; stderr=${child.stderrText}`);
    await run({ work, socket: mock.websockets[0] });
  } finally {
    await stopDaemon(child);
    await mock?.close();
    fs.rmSync(work.dir, { recursive: true, force: true });
  }
}

async function testSpamBehaviorIntegration() {
  const flood = 'follow me for free viewers now';
  await withPusherDaemon(
    'spam_behavior',
    './kick_chat_daemon.mjs',
    { KICK_SPAM_STATS_WRITE_SEC: '0' },
    async ({ work, socket }) => {
      // `$` を含む運用フレーズが sanitize 後の受信本文と一致することを確認。
      fs.writeFileSync(path.join(work.chatDir, 'spam_phrases.txt'), 'win $100 now\n');
      const chat = (id, slug, content, extraSender) =>
        socket.send(pusherChat(id, slug, slug, content, undefined, extraSender));
      chat('op1', 'promo_bot', 'win $100 now');
      chat('op2', 'promo_bot2', 'win ＄100 now');
      for (let i = 1; i <= 6; i += 1) chat(`f${i}`, `flood${i}`, flood);
      for (let i = 1; i <= 4; i += 1) chat(`r${i}`, 'repeater', 'again and again');
      for (let i = 1; i <= 5; i += 1) chat('same-id', 'redelivered', 'sent once');
      const moderator = { identity: { badges: [{ type: 'moderator' }] } };
      for (let i = 1; i <= 5; i += 1) chat(`mod${i}`, 'helper', 'please follow the rules', moderator);
      for (let i = 1; i <= 5; i += 1) chat(`own${i}`, 'testslug', 'Ad d me on d1s cord');
      for (const slug of ['emoter1', 'emoter2']) {
        for (let i = 1; i <= 9; i += 1) chat(`${slug}-${i}`, slug, '[emote:1:KEKW]');
      }
      chat('done', 'sentinel', 'done');

      assert.ok(await waitFor(() => rawLines(work.rawLog).some((line) => line.startsWith('id=done\t'))));
      const lines = rawLines(work.rawLog);
      const count = (slug) => lines.filter((line) => line.includes(`\tlogin=${slug}\t`)).length;
      assert.equal(lines.filter((line) => line.endsWith(`: ${flood}`)).length, 4, 'the fifth account on is dropped');
      assert.equal(count('promo_bot'), 0, 'operator phrase with $ matches sanitized message');
      assert.equal(count('promo_bot2'), 0, 'operator phrase with $ matches fullwidth ＄ message');
      assert.equal(count('repeater'), 3, 'the fourth repeat is dropped');
      assert.equal(count('redelivered'), 1, 'redelivery is deduped before the repeat counter');
      assert.equal(count('helper'), 5, 'moderators are exempt');
      assert.equal(count('testslug'), 5, 'the broadcaster is exempt');

      const daemonLog = fs.readFileSync(path.join(work.chatDir, 'daemon.log'), 'utf8');
      assert.ok(/spam dropped \(author=flood5, reason=cross-account-flood\) layer=3 h=[0-9a-f]{8}/.test(daemonLog), daemonLog);
      assert.equal(daemonLog.match(/reason=cross-account-flood\)/g)?.length, 1, 'same reason+hash is logged once a minute');
      assert.ok(/spam dropped \(author=repeater, reason=author-repeat\) layer=2/.test(daemonLog));
      assert.equal(daemonLog.match(/reason=author-repeat\)/g)?.length, 1);
      // 同じ h=- のエモート連投でも、投稿者が違えばそれぞれ1行残る。
      for (const slug of ['emoter1', 'emoter2']) {
        assert.ok(daemonLog.includes(`spam dropped (author=${slug}, reason=author-burst) layer=2 h=-`), daemonLog);
      }
      assert.equal(daemonLog.includes('free viewers'), false, 'dropped text is never logged');

      const { spam } = readState(work.chatDir);
      assert.equal(spam.dropped_by_reason['operator-phrase'], 2);
      assert.equal(spam.dropped_by_reason['cross-account-flood'], 2);
      assert.equal(spam.dropped_by_reason['author-repeat'], 1);
      assert.equal(spam.dropped_by_reason['author-burst'], 2);
      assert.equal(spam.dropped_total, 7);
    },
  );

  // symlink 経由の起動でも動くこと。マスタースイッチ OFF では何も落とさない。
  await withPusherDaemon(
    'spam_disabled',
    (work) => {
      const link = path.join(work.dir, 'repo');
      fs.symlinkSync(REPO_ROOT, link);
      return path.join(link, 'kick_chat_daemon.mjs');
    },
    { KICK_SPAM_FILTER_ENABLED: '0' },
    async ({ work, socket }) => {
      socket.send(pusherChat('a1', 'spam1', 'spam1', 'Ad d me on d1s cord'));
      for (let i = 1; i <= 5; i += 1) socket.send(pusherChat(`r${i}`, 'repeater', 'repeater', 'again and again'));
      assert.ok(await waitFor(() => rawLines(work.rawLog).length >= 6), JSON.stringify(rawLines(work.rawLog)));
    },
  );
  console.log('  ok - spam behavior integration (relative/symlinked launch, dedup, exemptions)');
}

async function main() {
  await testPusherOverrideCompatibility();
  await testCentrifugoEndToEnd();
  await testCentrifugoFailureFallsBackToDynamicPusher('auth');
  await testCentrifugoFailureFallsBackToDynamicPusher('subscribe');
  await testPusherAuthErrorClassification();
  testDegradedMonitoring();
  await testSpamDetectorUnit();
  await testSpamBehaviorIntegration();
  console.log('kick_chat_daemon: all checks passed (8 scenarios)');
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
