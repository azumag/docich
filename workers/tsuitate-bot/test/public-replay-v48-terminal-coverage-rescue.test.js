import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const exposedState = {
  "ruleset": "tsuitate-9x9",
  "color": "b",
  "turn": "b",
  "moveNumber": 69,
  "pieces": [
    {
      "square": "1g",
      "role": "P"
    },
    {
      "square": "1h",
      "role": "L"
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
      "square": "4e",
      "role": "P"
    },
    {
      "square": "5a",
      "role": "+P"
    },
    {
      "square": "5f",
      "role": "P"
    },
    {
      "square": "5i",
      "role": "K"
    },
    {
      "square": "6i",
      "role": "P"
    },
    {
      "square": "7g",
      "role": "P"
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
    "S": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "4h",
      "age": 2
    },
    {
      "square": "2g",
      "age": 4
    },
    {
      "square": "5g",
      "age": 5
    },
    {
      "square": "6c",
      "age": 13
    },
    {
      "square": "4c",
      "age": 18
    },
    {
      "square": "5e",
      "age": 26
    },
    {
      "square": "5d",
      "age": 30
    }
  ]
};
const exposedOptions = {
  profile,
  seed: "fixture:v48",
  recentMoves: [
    "5g5f",
    "4i5h",
    "5f5e",
    "5e5d",
    "5h5g",
    "6i5h",
    "5g6f",
    "6f5e",
    "4g4f",
    "6g6f",
    "6f6e",
    "7i6h",
    "6h5g",
    "4f4e",
    "4e4d",
    "4d4c+",
    "P*4i",
    "6e6d",
    "1i1h",
    "3i4h",
    "6d6c+",
    "P*6i",
    "P*5c",
    "4i4h",
    "5c5b+",
    "5h4h",
    "P*4e",
    "2h4h",
    "5b5a",
    "P*5f",
    "4h4g",
    "4g4h",
    "5i4h",
    "4h5i"
  ],
  forbiddenMoves: [
    "5i6h",
    "5i4h"
  ],
  foulMoves: [
    "5i6h",
    "5i4h"
  ],
  pastFoulMoves: [
    "5i4h",
    "5i4h",
    "5i6h",
    "5i5h",
    "4g5g",
    "5i4i",
    "4h3i"
  ],
};
const shelteredState = {
  "ruleset": "tsuitate-9x9",
  "color": "b",
  "turn": "b",
  "moveNumber": 53,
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
      "square": "4g",
      "role": "P"
    },
    {
      "square": "4i",
      "role": "R"
    },
    {
      "square": "5a",
      "role": "+P"
    },
    {
      "square": "5b",
      "role": "+P"
    },
    {
      "square": "5c",
      "role": "+N"
    },
    {
      "square": "5g",
      "role": "G"
    },
    {
      "square": "6g",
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
    "P": 2,
    "S": 1,
    "G": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "7g",
      "age": 8
    },
    {
      "square": "3b",
      "age": 9
    },
    {
      "square": "5e",
      "age": 16
    }
  ]
};
const shelteredOptions = {
  profile,
  seed: "fixture:v48-negative",
  recentMoves: [
    "6i5h",
    "5g5f",
    "5h5g",
    "4i5h",
    "5f5e",
    "5e5d",
    "5d5c+",
    "P*5e",
    "5c5b",
    "5b5a",
    "2h3h",
    "3i4h",
    "7i6h",
    "4h5g",
    "6h5g",
    "B*2c",
    "2c3b+",
    "P*5c",
    "8i7g",
    "5c5b+",
    "5h5g",
    "3h4h",
    "7g6e",
    "4h4i",
    "5i6i",
    "6e5c+"
  ],
  forbiddenMoves: [
    "6i5i",
    "5g5h",
    "6i5h"
  ],
  foulMoves: [
    "6i5i",
    "5g5h",
    "6i5h"
  ],
  pastFoulMoves: [
    "5i4i",
    "4h5h",
    "4h6h",
    "5g5h",
    "4i4h",
    "5i4h"
  ],
};

test("v48 terminal fallback prefers a much better covered escape only when exposure is already high", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const exposed = chooseMove(exposedState, exposedOptions);
  assert.equal(exposed.usi, "5i5h");
  const sheltered = chooseMove(shelteredState, shelteredOptions);
  assert.equal(sheltered.usi, "6i7i");
});
