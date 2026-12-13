import { BRAIN_VERSION, LINEAR_PROFILE, validateProfile } from "../brain/index.js";
import { MoveGate, parsePlayerView } from "../adapters/beta.js";
import { validBetaGameId } from "../adapters/beta-results.js";
import { GAME_REASONS, normalizeGameRecord } from "../training/index.js";
import { BetaSession } from "./beta-session.js";
import { DurableArenaStore, META_KEY, CHECKPOINT_KEY, RECORD_KEY, runKey, recordKey } from "./durable-store.js";

export const SINGLETON_NAME = "beta:DoCiAI";
export const QUEUE_WAIT_MS = 60000;
export const ALARM_INTERVAL_MS = 20000;
const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const ACTIVE = new Set(["queued", "playing", "draining"]);
// Owner-only history listing is bounded: receipts are small, but a Worker
// request must never fan out over an unbounded number of stored runs.
const RECORD_SCAN_LIMIT = 200;
const RECORD_LIST_LIMIT = 50;
const LOG_EVENTS = new Set(["connected", "queued", "matched", "disconnected", "connection_retry",
  "sync_unconfirmed", "invalid_observation", "conflicting_observation", "move_ack_unknown",
  "invalid_move_ack", "resigning_no_candidate", "draining_current_game", "game_finished", "paused", "invalid_match_shape", "terminal_reconciled", "run_abandoned"]);

function initial() { return { version: 1, state: "stopped", runId: null, generation: 0,
  gameId: null, completedGames: 0, reservedGames: 0, stopRequested: false, errorCode: null, settled: true }; }

/** Sort key only: run ids embed a UTC timestamp; unknown ids sort last. */
function runOrder(runId) {
  const match = /^(?:hourly-(\d{10})|background-(\d{20}))$/.exec(runId);
  return match ? Number(match[1] ?? match[2]) : 0;
}

function playerViewProjection(meta, checkpoint) {
  if (!validBetaGameId(meta?.gameId) || checkpoint?.active?.gameId !== meta.gameId) return null;
  try {
    const view = parsePlayerView(checkpoint.active?.gate?.view);
    if (view.gameId !== meta.gameId) return null;
    return {
      yourColor: view.yourColor,
      yourPieces: view.yourPieces.map(({ square, role }) => ({ square, role })),
      yourHand: { ...view.yourHand },
      turn: view.turn,
      moveNumber: view.moveNumber,
      clocks: { ...view.clocks },
      fouls: { ...view.fouls },
      youInCheck: view.youInCheck,
      opponentInCheck: view.opponentInCheck,
      status: view.status,
    };
  } catch {
    return null;
  }
}

/**
 * Post-game public result only. A match that is not settled into `finished` has
 * no result to project, so the owner and the broadcast view see nothing until
 * the terminal record for exactly this run's game exists. Moves, decisions,
 * observations and the Bot's own board never enter this projection.
 */
function terminalResultProjection(meta, record) {
  if (meta?.state !== "finished" || meta.completedGames !== 1) return null;
  if (!validBetaGameId(meta.gameId)) return null;
  const normalized = normalizeGameRecord(record);
  if (!normalized?.completed || normalized.gameId !== meta.gameId) return null;
  if (!GAME_REASONS.includes(normalized.reason)) return null;
  return {
    outcome: normalized.outcome,
    reason: normalized.reason,
    endedAt: normalized.endedAt,
    // The Bot's own last observed ply. The public replay owns the full game,
    // so this is deliberately the Bot-visible count, not the opponent's.
    moveNumber: normalized.decisions.reduce((max, entry) => Math.max(max, entry.moveNumber), 0),
    resultConfidence: normalized.resultConfidence,
  };
}

/** Fixed singleton operations; the Worker entrypoint authenticates its caller. */
export class DurableArenaController {
  constructor({ storage, env, waitUntil = () => {}, makeSocket,
    makeSession = (options) => new BetaSession(options), resolveResult,
    log = () => {}, now = Date.now }) {
    Object.assign(this, { storage, env, waitUntil, makeSocket, makeSession, resolveResult, log, now });
    this.session = null;
    this.tail = Promise.resolve();
  }

  serialize(operation) {
    const result = this.tail.then(operation);
    this.tail = result.catch(() => {});
    return result;
  }

  async read() { return await this.storage.get(META_KEY) ?? initial(); }

