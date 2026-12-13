import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, normalizeObservation } from "../src/brain/index.js";
import { BetaSession } from "../src/arena/beta-session.js";
import { DurableArenaController, QUEUE_WAIT_MS } from "../src/arena/durable-controller.js";
import { DurableArenaStore, META_KEY, CHECKPOINT_KEY, RECORD_KEY, runKey, recordKey } from "../src/arena/durable-store.js";

class Storage {
  constructor() { this.data = new Map(); this.alarm = null; this.tail = Promise.resolve(); this.failPut = false; }
  async get(key) { return structuredClone(this.data.get(key)); }
  async put(key, value) { if (this.failPut) throw new Error("fixture_storage_failure"); this.data.set(key, structuredClone(value)); }
  async delete(key) { this.data.delete(key); }
  async list(options = {}) {
    const prefix = typeof options.prefix === "string" ? options.prefix : "";
    let entries = [...this.data.entries()].filter(([key]) => key.startsWith(prefix))
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    if (options.reverse) entries = entries.reverse();
    if (Number.isSafeInteger(options.limit)) entries = entries.slice(0, options.limit);
    return new Map(entries.map(([key, value]) => [key, structuredClone(value)]));
  }
  async setAlarm(value) { this.alarm = value; }
  async deleteAlarm() { this.alarm = null; }
  transaction(operation) {
    const result = this.tail.then(async () => {
      const tx = new Storage(); tx.data = structuredClone(this.data); tx.alarm = this.alarm; tx.failPut = this.failPut;
      const value = await operation(tx);
      this.data = tx.data; this.alarm = tx.alarm;
      return value;
    });
    this.tail = result.catch(() => {});
    return result;
  }
}

class Socket {
  constructor() { this.handlers = new Map(); this.sent = []; this.connected = false; }
  on(event, handler) { this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]); return this; }
  off(event, handler) { this.handlers.set(event, (this.handlers.get(event) ?? []).filter((item) => item !== handler)); return this; }
  server(event, data) { for (const handler of this.handlers.get(event) ?? []) handler(data); }
  connect() { this.connected = true; this.server("connect"); }
  disconnect() { this.connected = false; this.server("disconnect"); }
  timeout() { return this; }
  emit(event, ...args) { const callback = typeof args.at(-1) === "function" ? args.pop() : null;
    this.sent.push({ event, payload: args[0], callback }); return this; }
  packets(event) { return this.sent.filter((item) => item.event === event); }
  ack(event, value) { this.packets(event).at(-1).callback(null, value); }
}

function view(overrides = {}) {
  return { gameId: "local-game", yourColor: "sente", yourPieces: [{ square: "5i", role: "king" },
    { square: "5g", role: "pawn" }, { square: "2h", role: "rook" }], yourHand: {},
  turn: "sente", moveNumber: 1, clocks: { senteMs: 300000, goteMs: 300000, running: "sente", serverTime: 100 },
  fouls: { you: 0, opponent: 0 }, youInCheck: false, opponentInCheck: false, status: "playing", ...overrides };
}

function terminal(overrides = {}) {
  return { schemaVersion: 1, kind: "tsuitate_game", site: "beta.tsuitate.info", ruleset: "tsuitate-9x9",
    rulesKey: "beta-300+3-f10", gameId: "local-game", color: "b", startedAt: "2026-10-03T00:00:00.000Z",
    endedAt: "2026-10-03T00:05:00.000Z", brainVersion: BRAIN_VERSION, profile: LINEAR_PROFILE,
    decisions: [], completed: true, historyComplete: true, outcome: "win", reason: "checkmate",
    resultSource: "public_replay", resultConfidence: "verified", ...overrides };
}

/** One accepted Bot decision, built from a real own-view observation. */
function decision(moveNumber) {
  const observation = normalizeObservation({ ruleset: "tsuitate-9x9", color: "b", turn: "b",
    moveNumber, pieces: [{ square: "5i", role: "K" }, { square: "2h", role: "R" }], hand: {},
    inCheck: false, opponentInCheck: false });
  return { moveNumber, observation, usi: "2h2g", features: { advance: 0, centrality: 0,
    promotion: 0, drop: 0, kingMove: 0, distance: 0, repeat: 0 }, score: 0, feedback: "accepted" };
}

function setup(t, overrides = {}) {
  const sockets = [], events = [], scheduled = [];
  const storage = overrides.storage ?? new Storage();
  const controller = new DurableArenaController({ storage,
    env: { TSUITATE_BOT_TOKEN: "fixture-only-not-a-credential" },
    makeSocket: () => { const socket = new Socket(); sockets.push(socket); return socket; },
    makeSession: (options) => {
      const session = new BetaSession({ ...options, queueSettleMs: 1, pollMs: 60000 });
      session.later = (operation, milliseconds) => { scheduled.push({ operation, milliseconds }); };
      return session;
    }, resolveResult: async () => null, log: (event) => events.push(event), ...overrides });
  t.after(() => controller.session?.close());
  return { controller, storage, sockets, events, scheduled };
}

