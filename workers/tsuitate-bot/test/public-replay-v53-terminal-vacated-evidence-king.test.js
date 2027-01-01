import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const terminalState = {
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
      "square": "3a",
      "role": "S"
    },
    {
      "square": "3b",
      "role": "K"
    },
    {
      "square": "3c",
      "role": "P"
    },
    {
      "square": "5b",
      "role": "G"
    },
    {
      "square": "5c",
      "role": "B"
    },
    {
      "square": "6d",
      "role": "S"
    },
    {
      "square": "6e",
      "role": "P"
    },
    {
      "square": "6f",
      "role": "G"
    },
    {
      "square": "7c",
      "role": "P"
    },
    {
      "square": "8a",
      "role": "N"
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
      "square": "9c",
      "role": "P"
    }
  ],
  "hand": {
    "P": 4,
    "R": 1
  },
  "inCheck": true,
  "opponentInCheck": false,
  "attemptBudget": 1,
  "knownEnemies": [
    {
      "square": "4c",
      "age": 0
    },
    {
      "square": "5g",
      "age": 2
    },
    {
      "square": "7b",
      "age": 4
    },
    {
      "square": "4g",
      "age": 7
    },
    {
      "square": "5e",
      "age": 9
    },
    {
      "square": "4a",
      "age": 14
    },
    {
      "square": "5a",
      "age": 17
    },
    {
      "square": "5h",
      "age": 26
    },
    {
      "square": "6a",
      "age": 30
    },
    {
      "square": "6c",
      "age": 31
    }
  ]
};

const terminalOptions = {
  profile,
  seed: "fixture:v53-terminal-vacated-evidence-king",
  ...{
  "recentMoves": [
    "4a5b",
    "5c5d",
    "5b5c",
    "5d5e",
    "6a5b",
    "5e5f",
    "5f5g+",
    "5b6c",
    "P*6a",
    "5c6c",
    "P*5e",
    "5a6a",
    "R*5a",
    "P*6e",
    "5g5h",
    "5a5b",
    "7a6b",
    "6b5c",
    "5b5c",
    "B*5a",
    "5a4b",
    "8b6b",
    "4b5c",
    "S*5a",
    "6a5a",
    "6b5b",
    "5b5c",
    "5a4a",
    "B*7a",
    "G*7b",
    "G*6d",
    "R*4e",
    "6d5e",
    "4e4g+",
    "S*6d",
    "7a5c",
    "4a3b",
    "3a4b",
    "G*5b",
    "5e6f",
    "4b3a"
  ],
  "forbiddenMoves": [],
  "foulMoves": [],
  "pastFoulMoves": [
    "6a7a",
    "6b7b",
    "6a5a",
    "6b5b",
    "6a7b",
    "6a5b",
    "G*4a",
    "3a4b",
    "P*5g"
  ]
}
};

test("v53 prefers the king capture when a terminal evidence capture opens an evidence ray", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v53");
  assert.equal(chooseMove(terminalState, terminalOptions).usi, "3b4c");

  const noVacatedEvidence = structuredClone(terminalState);
  noVacatedEvidence.knownEnemies = noVacatedEvidence.knownEnemies.filter((item) => item.square !== "7b");
  assert.equal(chooseMove(noVacatedEvidence, terminalOptions).usi, "5b4c");
});
