import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only, reconstructed from a finished public replay at ply 49. The
 * sente king on 5i is in check. v34 gave the rook move 5e5g the same close
 * response priority as adjacent responses because it ends two squares from the
 * king; offline replay verification shows that move was an into-check foul,
 * while the adjacent king move 5i4i was accepted. v35 keeps the close-response
 * priority to destinations adjacent to the king. The hidden checker and the
 * future foul result are not supplied to the brain.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 49,
  pieces: [
    { square: "1g", role: "P" }, { square: "1i", role: "L" },
    { square: "2g", role: "P" }, { square: "2h", role: "R" },
    { square: "2i", role: "N" }, { square: "3g", role: "P" },
    { square: "4g", role: "P" }, { square: "5e", role: "R" },
    { square: "5i", role: "K" }, { square: "6e", role: "P" },
    { square: "7g", role: "P" }, { square: "8h", role: "B" },
    { square: "8i", role: "N" }, { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 3 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 8,
  knownEnemies: [
    { square: "5c", age: 1 }, { square: "5g", age: 2 },
    { square: "6c", age: 8 }, { square: "5a", age: 8 },
    { square: "5b", age: 11 }, { square: "5d", age: 11 },
    { square: "5f", age: 13 }, { square: "5h", age: 18 },
    { square: "8g", age: 20 },
  ],
};

test("v35 does not give a two-square speculative response close-response priority", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(state, { profile, seed: "public-radius-fixture" });
  assert.equal(choice.usi, "5i4i");
  assert.notEqual(choice.usi, "5e5g");
});