async function flush(controller) {
  for (let i = 0; i < 10; i++) { await controller.session?.tail; await controller.tail; await Promise.resolve(); }
}

async function begin(context) {
  await context.controller.start({ runId: "fixture-run" }); await flush(context.controller);
  const socket = context.sockets.at(-1);
  socket.ack("queue:join", { ok: true });
  socket.server("game:active", { gameId: null });
  socket.server("match:found", { gameId: "local-game", yourColor: "sente" });
  await flush(context.controller);
  socket.ack("game:sync", { state: view() });
  await flush(context.controller);
  return socket;
}

test("fresh arena is stopped; missing or invalid token cannot reserve/connect", async (t) => {
  for (const env of [{}, { TSUITATE_BOT_TOKEN: "" }, { TSUITATE_BOT_TOKEN: " " },
    { TSUITATE_BOT_TOKEN: 123 }, { TSUITATE_BOT_TOKEN: "x".repeat(4097) }]) {
    const c = setup(t, { env });
    assert.equal((await c.controller.status()).state, "stopped");
    await c.controller.stop(); await c.controller.alarm();
    await assert.rejects(c.controller.start({ runId: "one" }), /token_not_configured/);
    assert.equal(c.sockets.length, 0); assert.equal(c.storage.data.size, 0); assert.equal(c.storage.alarm, null);
  }
});

test("status projects only the current bot-visible PlayerView", async (t) => {
  const c = setup(t);
  assert.equal((await c.controller.status()).playerView, null);
  await begin(c);
  const status = await c.controller.status();
  assert.deepEqual(status.playerView, {
    yourColor: "sente",
    yourPieces: [{ square: "2h", role: "rook" }, { square: "5g", role: "pawn" }, { square: "5i", role: "king" }],
    yourHand: {},
    turn: "sente",
    moveNumber: 1,
    clocks: { senteMs: 300000, goteMs: 300000, running: "sente", serverTime: 100 },
    fouls: { you: 0, opponent: 0 },
    youInCheck: false,
    opponentInCheck: false,
    status: "playing",
  });
  const saved = await c.storage.get(CHECKPOINT_KEY);
  saved.active.gate.view.opponentPieces = [{ square: "5a", role: "king" }];
  saved.active.gate.view.privateToken = "fixture-sensitive";
  await c.storage.put(CHECKPOINT_KEY, saved);
  const projected = await c.controller.status();
  assert.equal(JSON.stringify(projected).includes("opponentPieces"), false);
  assert.equal(JSON.stringify(projected).includes("fixture-sensitive"), false);

  const mismatched = await c.storage.get(CHECKPOINT_KEY);
  mismatched.active.gameId = "other-game";
  await c.storage.put(CHECKPOINT_KEY, mismatched);
  assert.equal((await c.controller.status()).playerView, null);
});

test("stale false enable setting does not block an explicit run", async (t) => {
  const c = setup(t, { env: { BETA_ARENA_ENABLED: "false", TSUITATE_BOT_TOKEN: "fixture-only-not-a-credential" } });
  assert.equal((await c.controller.status()).state, "stopped");
  await c.controller.alarm(); assert.equal(c.sockets.length, 0);
  await c.controller.start({ runId: "one" }); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "queued");
  assert.equal(c.sockets.length, 1); assert.equal(c.sockets[0].packets("queue:join").length, 1);
  await assert.rejects(c.controller.start({ runId: "two" }), /run_locked/);
});

test("concurrent/repeated starts reserve before connecting and never open another run", async (t) => {
  const c = setup(t);
  c.controller.makeSocket = () => { assert.equal(c.storage.data.get(META_KEY).reservedGames, 1);
    const socket = new Socket(); c.sockets.push(socket); return socket; };
  const results = await Promise.all([c.controller.start({ runId: "one" }), c.controller.start({ runId: "one" })]);
  await flush(c.controller);
  assert.equal(results.length, 2); assert.equal(c.sockets.length, 1);
  assert.equal(c.sockets[0].packets("queue:join").length, 1);
  await assert.rejects(c.controller.start({ runId: "two" }), /run_locked/);
  await assert.rejects(c.controller.start({ runId: "one", maxGames: 2 }), /invalid_start_options/);
  for (const options of [{}, { runId: 1 }, [], "one"]) {
    await assert.rejects(c.controller.start(options), /invalid_start_options/);
  }
  await c.controller.alarm(); await c.controller.alarm(); assert.equal(c.sockets.length, 1);
});

