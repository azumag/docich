import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const terminalState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 75,
  pieces: [
    { square: "1g", role: "P" },
    { square: "1h", role: "R" },
    { square: "1i", role: "L" },
    { square: "2i", role: "N" },
    { square: "3g", role: "P" },
    { square: "3h", role: "G" },
    { square: "4f", role: "S" },
    { square: "4g", role: "P" },
    { square: "4i", role: "K" },
    { square: "5f", role: "P" },
    { square: "5h", role: "S" },
    { square: "6a", role: "+P" },
    { square: "7g", role: "P" },
    { square: "8i", role: "N" },
    { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 2, B: 1, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "5d", age: 3 },
    { square: "5b", age: 3 },
    { square: "4d", age: 9 },
    { square: "2g", age: 10 },
    { square: "6g", age: 12 },
    { square: "6c", age: 13 },
    { square: "6e", age: 15 },
    { square: "5c", age: 18 },
    { square: "8h", age: 19 },
    { square: "8g", age: 20 },
  ],
};

const recentMoves = ["5g5f", "4i5h", "5f5e", "5e5d", "5d5c+", "P*5f", "5h5g", "6i5h", "4g4f", "3i4h", "5g6f", "6f5e", "2h1h", "4h5g", "5h4g", "7i6h", "5e6d", "5i6i", "6d5c", "S*5h", "4f4e", "5h6g", "P*6d", "6d6c+", "P*6b", "6h6g", "6b6a+", "4e4d", "P*4i", "4i4h", "4h4g", "5g4f", "6g5h", "6i5i", "G*4h", "5i4i", "4h3h"];
const pastFoulMoves = ["P*6e", "6i7i", "6g7h", "1h6h", "6i5i", "6i6h", "G*5d", "G*5b", "4i5i"];

test("v43 uses king fallback when the final close response exposes an evidenced king ray", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(terminalState, {
    profile,
    seed: "fixture:v43-vacated-evidence-terminal",
    recentMoves,
    pastFoulMoves,
  });
  assert.equal(choice.usi, "4i3i");
  assert.notEqual(choice.usi, "3h4h");
  assert.equal(choice.features.kingMove, 1);
});