  snapshot(meta) {
    return { state: meta.state, runId: meta.runId, gameId: meta.gameId,
      completedGames: meta.completedGames, reservedGames: meta.reservedGames,
      maxGames: 1, queueWaitSeconds: 60, stopRequested: meta.stopRequested,
      errorCode: meta.errorCode, brainVersion: meta.brainVersion ?? BRAIN_VERSION,
      readyForNextRun: meta.settled === true && ["stopped", "queue_timeout", "finished"].includes(meta.state) };
  }

  async status() {
    return this.storage.transaction(async (tx) => {
      const meta = await tx.get(META_KEY) ?? initial();
      const checkpoint = await tx.get(CHECKPOINT_KEY);
      const record = await tx.get(RECORD_KEY);
      // Only `status` carries the terminal result. Persisted run receipts stay
      // byte-identical so a replayed start/stop response cannot change shape.
      return { ...this.snapshot(meta), playerView: playerViewProjection(meta, checkpoint),
        terminalResult: terminalResultProjection(meta, record) };
    });
  }

  async runStatus(options) {
    if (!options || typeof options !== "object" || Array.isArray(options)
        || typeof options.runId !== "string" || !RUN_ID.test(options.runId)
        || Object.keys(options).some((key) => key !== "runId")) {
      throw new Error("run_mismatch");
    }
    return this.storage.transaction(async (tx) => {
      const current = await tx.get(META_KEY) ?? initial();
      let receipt;
      let record;
      if (current.runId === options.runId) {
        receipt = this.snapshot(current);
        record = await tx.get(recordKey(options.runId)) ?? await tx.get(RECORD_KEY);
      } else {
        receipt = await tx.get(runKey(options.runId));
        if (!receipt) throw new Error("run_mismatch");
        record = await tx.get(recordKey(options.runId));
      }
      const terminal = receipt.state === "finished" && receipt.completedGames === 1;
      if (!terminal) return { ...receipt, terminalResult: null };
      const normalized = normalizeGameRecord(record);
      const owner = validBetaGameId(receipt.gameId)
        ? await tx.get(`beta:game:${receipt.gameId}`) : null;
      if (!normalized?.completed || normalized.gameId !== receipt.gameId || owner !== options.runId) {
        throw new Error("recovery_checkpoint_invalid");
      }
      const terminalResult = terminalResultProjection(receipt, normalized);
      if (!terminalResult) throw new Error("recovery_checkpoint_invalid");
      return { ...receipt, terminalResult };
    });
  }

  /**
   * Owner-only, read-only list of verified terminal runs. Only the public
   * identity of a finished game (game id, brain version, opaque run id) is
   * returned: no outcome, observation, decision, move or PlayerView, and no
   * live or unconfirmed run. Each entry is cross-checked against the
   * ``beta:game:<gameId>`` ownership key so a stale receipt cannot claim a
   * game that belongs to another run.
   */
  async records() {
    const listed = await this.storage.list({ prefix: "beta:run:", limit: RECORD_SCAN_LIMIT });
    const rows = [];
    for (const [key, receipt] of listed) {
      if (!key.startsWith("beta:run:")) continue;
      const runId = key.slice("beta:run:".length);
      if (!RUN_ID.test(runId)) continue;
      if (!receipt || receipt.state !== "finished" || receipt.completedGames !== 1) continue;
      if (!validBetaGameId(receipt.gameId)) continue;
      const owner = await this.storage.get(`beta:game:${receipt.gameId}`);
      if (owner !== runId) continue;
      const brainVersion = typeof receipt.brainVersion === "string"
        && receipt.brainVersion.length <= 128 && /^[A-Za-z0-9_.:+/-]+$/.test(receipt.brainVersion)
        ? receipt.brainVersion : BRAIN_VERSION;
      rows.push({ runId, gameId: receipt.gameId, brainVersion });
    }
    rows.sort((a, b) => runOrder(b.runId) - runOrder(a.runId)
      || (a.runId < b.runId ? 1 : a.runId > b.runId ? -1 : 0));
    return {
      schema: 1,
      records: rows.slice(0, RECORD_LIST_LIMIT),
      truncated: rows.length > RECORD_LIST_LIMIT || listed.size >= RECORD_SCAN_LIMIT,
    };
  }