test("reservation storage failure rolls back and prevents network access", async (t) => {
  const c = setup(t); c.storage.failPut = true;
  await assert.rejects(c.controller.start({ runId: "one" }), /fixture_storage_failure/);
  assert.equal(c.sockets.length, 0); assert.equal(c.storage.data.size, 0); assert.equal(c.storage.alarm, null);
});

test("queue lifetime is 60 seconds and leave settles without another match", async (t) => {
  const c = setup(t); await c.controller.start({ runId: "one" }); await flush(c.controller);
  assert.equal(QUEUE_WAIT_MS, 60000);
  const timeout = c.scheduled.filter((item) => item.milliseconds > 59000 && item.milliseconds <= 60000).at(-1);
  assert.ok(timeout); await timeout.operation(); await flush(c.controller);
  assert.equal(c.sockets[0].packets("queue:leave").length, 1);
  c.sockets[0].ack("queue:leave", { ok: true }); await flush(c.controller);
  await c.scheduled.find((item) => item.milliseconds === 1).operation(); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "queue_timeout");
  assert.equal(c.storage.alarm, null);
  await c.controller.start({ runId: "one" }); await c.controller.alarm(); assert.equal(c.sockets.length, 1);
});

test("unknown cold queue state pauses and never reconnects or assumes no server game", async (t) => {
  const first = setup(t); await first.controller.start({ runId: "one" }); await flush(first.controller);
  first.controller.session.close();
  const cold = setup(t, { storage: first.storage });
  await cold.controller.alarm(); await cold.controller.alarm();
  assert.equal(cold.sockets.length, 0);
  assert.equal((await cold.controller.status()).errorCode, "unknown_match_state");
  assert.equal(cold.storage.alarm, null);
  await assert.rejects(cold.controller.start({ runId: "another" }), /run_locked/);
});

test("warm reconnect without known game leaves queue rather than joining again", async (t) => {
  const c = setup(t); await c.controller.start({ runId: "one" }); await flush(c.controller);
  c.sockets[0].disconnect(); await flush(c.controller); c.sockets[0].connect(); await flush(c.controller);
  assert.equal(c.sockets[0].packets("queue:join").length, 1);
  assert.equal(c.sockets[0].packets("queue:leave").length, 1);
});

test("expired queue deadline prevents the initial queue join", async (t) => {
  const c = setup(t, { now: () => Date.now() - 61000 });
  await c.controller.start({ runId: "one" }); await flush(c.controller);
  assert.equal(c.sockets[0].packets("queue:join").length, 0);
  assert.equal(c.sockets[0].packets("queue:leave").length, 1);
});

test("cold active restore syncs without replaying an unknown move or joining a new match", async (t) => {
  const first = setup(t); const socket = await begin(first);
  assert.equal(socket.packets("game:move").length, 1);
  const saved = await first.storage.get(CHECKPOINT_KEY); first.controller.session.close();
  const oldStore = new DurableArenaStore(first.storage, "fixture-run", 1);
  const cold = setup(t, { storage: first.storage }); await cold.controller.alarm(); await flush(cold.controller);
  assert.equal(cold.sockets.length, 1);
  assert.equal(cold.sockets[0].packets("queue:join").length, 0);
  cold.sockets[0].ack("game:sync", { state: view() }); await flush(cold.controller);
  assert.equal(cold.sockets[0].packets("game:move").length, 0);
  assert.equal((await cold.storage.get(CHECKPOINT_KEY)).active.record.communicationInterrupted, true);
  await assert.rejects(oldStore.save(saved), /stale_session/);
  await cold.controller.alarm(); assert.equal(cold.sockets.length, 1);
});

test("stop drains a current game while retaining the ability to move", async (t) => {
  const c = setup(t); const socket = await begin(c);
  await c.controller.stop(); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "draining");
  assert.equal(socket.packets("queue:leave").length, 0);
  const advanced = view({ moveNumber: 3 }); const move = socket.packets("game:move")[0].payload.usi;
  advanced.yourPieces.find((piece) => piece.square === move.slice(0, 2)).square = move.slice(2, 4);
  socket.server("game:state", advanced); await flush(c.controller);
  assert.equal(socket.packets("game:move").length, 2);
  assert.equal((await c.storage.get(CHECKPOINT_KEY)).active.gate.quiescing, true);
});

test("stop before match leaves queue and no alarm revives the run", async (t) => {
  const c = setup(t); await c.controller.start({ runId: "one" }); await flush(c.controller);
  await c.controller.stop(); await flush(c.controller);
  c.sockets[0].ack("queue:leave", { ok: true }); await flush(c.controller);
  await c.scheduled.find((item) => item.milliseconds === 1).operation(); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "stopped");
  await c.controller.alarm(); assert.equal(c.sockets.length, 1);
});

