import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const terminalEvidenceState = {
  "ruleset": "tsuitate-9x9",
  "color": "b",
  "turn": "b",
  "moveNumber": 127,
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
      "square": "2h",
      "role": "S"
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
      "square": "3i",
      "role": "K"
    },
    {
      "square": "4a",
      "role": "+P"
    },
    {
      "square": "4f",
      "role": "S"
    },
    {
      "square": "5a",
      "role": "+P"
    },
    {
      "square": "5i",
      "role": "P"
    },
    {
      "square": "6f",
      "role": "G"
    },
    {
      "square": "7g",
      "role": "N"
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
      "square": "9f",
      "role": "P"
    },
    {
      "square": "9i",
      "role": "L"
    }
  ],
  "hand": {
    "P": 4,
    "B": 1,
    "R": 1,
    "G": 2
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "4h",
      "age": 12
    },
    {
      "square": "6c",
      "age": 18
    },
    {
      "square": "5d",
      "age": 19
    },
    {
      "square": "4c",
      "age": 20
    },
    {
      "square": "6i",
      "age": 31
    },
    {
      "square": "4g",
      "age": 34
    },
    {
      "square": "5h",
      "age": 36
    },
    {
      "square": "5e",
      "age": 46
    }
  ]
};
const terminalEvidenceOptions = {
  profile,
  ...{
  "seed": "fixture:v49-terminal-evidence",
  "recentMoves": [
    "5g5f",
    "4i5h",
    "5h5g",
    "6i5h",
    "5f5e",
    "5e5d",
    "5d5c+",
    "P*5e",
    "5c5b",
    "5b5a",
    "5g6f",
    "6f5e",
    "B*4i",
    "4g4f",
    "6g6f",
    "7i6h",
    "6h5g",
    "5h6g",
    "5g4f",
    "4f5e",
    "5e4f",
    "4i5h",
    "2h5h",
    "G*4i",
    "P*4g",
    "6g6f",
    "P*6i",
    "4i5h",
    "9g9f",
    "5h4g",
    "5i4i",
    "4i3h",
    "P*4i",
    "3i2h",
    "B*5i",
    "R*7h",
    "5i4h",
    "4i4h",
    "G*5i",
    "P*5d",
    "4g4h",
    "P*4d",
    "4d4c+",
    "P*6d",
    "6d6c+",
    "P*4b",
    "5i4h",
    "4h4i",
    "4i4h",
    "7h4h",
    "4b4a+",
    "3h4h",
    "4h3i",
    "3i4h",
    "4h3i",
    "3i4h",
    "4h3i",
    "3i4h",
    "4h3i",
    "P*5i",
    "3i4h",
    "8i7g",
    "4h3i"
  ],
  "forbiddenMoves": [],
  "foulMoves": [],
  "pastFoulMoves": []
},
};

test("v49 final check response uses old capture evidence only on the last attempt", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v53");
  const finalDecision = chooseMove(terminalEvidenceState, terminalEvidenceOptions);
  assert.equal(finalDecision.usi, "3i4h");
  const earlierDecision = chooseMove({ ...terminalEvidenceState, attemptBudget: 2 }, terminalEvidenceOptions);
  assert.equal(earlierDecision.usi, "3i3h");
});
