import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view shape distilled from a public replay endgame turn. The white knight
 * on 5a can jump to 6c; a jump has no intermediate squares, so its foul cannot
 * have been a hidden blocker. In the real game the same 5a6c probe was rejected
 * as a self-check twice, two own turns apart: the knight was pinned by a hidden
 * ray on the king, and pins persist while the hidden attacker holds the line.
 * v38 still required two past fouls before its long-path memory reordered a
 * candidate, and jump moves with no unknown path squares were never covered at
 * all. v39 treats one confirmed past foul of any non-king non-drop move outside
 * check as cross-turn ordering evidence, so the pinned jump is deferred after
 * the first occurrence. Memory never claims the move is illegal: the attacker
 * may leave the line, and the candidate stays in the pool one point below the
 * alternatives.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 72,
  pieces: [
    { square: "1a", role: "L" },
    { square: "1c", role: "P" },
    { square: "2a", role: "N" },
    { square: "2b", role: "B" },
    { square: "2c", role: "P" },
    { square: "3a", role: "S" },
    { square: "3c", role: "P" },
    { square: "4a", role: "K" },
    { square: "4b", role: "G" },
    { square: "4c", role: "P" },
    { square: "4d", role: "S" },
    { square: "5a", role: "N" },
    { square: "5d", role: "G" },
    { square: "6d", role: "P" },
    { square: "7c", role: "P" },
    { square: "8b", role: "P" },
    { square: "9a", role: "L" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 2 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 4,
  knownEnemies: [
    { square: "5g", age: 1 },
    { square: "5h", age: 3 },
    { square: "6a", age: 8 },
    { square: "4h", age: 11 },
    { square: "8a", age: 13 },
    { square: "8c", age: 19 },
  ],
};

test("v39 probes the pinned jump again when no past foul is recorded", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(state, { profile, seed: "fixture:pin-memory", pastFoulMoves: [] });
  assert.equal(choice.usi, "5a6c");
});

test("v39 defers a non-king move after one confirmed past foul outside check", () => {
  const choice = chooseMove(state, { profile, seed: "fixture:pin-memory", pastFoulMoves: ["5a6c"] });
  assert.equal(choice.usi, "P*5f");
  assert.notEqual(choice.usi.replace(/\+$/, ""), "5a6c");
});
