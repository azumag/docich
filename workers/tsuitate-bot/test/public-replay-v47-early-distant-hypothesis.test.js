import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const state = {
  "ruleset": "tsuitate-9x9",
  "color": "w",
  "turn": "w",
  "moveNumber": 84,
  "pieces": [
    {
      "square": "1a",
      "role": "L"
    },
    {
      "square": "1c",
      "role": "P"
    },
    {
      "square": "2a",
      "role": "N"
    },
    {
      "square": "2b",
      "role": "B"
    },
    {
      "square": "2c",
      "role": "P"
    },
    {
      "square": "3b",
      "role": "S"
    },
    {
      "square": "3c",
      "role": "P"
    },
    {
      "square": "4a",
      "role": "R"
    },
    {
      "square": "4c",
      "role": "P"
    },
    {
      "square": "5d",
      "role": "G"
    },
    {
      "square": "5e",
      "role": "P"
    },
    {
      "square": "6a",
      "role": "G"
    },
    {
      "square": "6d",
      "role": "P"
    },
    {
      "square": "8a",
      "role": "B"
    },
    {
      "square": "8c",
      "role": "P"
    },
    {
      "square": "9a",
      "role": "L"
    },
    {
      "square": "9b",
      "role": "K"
    },
    {
      "square": "9c",
      "role": "P"
    }
  ],
  "hand": {
    "P": 1,
    "R": 1,
    "N": 1,
    "S": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 3,
  "knownEnemies": [
    {
      "square": "5h",
      "age": 1
    },
    {
      "square": "8b",
      "age": 9
    },
    {
      "square": "7c",
      "age": 11
    },
    {
      "square": "7b",
      "age": 15
    },
    {
      "square": "6c",
      "age": 18
    },
    {
      "square": "6b",
      "age": 22
    },
    {
      "square": "5c",
      "age": 27
    }
  ]
};
const options = {
  profile,
  seed: "fixture:v47",
  recentMoves: [],
  forbiddenMoves: ["9b8b"],
  foulMoves: ["9b8b"],
  pastFoulMoves: [],
};

test("v47 uses a weak distant check hypothesis only while recovery budget remains", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const early = chooseMove({ ...state, attemptBudget: 3 }, options);
  assert.equal(early.usi, "8c8d");
  assert.equal(early.features.kingMove, 0);
  const late = chooseMove({ ...state, attemptBudget: 2 }, options);
  assert.equal(late.usi, "6a5b");
});
