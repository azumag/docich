import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const staleEscapeState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 46,
  pieces: [
    {
      square: "1a",
      role: "L"
    },
    {
      square: "1c",
      role: "P"
    },
    {
      square: "2a",
      role: "N"
    },
    {
      square: "2b",
      role: "B"
    },
    {
      square: "2c",
      role: "P"
    },
    {
      square: "3c",
      role: "P"
    },
    {
      square: "4c",
      role: "P"
    },
    {
      square: "5b",
      role: "K"
    },
    {
      square: "5d",
      role: "P"
    },
    {
      square: "5i",
      role: "+P"
    },
    {
      square: "6d",
      role: "P"
    },
    {
      square: "7c",
      role: "P"
    },
    {
      square: "8a",
      role: "N"
    },
    {
      square: "8c",
      role: "P"
    },
    {
      square: "9a",
      role: "L"
    },
    {
      square: "9c",
      role: "P"
    }
  ],
  hand: {
    P: 1
  },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    {
      square: "6f",
      age: 4
    },
    {
      square: "5c",
      age: 5
    },
    {
      square: "5g",
      age: 8
    },
    {
      square: "5f",
      age: 16
    }
  ]
};
const staleEscapeRecent = [
  "5c5d",
  "4a5b",
  "5b5c",
  "5d5e",
  "6a5b",
  "5e5f",
  "3a4b",
  "7a6b",
  "5c6d",
  "4b5c",
  "6d5e",
  "6b5c",
  "P*5g",
  "5b5c",
  "P*5h",
  "5h5i+",
  "6c6d",
  "5e6f",
  "P*5b",
  "8b5b",
  "P*5d",
  "5a5b"
];
const neighborDropState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 50,
  pieces: [
    {
      square: "1a",
      role: "L"
    },
    {
      square: "1c",
      role: "P"
    },
    {
      square: "2b",
      role: "P"
    },
    {
      square: "4a",
      role: "G"
    },
    {
      square: "4d",
      role: "G"
    },
    {
      square: "5a",
      role: "K"
    },
    {
      square: "5c",
      role: "S"
    },
    {
      square: "5d",
      role: "G"
    },
    {
      square: "5e",
      role: "P"
    },
    {
      square: "6c",
      role: "P"
    },
    {
      square: "7c",
      role: "P"
    },
    {
      square: "8a",
      role: "N"
    },
    {
      square: "8b",
      role: "R"
    },
    {
      square: "8c",
      role: "P"
    },
    {
      square: "9a",
      role: "L"
    },
    {
      square: "9c",
      role: "P"
    }
  ],
  hand: {
    P: 3
  },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    {
      square: "5g",
      age: 4
    },
    {
      square: "4g",
      age: 6
    },
    {
      square: "3c",
      age: 8
    },
    {
      square: "2c",
      age: 9
    }
  ]
};
const neighborDropRecent = [
  "5c5d",
  "4a5b",
  "5b5c",
  "5d5e",
  "6a5b",
  "5e5f",
  "5f5g+",
  "P*5e",
  "4c4d",
  "7a6b",
  "5b4c",
  "4c5d",
  "4d4e",
  "5c4d",
  "6b5c",
  "4e4f",
  "2a3c",
  "4f4g+",
  "3c4e",
  "4e5g+",
  "G*4a",
  "3a2b",
  "P*2a",
  "2a2b"
];
const neighborDropTwoState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 85,
  pieces: [
    {
      square: "1g",
      role: "P"
    },
    {
      square: "1h",
      role: "K"
    },
    {
      square: "1i",
      role: "L"
    },
    {
      square: "2g",
      role: "P"
    },
    {
      square: "2i",
      role: "N"
    },
    {
      square: "3g",
      role: "P"
    },
    {
      square: "4e",
      role: "P"
    },
    {
      square: "5f",
      role: "G"
    },
    {
      square: "5g",
      role: "S"
    },
    {
      square: "5i",
      role: "G"
    },
    {
      square: "6i",
      role: "P"
    },
    {
      square: "7h",
      role: "P"
    },
    {
      square: "8g",
      role: "P"
    },
    {
      square: "9g",
      role: "P"
    },
    {
      square: "9i",
      role: "L"
    }
  ],
  hand: {
    P: 4,
    N: 1,
    R: 1
  },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 7,
  knownEnemies: [
    {
      square: "2h",
      age: 2
    },
    {
      square: "3h",
      age: 5
    },
    {
      square: "4c",
      age: 8
    },
    {
      square: "5b",
      age: 13
    },
    {
      square: "7i",
      age: 17
    },
    {
      square: "6g",
      age: 24
    },
    {
      square: "7g",
      age: 25
    }
  ]
};
const neighborDropTwoRecent = [
  "4i5h",
  "5g5f",
  "5f5e",
  "5e5d",
  "5d5c+",
  "P*5f",
  "5h5g",
  "6i5h",
  "5c5b",
  "3i4h",
  "4g4f",
  "4f4e",
  "5g5f",
  "P*5d",
  "8i7g",
  "8h7g",
  "N*4i",
  "4i5g",
  "5h6g",
  "6g7g",
  "7g6g",
  "6g5f",
  "5i4i",
  "4i3i",
  "P*6i",
  "4h5g",
  "5d5c",
  "2h3h",
  "5c5b+",
  "N*5i",
  "5i4g",
  "3h4h",
  "4g5e",
  "5e4c+",
  "G*5i",
  "P*7h",
  "4h3h",
  "3i3h",
  "B*3i",
  "3i2h",
  "3h2h",
  "2h1h"
];
const neighborDropTwoPast = [
  "3h2h",
  "5i4h",
  "1i1h"
];

test("v38 uses bounded stale evidence when ordering king escapes", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(staleEscapeState, {
    profile, seed: "fixture:v38-stale-escape", recentMoves: staleEscapeRecent,
  });
  assert.equal(choice.usi, "5b5a");
  assert.notEqual(choice.usi, "5b4b");
  assert.equal(choice.features.kingMove, 1);
});

test("v38 reorders drops away from same-turn occupied-drop evidence", () => {
  const fouls = ["P*4f"];
  const state = {
    ...neighborDropState,
    attemptBudget: neighborDropState.attemptBudget - 1,
    knownEnemies: [{ square: "4f", age: 0 }, ...neighborDropState.knownEnemies],
  };
  const choice = chooseMove(state, {
    profile, seed: "fixture:v38-neighbor-drop", recentMoves: neighborDropRecent,
    forbiddenMoves: [...fouls], foulMoves: [...fouls], pastFoulMoves: [],
  });
  assert.equal(choice.usi, "P*4h");
  assert.notEqual(choice.usi, "P*3f");
});

test("v38 reorders drops away from age-two occupied evidence", () => {
  const fouls = ["1h2h"];
  const state = { ...neighborDropTwoState, attemptBudget: neighborDropTwoState.attemptBudget - 1 };
  const choice = chooseMove(state, {
    profile, seed: "fixture:v38-neighbor-drop2", recentMoves: neighborDropTwoRecent,
    forbiddenMoves: [...fouls], foulMoves: [...fouls], pastFoulMoves: neighborDropTwoPast,
  });
  assert.equal(choice.usi, "N*8i");
  assert.notEqual(choice.usi, "N*3i");
});