test("terminal crash window recovers the record locally once with no socket", async (t) => {
  const c = setup(t); await c.controller.start({ runId: "one" }); c.controller.session.close();
  const store = new DurableArenaStore(c.storage, "one", 1);
  await store.save({ version: 1, finishedRecord: terminal() });
  const cold = setup(t, { storage: c.storage }); await cold.controller.alarm(); await cold.controller.alarm();
  assert.equal(cold.sockets.length, 0);
  assert.equal((await cold.controller.status()).completedGames, 1);
  assert.equal((await cold.controller.status()).state, "finished");
  await store.finish(terminal());
  await assert.rejects(store.finish({ ...terminal(), outcome: "loss" }), /conflicting_game_record/);
  assert.equal((await cold.storage.get(RECORD_KEY)).outcome, "win");
  await cold.controller.start({ runId: "one" }); assert.equal(cold.sockets.length, 0);
});

test("delayed replay commits one receipt after null-sync exhaustion and socket/alarm cleanup", async (t) => {
  let attempts = 0;
  const c = setup(t, { resolveResult: async () => {
    attempts += 1;
    return attempts < 3 ? null : { ...terminal(), source: "public_replay" };
  } });
  const socket = await begin(c);
  c.controller.session.syncExhausted = true;
  socket.server("game:end", { gameId: "unrelated-game", fullBoard: "fixture-private" });
  await flush(c.controller);
  assert.equal((await c.controller.status()).readyForNextRun, false);
  assert.equal(await c.storage.get(RECORD_KEY), undefined);
  await assert.rejects(c.controller.start({ runId: "second" }), /run_locked/);
  while (c.controller.session) {
    const index = c.scheduled.findIndex((item) => item.milliseconds === 1500);
    assert.ok(index >= 0);
    const next = c.scheduled.splice(index, 1)[0];
    await c.controller.session.enqueue(next.operation); await flush(c.controller);
  }
  assert.equal(attempts, 3);
  assert.equal((await c.controller.status()).completedGames, 1);
  assert.equal((await c.controller.status()).readyForNextRun, true);
  assert.equal((await c.storage.get(recordKey("fixture-run"))).resultConfidence, "verified");
  assert.equal((await c.storage.get(runKey("fixture-run"))).readyForNextRun, true);
  assert.equal((await c.storage.get(CHECKPOINT_KEY)).active, null);
  assert.equal(c.storage.alarm, null); assert.equal(socket.connected, false);
  assert.equal(c.sockets.length, 1);
  await c.controller.start({ runId: "fixture-run" }); await c.controller.alarm();
  assert.equal(c.sockets.length, 1);
  assert.equal(JSON.stringify([...c.storage.data.values()]).includes("fixture-private"), false);
});

test("terminal write failure retains recovery evidence and never releases the next-run guard", async (t) => {
  const c = setup(t, { resolveResult: async () => ({ ...terminal(), source: "public_replay" }) });
  const socket = await begin(c);
  c.controller.session.store.finish = async () => { throw new Error("fixture_terminal_write_failure"); };
  socket.server("game:end", {}); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "paused");
  assert.equal((await c.controller.status()).completedGames, 0);
  assert.equal((await c.controller.status()).readyForNextRun, false);
  assert.equal(await c.storage.get(RECORD_KEY), undefined);
  assert.equal((await c.storage.get(CHECKPOINT_KEY)).finishedRecord.completed, true);
  assert.equal(socket.connected, false);
  await assert.rejects(c.controller.start({ runId: "second" }), /run_locked/);
});

test("finished record dominates a remaining active checkpoint", async (t) => {
  const c = setup(t); await begin(c); c.controller.session.close();
  await new DurableArenaStore(c.storage, "fixture-run", 1).finish(terminal());
  const cold = setup(t, { storage: c.storage }); await cold.controller.alarm();
  assert.equal(cold.sockets.length, 0); assert.equal((await cold.controller.status()).state, "finished");
});

test("record size and storage failures preserve the previous checkpoint", async (t) => {
  const c = setup(t); await begin(c);
  const prior = await c.storage.get(CHECKPOINT_KEY);
  const store = new DurableArenaStore(c.storage, "fixture-run", 1);
  await assert.rejects(store.save({ version: 1, active: prior.active, extra: "x".repeat(1048576) }), /checkpoint_too_large/);
  assert.deepEqual(await c.storage.get(CHECKPOINT_KEY), prior);
  c.storage.failPut = true;
  c.sockets[0].server("game:state", view({ moveNumber: 3 })); await flush(c.controller);
  assert.equal(c.sockets[0].packets("game:move").length, 1);
  assert.deepEqual(await c.storage.get(CHECKPOINT_KEY), prior);
});

