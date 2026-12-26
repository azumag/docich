import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

function pieces(rows) {
  return rows.map(([square, role]) => ({ square, role }));
}

const shortRayState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 60,
  pieces: pieces([
    ["1a", "L"], ["1c", "P"], ["2a", "N"], ["2c", "P"], ["3b", "K"],
    ["3c", "P"], ["4c", "P"], ["5a", "R"], ["5e", "P"], ["5i", "G"],
    ["6e", "P"], ["7c", "P"], ["8a", "N"], ["9a", "L"], ["9c", "P"],
  ]),
  hand: { P: 3, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "3a", age: 3 }, { square: "5c", age: 6 },
    { square: "5b", age: 8 }, { square: "8c", age: 19 },
    { square: "5g", age: 22 },
  ],
};
const shortRayOptions = {
  profile,
  seed: "fixture:v46",
  recentMoves: [
    "5c5d", "4a5b", "5b5c", "5d5e", "6a5b", "5e5f", "5f5g+", "P*5e",
    "3a4b", "8b8c", "5c4d", "4b5c", "5c6d", "7a6b", "6b5c", "5a4b",
    "4d4e", "4e4f", "4f4g", "4g5h", "5h5i", "4b3b", "6d5c", "6c6d",
    "6d6e", "2b3a", "3b3a", "R*5a", "3a3b",
  ],
  forbiddenMoves: ["3b2b", "5a3a", "3b3a", "3b4a"],
  foulMoves: ["3b2b", "5a3a", "3b3a", "3b4a"],
  pastFoulMoves: ["5a4a", "5b4b", "4b5b", "4b3a", "3a2b"],
};

const coveredKingState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 143,
  pieces: pieces([
    ["1g", "P"], ["1i", "L"], ["2i", "N"], ["3g", "P"], ["3i", "S"],
    ["4i", "N"], ["5a", "+N"], ["5f", "P"], ["5i", "B"], ["6h", "G"],
    ["6i", "K"], ["7f", "P"], ["9g", "P"], ["9h", "L"],
  ]),
  hand: { P: 2, S: 1, R: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "8i", age: 3 }, { square: "8h", age: 10 },
    { square: "6d", age: 12 }, { square: "2f", age: 13 },
    { square: "4c", age: 19 }, { square: "4d", age: 23 },
    { square: "5g", age: 23 }, { square: "4b", age: 26 },
    { square: "8g", age: 31 }, { square: "7h", age: 32 },
    { square: "7g", age: 35 }, { square: "7i", age: 38 },
    { square: "5h", age: 40 }, { square: "6e", age: 44 },
    { square: "4h", age: 45 }, { square: "2g", age: 47 },
    { square: "5b", age: 57 }, { square: "5e", age: 60 },
  ],
};
const coveredKingOptions = {
  profile,
  seed: "fixture:v46",
  recentMoves: [
    "P*5e", "5c5b", "5g4f", "6g6f", "4f5e", "P*5c", "5c5b+", "9i9h",
    "5h6g", "6g5f", "5i6i", "6i7h", "5e4d", "4d5c", "6f6e", "3i4h",
    "2h4h", "P*5i", "5i5h", "4g4f", "5f6e", "N*6i", "7h6i", "6i7h",
    "S*3i", "P*5f", "8h7i", "8i7g", "R*5i", "7h7g", "7g8h", "8h9i",
    "P*7f", "P*2f", "6e5d", "5c4b", "5d5c", "5c4b", "G*8i", "4f4e",
    "4e4d", "7i5g", "N*4g", "4g5e", "5e4c+", "N*6g", "6g5e", "5e4c",
    "4c5a+", "5g6f", "6f5e", "5e6d", "G*6h", "8i8h", "9i8h", "8h9i",
    "9i8i", "8i9i", "5i8i", "B*5i", "N*4i", "9i8i", "8i7i", "7i6i",
  ],
  forbiddenMoves: [],
  foulMoves: [],
  pastFoulMoves: ["7i6h", "7i7h", "2h5h", "7i6h", "7i7h", "P*7h", "N*5g", "5e7c+", "8i9i"],
};

test("v46 keeps a same-turn short ray prefix ahead of the final king fallback", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(shortRayState, shortRayOptions);
  assert.equal(choice.usi, "5a4a");
  assert.notEqual(choice.usi, "3b4b");
  assert.equal(choice.features.kingMove, 0);
});

test("v46 uses the final king fallback when a fully covered escape exists", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(coveredKingState, coveredKingOptions);
  assert.equal(choice.usi, "6i7i");
  assert.notEqual(choice.usi, "6h5h");
  assert.equal(choice.features.kingMove, 1);
});