  reconcile(options) {
    return this.serialize(async () => {
      if (!options || typeof options.runId !== "string" || !RUN_ID.test(options.runId)
          || Object.keys(options).some((key) => key !== "runId")) throw new Error("invalid_start_options");
      const meta = await this.read();
      if (meta.runId !== options.runId) throw new Error("run_mismatch");
      if (this.session) throw new Error("recovery_not_available");
      if (meta.state === "finished" && meta.completedGames === 1) {
        const record = normalizeGameRecord(await this.storage.get(recordKey(meta.runId)));
        const alias = normalizeGameRecord(await this.storage.get(RECORD_KEY));
        if (!record?.completed || record.gameId !== meta.gameId || JSON.stringify(record) !== JSON.stringify(alias)
            || await this.storage.get(`beta:game:${meta.gameId}`) !== meta.runId) throw new Error("recovery_checkpoint_invalid");
        return this.status(); // A repeated recovery cannot fetch, clear, or queue again.
      }
      const eligible = (current) => current?.runId === meta.runId && current.generation === meta.generation
        && current.gameId === meta.gameId && current.state === "paused" && current.errorCode === "terminal_unconfirmed"
        && current.version === 1 && current.completedGames === 0 && current.reservedGames === 1 && current.settled === false;
      if (!eligible(meta) || !validBetaGameId(meta.gameId) || !Number.isSafeInteger(meta.generation)
          || meta.generation < 1) throw new Error("recovery_not_available");
      const saved = await this.storage.get(CHECKPOINT_KEY);
      const record = normalizeGameRecord(saved?.active?.record);
      const pendingIndex = saved?.active?.pendingIndex;
      const gate = new MoveGate();
      try { gate.restore(saved?.active?.gate); }
      catch { throw new Error("recovery_checkpoint_invalid"); }
      if (saved?.version !== 1 || saved.active?.version !== 1 || saved.active.gameId !== meta.gameId
          || typeof saved.active.terminalSeen !== "boolean" || !record || record.completed
          || record.site !== "beta.tsuitate.info" || record.gameId !== meta.gameId || record.brainVersion !== meta.brainVersion
          || JSON.stringify(record.profile) !== JSON.stringify(validateProfile(meta.profile))
          || (pendingIndex !== null && (!Number.isSafeInteger(pendingIndex) || pendingIndex < 0 || pendingIndex >= record.decisions.length))
          || (gate.pending && (pendingIndex === null || record.decisions[pendingIndex]?.usi !== gate.pending.usi))
          || (gate.view && (gate.view.gameId !== meta.gameId || record.color !== (gate.view.yourColor === "sente" ? "b" : "w")))) {
        throw new Error("recovery_checkpoint_invalid");
      }
      let result, timer;
      try {
        // One lookup per explicit attempt; leave room in the 2.5-second control
        // budget for the atomic commit. A late resolver cannot mutate state.
        result = await Promise.race([
          this.resolveResult(meta.gameId, record.color, { timeoutMs: 1500 }),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error()), 1600); }),
        ]);
      } catch { throw new Error("terminal_result_unavailable"); }
      finally { clearTimeout(timer); }
      const completed = result?.source === "public_replay" && result.gameId === meta.gameId
        && typeof result.startedAt === "string" && typeof result.endedAt === "string"
        ? normalizeGameRecord({ ...record, completed: true, outcome: result.outcome, reason: result.reason,
          startedAt: result.startedAt, endedAt: result.endedAt, resultSource: "public_replay",
          resultConfidence: "verified", validForTraining: false }) : null;
      if (!completed) throw new Error("terminal_result_unavailable");
      try {
        await new DurableArenaStore(this.storage, meta.runId, meta.generation).finish(completed, {
          guard: async (tx, current) => {
            if (!eligible(current) || JSON.stringify(current) !== JSON.stringify(meta) || this.session) throw new Error("recovery_not_available");
            const owner = await tx.get(`beta:game:${meta.gameId}`);
            if ((owner && owner !== meta.runId) || JSON.stringify(await tx.get(CHECKPOINT_KEY)) !== JSON.stringify(saved)) {
              throw new Error("recovery_checkpoint_invalid");
            }
          },
          finalize: (tx, finished) => this.settle(tx, finished),
        });
      } catch (error) {
        if (["recovery_not_available", "recovery_checkpoint_invalid"].includes(error.message)) throw error;
        throw new Error("terminal_storage_failure");
      }
      this.safeLog({ event: "terminal_reconciled" });
      return this.status();
    });
  }

  async settle(tx, meta) {
    // Only after the socket has closed / no session was restored. A terminal
    // record alone is not sufficient to permit the next explicit run.
    await tx.deleteAlarm();
    await tx.put(CHECKPOINT_KEY, { version: 1, active: null });
    const settled = { ...meta, settled: true };
    await tx.put(META_KEY, settled);
    await tx.put(runKey(meta.runId), this.snapshot(settled));
  }

  ready() {
    if (typeof this.env.TSUITATE_BOT_TOKEN !== "string" || !this.env.TSUITATE_BOT_TOKEN.trim()
        || this.env.TSUITATE_BOT_TOKEN.length > 4096) throw new Error("token_not_configured");
  }

  start(options) {
    return this.serialize(async () => {
      if (!options || typeof options !== "object" || Array.isArray(options)
          || typeof options.runId !== "string" || !RUN_ID.test(options.runId)
          || Object.keys(options).some((key) => key !== "runId")) {
        throw new Error("invalid_start_options");
      }
      const existing = await this.read();
      if (existing.runId === options.runId) {
        return this.status(); // Same request can never queue a second game.
      }
      const previousReceipt = await this.storage.get(runKey(options.runId));
      if (previousReceipt) return previousReceipt; // Even after many later runs.
      if (!this.snapshot(existing).readyForNextRun || this.session) throw new Error("run_locked");
      this.ready();
      const meta = { ...initial(), runId: options.runId, reservedGames: 1, generation: existing.generation + 1, settled: false,
        state: "queued", brainVersion: BRAIN_VERSION, profile: LINEAR_PROFILE,
        queueDeadlineAt: this.now() + QUEUE_WAIT_MS };
      // Commit reservation before creating the socket or joining the queue.
      await this.storage.transaction(async (tx) => {
        const current = await tx.get(META_KEY) ?? initial();
        if (current.generation !== existing.generation || !this.snapshot(current).readyForNextRun) throw new Error("run_locked");
        // Preserve the v1 single-run record before clearing the latest alias.
        if (current.runId) {
          const record = await tx.get(RECORD_KEY);
          if (record) await tx.put(recordKey(current.runId), record);
          if (record) await tx.put(`beta:game:${record.gameId}`, current.runId);
          await tx.put(runKey(current.runId), this.snapshot(current));
        }
        await tx.delete(RECORD_KEY);
        await tx.put(CHECKPOINT_KEY, { version: 1, active: null });
        await tx.put(META_KEY, meta);
        await tx.setAlarm(this.now() + ALARM_INTERVAL_MS);
      });
      await this.launch(meta, null);
      return this.status();
    });
  }

  safeLog(event) {
    // The shared runner logs moves; this transport only logs fixed event names
    // and booleans. Do not expose observations, tokens, URLs or raw errors.
    if (LOG_EVENTS.has(event?.event)) this.log({ event: `beta_${event.event}` });
  }

  async launch(meta, checkpoint) {
    try {
      this.ready();
      if (meta.brainVersion !== BRAIN_VERSION) throw new Error("brain_version_unavailable");
      const store = new DurableArenaStore(this.storage, meta.runId, meta.generation);
      const session = this.makeSession({ socket: this.makeSocket(this.env.TSUITATE_BOT_TOKEN), store,
        profile: meta.profile, checkpoint, resolveResult: this.resolveResult,
        queueWaitMs: QUEUE_WAIT_MS, queueDeadlineAt: meta.queueDeadlineAt,
        allowQueueRejoin: false, log: (event) => this.safeLog(event) });
      this.session = session;
      if (meta.stopRequested) {
        session.stopping = true;
        session.gate.requestQuiesce();
      }
      const running = session.start().then((result) => this.serialize(async () => {
        if (this.session !== session) return;
        this.session = null;
        await this.storage.transaction(async (tx) => {
          const current = await tx.get(META_KEY);
          if (current.runId !== meta.runId || current.generation !== meta.generation) return;
          // finish() commits the record/state before resolving session.done.
          if (current.state !== "finished") {
            current.state = result.status === "idle" ? (current.stopRequested ? "stopped" : "queue_timeout") : "paused";
            current.errorCode = result.status === "paused" ? result.code : null;
            await tx.put(META_KEY, current);
          }
          if (["finished", "stopped", "queue_timeout"].includes(current.state)) await this.settle(tx, current);
          else await tx.deleteAlarm();
        });
      })).catch(() => this.serialize(async () => {
        const current = await this.read();
        if (current.runId === meta.runId && current.generation === meta.generation) await this.pause("storage_failure");
      })).catch(() => {
        // If even the fail-closed status write fails, preserve the previous
        // checkpoint and emit no exception text or fabricated terminal state.
        this.safeLog({ event: "paused" });
      });
      this.waitUntil(running);
    } catch (error) {
      this.session?.close();
      this.session = null;
      const code = ["token_not_configured", "brain_version_unavailable"].includes(error.message)
        ? error.message : "session_failure";
      await this.pause(code);
    }
  }

  async pause(code) {
    this.session?.close();
    this.session = null;
    await this.storage.transaction(async (tx) => {
      const meta = await tx.get(META_KEY);
      if (meta && meta.state !== "finished") await tx.put(META_KEY, { ...meta, state: "paused", errorCode: code });
      await tx.deleteAlarm();
    });
  }

  stop(options = null) {
    return this.serialize(async () => {
      const meta = await this.read();
      if (options && options.runId !== meta.runId) {
        const receipt = await this.storage.get(runKey(options.runId));
        if (receipt) return receipt;
        throw new Error("run_mismatch");
      }
      if (!ACTIVE.has(meta.state)) return this.status();
      await this.storage.transaction(async (tx) => {
        const current = await tx.get(META_KEY);
        if (!ACTIVE.has(current.state)) return; // Terminal commit may win the stop race.
        await tx.put(META_KEY, { ...current, stopRequested: true, state: "draining" });
      });
      if (this.session) {
        const session = this.session;
        await session.enqueue(() => session.drain());
      }
      else await this.restore();
      return this.status();
    });
  }

  /**
   * Owner-only recovery for a paused run that never produced a game. It
   * settles the run as stopped so the next explicit start can proceed, and
   * never fabricates a terminal record or a result. A run with a completed
   * game (or a saved record) is refused: that case must be reconciled.
   */
  abandon(options) {
    return this.serialize(async () => {
      if (!options || typeof options !== "object" || Array.isArray(options)
          || typeof options.runId !== "string" || !RUN_ID.test(options.runId)
          || Object.keys(options).some((key) => key !== "runId")) {
        throw new Error("invalid_start_options");
      }
      const meta = await this.read();
      if (meta.runId !== options.runId) throw new Error("run_mismatch");
      if (meta.state !== "paused" || meta.completedGames !== 0) throw new Error("recovery_not_available");
      let abandoned = false;
      await this.storage.transaction(async (tx) => {
        const current = await tx.get(META_KEY);
        if (!current || current.runId !== options.runId || current.state !== "paused"
            || current.completedGames !== 0 || current.settled === true) {
          throw new Error("recovery_not_available");
        }
        if (await tx.get(recordKey(options.runId))) throw new Error("terminal_storage_failure");
        await tx.put(CHECKPOINT_KEY, { version: 1, active: null });
        // Advance the generation so a late session or alarm cannot write into
        // the abandoned run, and settle it without a terminal record.
        const settled = {
          ...current, state: "stopped", errorCode: null, stopRequested: false,
          settled: true, gameId: null, completedGames: 0, reservedGames: 0,
          generation: current.generation + 1,
        };
        await tx.put(META_KEY, settled);
        await tx.put(runKey(options.runId), this.snapshot(settled));
        await tx.deleteAlarm();
        abandoned = true;
      });
      if (!abandoned) throw new Error("recovery_not_available");
      this.safeLog({ event: "run_abandoned" });
      return this.status();
    });
  }

  async restore() {
    const meta = await this.read();
    if (this.session && meta.state === "finished") {
      await this.storage.setAlarm(this.now() + ALARM_INTERVAL_MS);
      return; // session.done still owns socket cleanup / final checkpoint writes.
    }
    if (!ACTIVE.has(meta.state)) {
      if (meta.state === "finished") {
        // Recover a crash between terminal commit and session completion.
        const record = await this.storage.get(RECORD_KEY);
        if (!record?.completed || record.gameId !== meta.gameId) return this.pause("terminal_record_failure");
        await this.storage.transaction((tx) => this.settle(tx, meta));
      } else await this.storage.deleteAlarm();
      return;
    }
    if (this.session) { await this.storage.setAlarm(this.now() + ALARM_INTERVAL_MS); return; }
    const saved = await this.storage.get(CHECKPOINT_KEY);
    if (saved?.finishedRecord) {
      try {
        await new DurableArenaStore(this.storage, meta.runId, meta.generation).finish(saved.finishedRecord);
        const completed = await this.read();
        await this.storage.transaction((tx) => this.settle(tx, completed));
      } catch { await this.pause("terminal_record_failure"); }
      return;
    }
    // An actor may die after joining/matching but before the ID write. Never
    // infer "no game" from an absent checkpoint and never rejoin the queue.
    if (!saved?.active?.gameId || saved.active.gameId !== meta.gameId) {
      await this.pause("unknown_match_state");
      return;
    }
    const resumed = { ...meta, generation: meta.generation + 1 };
    await this.storage.transaction(async (tx) => {
      await tx.put(META_KEY, resumed);
      await tx.setAlarm(this.now() + ALARM_INTERVAL_MS);
    });
    await this.launch(resumed, saved.active); // BetaSession performs game:sync, never queue:join.
  }

  alarm() { return this.serialize(() => this.restore()); }
}