test("owner status exposes only validated own view while structured logs stay observation-free", async (t) => {
  const c = setup(t); await begin(c);
  c.controller.safeLog({ event: "move_sent", usi: "5g5f", token: "fixture-sensitive" });
  c.controller.safeLog({ event: "connected", token: "fixture-sensitive", opponentPieces: [1] });

  const status = await c.controller.status();
  const statusData = JSON.stringify(status);
  assert.ok(status.playerView);
  assert.ok(status.playerView.yourPieces.length > 0);
  for (const forbidden of ["fixture-only", "fixture-sensitive", "5g5f", "opponentPieces", "pending", "attemptedMoves"]) {
    assert.equal(statusData.includes(forbidden), false);
  }

  const logData = JSON.stringify(c.events);
  for (const forbidden of ["fixture-only", "fixture-sensitive", "5g5f", "opponentPieces", "yourPieces", "yourHand"]) {
    assert.equal(logData.includes(forbidden), false);
  }
});

test("status exposes the settled public result and never a board, decision or unreviewed field", async (t) => {
  const c = setup(t); await begin(c);
  assert.equal((await c.controller.status()).terminalResult, null, "no result while playing");

  const store = new DurableArenaStore(c.storage, "fixture-run", 1);
  await store.finish(terminal({ decisions: [decision(7), decision(9)] }));
  const finished = await c.controller.status();
  assert.deepEqual(finished.terminalResult, {
    outcome: "win", reason: "checkmate", endedAt: "2026-10-03T00:05:00.000Z",
    moveNumber: 9, resultConfidence: "verified",
  });
  // The whole status must stay free of the record's private content. The own
  // PlayerView is a separate, already reviewed projection and is allowed.
  for (const forbidden of ["decisions", "observation", "profile",
    "pending", "attemptedMoves", "rawCheckpoint"]) {
    assert.equal(JSON.stringify(finished).includes(forbidden), false, forbidden);
  }
  for (const forbidden of ["decisions", "observation", "pieces", "hand", "profile",
    "features", "score", "usi", "rulesKey"]) {
    assert.equal(JSON.stringify(finished.terminalResult).includes(forbidden), false, forbidden);
  }
  // An unknown outcome stays inside the allowlist instead of inventing a result.
  await c.storage.put(RECORD_KEY, terminal({ decisions: [], outcome: "unknown", reason: "unknown",
    resultSource: "unknown", resultConfidence: "unknown" }));
  assert.deepEqual((await c.controller.status()).terminalResult, {
    outcome: "unknown", reason: "unknown", endedAt: "2026-10-03T00:05:00.000Z",
    moveNumber: 0, resultConfidence: "unknown",
  });
  // A record from another game, or an incomplete one, is never projected.
  for (const stored of [terminal({ gameId: "other-game" }), terminal({ completed: false })]) {
    await c.storage.put(RECORD_KEY, stored);
    assert.equal((await c.controller.status()).terminalResult, null);
  }
  await c.storage.put(RECORD_KEY, terminal({ gameId: "other-game" }));
  await c.storage.put(META_KEY, { ...(await c.storage.get(META_KEY)), gameId: "local-game" });
  assert.equal((await c.controller.status()).terminalResult, null, "mismatched game id");
});

test("a paused or unconfirmed run never reports a result, and receipts keep the old shape", async (t) => {
  const c = setup(t); await begin(c);
  const store = new DurableArenaStore(c.storage, "fixture-run", 1);
  await store.finish(terminal());
  await c.storage.put(META_KEY, { ...(await c.storage.get(META_KEY)), state: "paused", settled: false });
  assert.equal((await c.controller.status()).terminalResult, null, "paused must not publish a result");

  // Replayed start/stop responses are the persisted snapshot, which never gained
  // the terminal projection, so a stored receipt cannot leak or change shape.
  const receipt = c.controller.snapshot(await c.storage.get(META_KEY));
  assert.equal("terminalResult" in receipt, false);
  assert.equal("playerView" in receipt, false);
});

test("explicit second run follows durable terminal/socket/alarm cleanup; old start/stop cannot affect it", async (t) => {
  const c = setup(t); await begin(c);
  const old = c.controller.session;
  await new DurableArenaStore(c.storage, "fixture-run", 1).finish(terminal());
  await assert.rejects(c.controller.start({ runId: "second" }), /run_locked/);
  await c.controller.alarm(); assert.equal((await c.controller.status()).readyForNextRun, false);
  // Closing the socket is necessary, but cleanup receipt must also commit.
  old.close(); old.resolveDone({ status: "finished" }); await flush(c.controller);
  assert.equal((await c.controller.status()).readyForNextRun, true); assert.equal(c.storage.alarm, null);
  await Promise.all([c.controller.start({ runId: "second" }), c.controller.start({ runId: "second" })]);
  await flush(c.controller);
  assert.equal(c.sockets.length, 2); assert.equal(c.sockets[1].packets("queue:join").length, 1);
  assert.equal((await c.storage.get(recordKey("fixture-run"))).completed, true);
  assert.equal((await c.storage.get(runKey("fixture-run"))).state, "finished");
  assert.equal((await c.controller.start({ runId: "fixture-run" })).state, "finished");
  assert.equal((await c.controller.stop({ runId: "fixture-run" })).state, "finished");
  assert.equal((await c.controller.status()).runId, "second");
  assert.equal(c.controller.session.stopping, false); assert.equal(c.sockets.length, 2);
  await assert.rejects(c.controller.start({ runId: "third" }), /run_locked/);
  // A completed game notification from the prior run cannot be played again.
  c.sockets[1].server("match:found", { gameId: "local-game", yourColor: "sente" }); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "paused");
  assert.equal(c.sockets[1].packets("game:move").length, 0);
});

