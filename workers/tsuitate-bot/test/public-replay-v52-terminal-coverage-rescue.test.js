import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const optionsWithProfile = (options) => ({ profile, ...options });

const slackState = {
  "ruleset": "tsuitate-9x9",
  "color": "b",
  "turn": "b",
  "moveNumber": 85,
  "pieces": [
    {
      "square": "1g",
      "role": "P"
    },
    {
      "square": "1i",
      "role": "L"
    },
    {
      "square": "2g",
      "role": "P"
    },
    {
      "square": "2i",
      "role": "N"
    },
    {
      "square": "3g",
      "role": "P"
    },
    {
      "square": "4i",
      "role": "P"
    },
    {
      "square": "5a",
      "role": "+P"
    },
    {
      "square": "5i",
      "role": "K"
    },
    {
      "square": "7g",
      "role": "P"
    },
    {
      "square": "8c",
      "role": "+P"
    },
    {
      "square": "8h",
      "role": "S"
    },
    {
      "square": "8i",
      "role": "N"
    },
    {
      "square": "9g",
      "role": "P"
    },
    {
      "square": "9i",
      "role": "L"
    }
  ],
  "hand": {
    "P": 2,
    "B": 1,
    "R": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "5h",
      "age": 2
    },
    {
      "square": "6i",
      "age": 4
    },
    {
      "square": "5g",
      "age": 15
    },
    {
      "square": "5f",
      "age": 18
    },
    {
      "square": "4c",
      "age": 21
    },
    {
      "square": "4f",
      "age": 23
    },
    {
      "square": "8f",
      "age": 25
    },
    {
      "square": "5b",
      "age": 29
    },
    {
      "square": "8g",
      "age": 33
    },
    {
      "square": "5e",
      "age": 39
    }
  ]
};
const slackOptions = optionsWithProfile({
  "seed": "fixture:v52-terminal-coverage-slack",
  "recentMoves": [
    "6i5h",
    "5g5f",
    "5f5e",
    "5h5g",
    "4i5h",
    "4g4f",
    "3i4h",
    "5h4g",
    "4g5f",
    "5f6e",
    "6e5d",
    "5d5c",
    "5c5b",
    "4h4g",
    "5g6f",
    "6f5e",
    "4g5h",
    "P*8d",
    "8d8c+",
    "5e5d",
    "5d4c",
    "6g6f",
    "5h6g",
    "6g5f",
    "G*4i",
    "4i4h",
    "4h5g",
    "P*4i",
    "6f6e",
    "6e6d",
    "6d6c+",
    "P*6i",
    "6c5b",
    "5b5a",
    "7i8h",
    "2h5h",
    "5i5h",
    "P*5i",
    "5h4g",
    "5i5h",
    "4g5h",
    "5h5i"
  ],
  "forbiddenMoves": [
    "5i6i"
  ],
  "foulMoves": [
    "5i6i"
  ],
  "pastFoulMoves": [
    "5i6i",
    "7i6h",
    "P*8f",
    "5h6i",
    "5h4h",
    "4g3h",
    "4i4h",
    "4g4h"
  ]
});
const marginState = {
  "ruleset": "tsuitate-9x9",
  "color": "b",
  "turn": "b",
  "moveNumber": 81,
  "pieces": [
    {
      "square": "1g",
      "role": "P"
    },
    {
      "square": "1i",
      "role": "L"
    },
    {
      "square": "2g",
      "role": "P"
    },
    {
      "square": "3g",
      "role": "N"
    },
    {
      "square": "5c",
      "role": "+N"
    },
    {
      "square": "5e",
      "role": "G"
    },
    {
      "square": "6f",
      "role": "P"
    },
    {
      "square": "6i",
      "role": "K"
    },
    {
      "square": "8g",
      "role": "P"
    },
    {
      "square": "8h",
      "role": "B"
    },
    {
      "square": "9g",
      "role": "P"
    },
    {
      "square": "9i",
      "role": "L"
    }
  ],
  "hand": {
    "P": 6,
    "G": 2,
    "S": 2,
    "N": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "5h",
      "age": 2
    },
    {
      "square": "5i",
      "age": 8
    },
    {
      "square": "4g",
      "age": 12
    },
    {
      "square": "7g",
      "age": 18
    },
    {
      "square": "5f",
      "age": 21
    },
    {
      "square": "5b",
      "age": 31
    }
  ]
};
const marginOptions = optionsWithProfile({
  "seed": "fixture:v52-terminal-coverage-slack",
  "recentMoves": [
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
    "6g6f",
    "5g5f",
    "P*5d",
    "5d5c",
    "4h5g",
    "5g5f",
    "7i6h",
    "6h5g",
    "5g5f",
    "P*5e",
    "5h6g",
    "6g5f",
    "8i7g",
    "5f5e",
    "7g6e",
    "6e5c+",
    "5i4i",
    "4i3i",
    "B*5i",
    "3i4i",
    "2i3g",
    "2h3h",
    "4i5i",
    "5i6i",
    "6i5i",
    "5i6i",
    "6i5i",
    "3h5h",
    "5i5h",
    "5h6i"
  ],
  "forbiddenMoves": [],
  "foulMoves": [],
  "pastFoulMoves": [
    "2h5h",
    "2h4h",
    "2h3h",
    "5i4h",
    "5i4h",
    "6i7i",
    "6i7i",
    "3h6h"
  ]
});

test("v52 rescues exposed terminal king fallbacks across the widened coverage boundary", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v53");
  assert.equal(chooseMove(slackState, slackOptions).usi, "5i5h");
  assert.equal(chooseMove(marginState, marginOptions).usi, "6i5h");
});
