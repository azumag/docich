import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2a", "N"], ["2b", "B"], ["2c", "P"],
  ["3a", "S"], ["3c", "P"], ["4a", "K"], ["4h", "P"], ["5e", "R"],
  ["5i", "+P"], ["6a", "G"], ["6b", "S"], ["6c", "P"], ["7c", "P"],
  ["8a", "N"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 36. The
 * gote king is in check. v21 first keeps v20's 3a4b probe; once that adjacent,
 * path-safe non-king response is rejected, the rejection rules out the checker
 * hypotheses it would have covered. The next choice is the accepted gold move
 * 6a5b instead of another blind king probe. Only the already observed foul is
 * supplied; no hidden piece or later foul is used.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 36,
  pieces,
  hand: { B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 8,
  knownEnemies: [
    { square: "3i", age: 1 },
    { square: "4c", age: 3 },
  ],
};

test("v21 uses a path-safe response foul to narrow checker hypotheses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v23");
  const first = chooseMove(state, { profile, seed: "fixture:36" });
  assert.equal(first.usi, "3a4b");
  const second = chooseMove(state, {
    profile,
    seed: "fixture:36",
    forbiddenMoves: ["3a4b"],
    foulMoves: ["3a4b"],
  });
  assert.equal(second.usi, "6a5b");
  assert.notEqual(second.usi, "4a5a");
  assert.equal(second.features.kingMove, 0);
});