test("confirmed idle stop permits another explicit run; unknown pause does not", async (t) => {
  const c = setup(t); await c.controller.start({ runId: "one" }); await flush(c.controller);
  await c.controller.stop({ runId: "one" }); await flush(c.controller);
  c.sockets[0].ack("queue:leave", { ok: true }); await flush(c.controller);
  await c.scheduled.find((item) => item.milliseconds === 1).operation(); await flush(c.controller);
  await c.controller.start({ runId: "two" }); await flush(c.controller);
  assert.equal(c.sockets.length, 2);
  await c.controller.pause("unknown_match_state");
  await assert.rejects(c.controller.start({ runId: "three" }), /run_locked/);
});

async function pausedTerminal(t, options = {}) {
  const c = setup(t, options); const socket = await begin(c);
  const session = c.controller.session;
  await session.enqueue(() => session.pause("terminal_unconfirmed")); await flush(c.controller);
  assert.equal((await c.controller.status()).state, "paused");
  assert.equal(socket.connected, false);
  return c;
}

const publicTerminal = () => ({ ...terminal(), outcome: "loss", reason: "foul_limit", source: "public_replay" });

test("paused terminal reconciliation preserves observations and atomically saves one receipt without a socket", async (t) => {
  let lookups = 0;
  const c = await pausedTerminal(t, { resolveResult: async (gameId, color, options) => {
    lookups++; assert.equal(gameId, "local-game"); assert.equal(color, "b");
    assert.equal(options.timeoutMs, 1500); return publicTerminal();
  } });
  const saved = await c.storage.get(CHECKPOINT_KEY);
  assert.ok(saved.active.gate.pending);
  const results = await Promise.all([c.controller.reconcile({ runId: "fixture-run" }), c.controller.reconcile({ runId: "fixture-run" })]);
  assert.ok(results.every((result) => result.readyForNextRun && result.completedGames === 1));
  assert.equal(lookups, 1); assert.equal(c.sockets.length, 1); assert.equal(c.storage.alarm, null);
  const record = await c.storage.get(recordKey("fixture-run"));
  assert.equal(record.outcome, "loss"); assert.equal(record.reason, "foul_limit");
  assert.equal(record.resultConfidence, "verified"); assert.equal(record.validForTraining, false);
  assert.deepEqual(record.decisions, saved.active.record.decisions);
  assert.equal((await c.storage.get(runKey("fixture-run"))).readyForNextRun, true);
  assert.equal((await c.storage.get(CHECKPOINT_KEY)).active, null);
  await c.controller.alarm(); await c.controller.reconcile({ runId: "fixture-run" });
  assert.equal(lookups, 1); assert.equal(c.sockets.length, 1);
  await c.controller.start({ runId: "second" });
  await assert.rejects(c.controller.reconcile({ runId: "fixture-run" }), /run_mismatch/);
  assert.equal((await c.controller.status()).runId, "second");
});

test("reconciliation refuses active, unrelated pauses, malformed checkpoints and caller overrides", async (t) => {
  let lookups = 0;
  const resolveResult = async () => { lookups++; return publicTerminal(); };
  const active = setup(t, { resolveResult }); await begin(active);
  await assert.rejects(active.controller.reconcile({ runId: "fixture-run" }), /recovery_not_available/);
  for (const mutate of [
    async (c) => { const meta = await c.storage.get(META_KEY); await c.storage.put(META_KEY, { ...meta, errorCode: "storage_failure" }); },
    async (c) => c.storage.delete(CHECKPOINT_KEY),
    async (c) => { const s = await c.storage.get(CHECKPOINT_KEY); s.active.record.brainVersion = "unrelated-brain"; await c.storage.put(CHECKPOINT_KEY, s); },
    async (c) => { const s = await c.storage.get(CHECKPOINT_KEY); s.active.gameId = "unrelated-game"; await c.storage.put(CHECKPOINT_KEY, s); },
    async (c) => { const s = await c.storage.get(CHECKPOINT_KEY); s.active.pendingIndex = 100; await c.storage.put(CHECKPOINT_KEY, s); },
  ]) {
    const c = await pausedTerminal(t, { resolveResult }); await mutate(c);
    const before = structuredClone(c.storage.data);
    await assert.rejects(c.controller.reconcile({ runId: "fixture-run" }), /recovery_(not_available|checkpoint_invalid)/);
    assert.deepEqual(c.storage.data, before); assert.equal(c.sockets.length, 1);
  }
  const c = await pausedTerminal(t, { resolveResult });
  for (const options of [{ runId: "other" }, { runId: "fixture-run", gameId: "override" },
    { runId: "fixture-run", generation: 10 }, { runId: "fixture-run", outcome: "win" }]) {
    await assert.rejects(c.controller.reconcile(options), /run_mismatch|invalid_start_options/);
  }
  assert.equal(lookups, 0);
});

test("reconciliation retains a historical brain's observations and attribution; only the next run uses the current brain", async (t) => {
  const c = await pausedTerminal(t, { resolveResult: async () => publicTerminal() });
  const meta = await c.storage.get(META_KEY), saved = await c.storage.get(CHECKPOINT_KEY);
  meta.brainVersion = "tsuitate-brain-v2"; saved.active.record.brainVersion = meta.brainVersion;
  await c.storage.put(META_KEY, meta); await c.storage.put(CHECKPOINT_KEY, saved);
  assert.equal((await c.controller.reconcile({ runId: "fixture-run" })).brainVersion, "tsuitate-brain-v2");
  const record = await c.storage.get(recordKey("fixture-run"));
  assert.equal(record.brainVersion, "tsuitate-brain-v2");
  assert.deepEqual(record.decisions, saved.active.record.decisions);
  assert.deepEqual(record.profile, saved.active.record.profile);
  assert.equal(c.sockets.length, 1);
  await c.controller.start({ runId: "next-brain" });
  assert.equal((await c.controller.status()).brainVersion, BRAIN_VERSION);
});

test("unavailable, wrong-game or unverified terminal results leave the pending checkpoint intact", async (t) => {
  for (const result of [null, { ...publicTerminal(), gameId: "unrelated-game" },
    { ...publicTerminal(), source: "unknown" }, { ...publicTerminal(), endedAt: "invalid-date" }]) {
    const c = await pausedTerminal(t, { resolveResult: async () => result });
    const before = structuredClone(c.storage.data);
    await assert.rejects(c.controller.reconcile({ runId: "fixture-run" }), /terminal_result_unavailable/);
    assert.deepEqual(c.storage.data, before);
    await assert.rejects(c.controller.start({ runId: "second" }), /run_locked/);
  }
});

test("a timed-out reconciliation cannot commit a late result", { timeout: 3000 }, async (t) => {
  let resolve;
  const c = await pausedTerminal(t, { resolveResult: () => new Promise((done) => { resolve = done; }) });
  const before = structuredClone(c.storage.data);
  await assert.rejects(c.controller.reconcile({ runId: "fixture-run" }), /terminal_result_unavailable/);
  resolve(publicTerminal()); await flush(c.controller);
  assert.deepEqual(c.storage.data, before); assert.equal(c.sockets.length, 1);
});

test("reconciliation rolls back all terminal and cleanup writes on storage failure, then permits identical retry", async (t) => {
  const c = await pausedTerminal(t, { resolveResult: async () => publicTerminal() });
  const before = structuredClone(c.storage.data);
  const settle = c.controller.settle;
  c.controller.settle = async (tx, meta) => { await settle.call(c.controller, tx, meta); throw new Error("fixture_after_cleanup_failure"); };
  await assert.rejects(c.controller.reconcile({ runId: "fixture-run" }), /terminal_storage_failure/);
  assert.deepEqual(c.storage.data, before);
  assert.equal((await c.controller.status()).readyForNextRun, false);
  c.controller.settle = settle;
  assert.equal((await c.controller.reconcile({ runId: "fixture-run" })).readyForNextRun, true);
});

test("generation, checkpoint or game-owner changes fence a pending reconciliation", async (t) => {
  for (const change of ["generation", "checkpoint", "owner"]) {
    let resolve, called;
    const started = new Promise((done) => { called = done; });
    const c = await pausedTerminal(t, { resolveResult: () => { called(); return new Promise((done) => { resolve = done; }); } });
    const pending = c.controller.reconcile({ runId: "fixture-run" }); await started;
    if (change === "generation") {
      const meta = await c.storage.get(META_KEY); await c.storage.put(META_KEY, { ...meta, generation: meta.generation + 1 });
    } else if (change === "checkpoint") {
      const s = await c.storage.get(CHECKPOINT_KEY); s.active.record.historyComplete = false; await c.storage.put(CHECKPOINT_KEY, s);
    } else await c.storage.put("beta:game:local-game", "unrelated-run");
    const before = structuredClone(c.storage.data); resolve(publicTerminal());
    await assert.rejects(pending, /terminal_storage_failure|recovery_checkpoint_invalid/);
    assert.deepEqual(c.storage.data, before);
  }
});

test("owner history lists only verified terminal runs, newest first, without live data", async (t) => {
  const c = setup(t);
  const receipt = (runId, extra = {}) => ({ runId, state: "finished", completedGames: 1,
    gameId: `game-${runId.split("-").at(-1)}`, brainVersion: BRAIN_VERSION, ...extra });
  const newer = "background-20261123221056000000";
  const older = "background-20261122221056000000";
  const playing = "background-20261121221056000000";
  const orphan = "background-20261120221056000000";
  await c.storage.put(runKey(newer), receipt(newer));
  await c.storage.put("beta:game:game-20261123221056000000", newer);
  await c.storage.put(runKey(older), receipt(older, { brainVersion: undefined }));
  await c.storage.put("beta:game:game-20261122221056000000", older);
  await c.storage.put(runKey(playing), receipt(playing, { state: "playing", completedGames: 0 }));
  await c.storage.put(runKey(orphan), receipt(orphan));
  const result = await c.controller.records();
  assert.equal(result.schema, 1);
  assert.deepEqual(result.records.map((row) => row.runId), [newer, older]);
  assert.deepEqual(Object.keys(result.records[0]).sort(), ["brainVersion", "gameId", "runId"]);
  assert.equal(result.records[0].brainVersion, BRAIN_VERSION);
  assert.equal(result.records[1].brainVersion, BRAIN_VERSION, "missing brain version falls back");
  assert.equal(result.truncated, false);
  // The projection never carries an outcome, move, observation or PlayerView.
  assert.equal(JSON.stringify(result).includes("playerView"), false);
});

test("owner history is bounded and flags truncation", async (t) => {
  const c = setup(t);
  for (let index = 0; index < 60; index += 1) {
    const runId = `background-20261101000000${String(index).padStart(4, "0")}`;
    await c.storage.put(runKey(runId), { runId, state: "finished", completedGames: 1,
      gameId: `game-${index}`, brainVersion: BRAIN_VERSION });
    await c.storage.put(`beta:game:game-${index}`, runId);
  }
  const result = await c.controller.records();
  assert.equal(result.records.length, 50);
  assert.equal(result.truncated, true);
});

test("owner abandon settles a paused run with no game and fences late writers", async (t) => {
  const c = setup(t);
  const runId = "paused-run";
  await c.storage.put(META_KEY, { version: 1, state: "paused", runId, generation: 3,
    gameId: "game-x", completedGames: 0, reservedGames: 1, stopRequested: false,
    errorCode: "brain_version_unavailable", settled: false, brainVersion: BRAIN_VERSION,
    profile: LINEAR_PROFILE });
  await c.storage.put(CHECKPOINT_KEY, { version: 1, active: { gameId: "game-x" } });
  await assert.rejects(c.controller.abandon({ runId: "other" }), /run_mismatch/);
  await assert.rejects(c.controller.abandon({ runId, extra: true }), /invalid_start_options/);
  const result = await c.controller.abandon({ runId });
  assert.equal(result.state, "stopped");
  assert.equal(result.readyForNextRun, true);
  assert.equal(result.gameId, null);
  assert.equal(await c.storage.get(recordKey(runId)), undefined);
  assert.deepEqual(await c.storage.get(CHECKPOINT_KEY), { version: 1, active: null });
  const after = await c.storage.get(META_KEY);
  assert.equal(after.generation, 4);
  assert.equal(after.settled, true);
  await assert.rejects(c.controller.abandon({ runId }), /recovery_not_available/);
});

test("abandon refuses active, completed and already-recorded runs", async (t) => {
  const c = setup(t);
  await c.storage.put(META_KEY, { version: 1, state: "playing", runId: "r1", generation: 1,
    completedGames: 0, settled: false });
  await assert.rejects(c.controller.abandon({ runId: "r1" }), /recovery_not_available/);
  await c.storage.put(META_KEY, { version: 1, state: "paused", runId: "r1", generation: 1,
    completedGames: 1, settled: false });
  await assert.rejects(c.controller.abandon({ runId: "r1" }), /recovery_not_available/);
  await c.storage.put(META_KEY, { version: 1, state: "paused", runId: "r1", generation: 1,
    completedGames: 0, settled: false });
  await c.storage.put(recordKey("r1"), terminal());
  await assert.rejects(c.controller.abandon({ runId: "r1" }), /terminal_storage_failure/);
});
