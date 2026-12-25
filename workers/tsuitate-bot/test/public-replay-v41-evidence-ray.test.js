import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view distilled from a public replay turn. The bishop on 5a and the rook
 * on 5b can both move to the age-5 evidence square 6b, which is the visible
 * response line. In the real game the bishop move was a self-check: moving it
 * off rank-a uncovered the fresh evidence endpoint 4a on the king's ray. v41
 * does not declare that endpoint's role or the move illegal; it only orders
 * the move that does not vacate that evidenced ray first.
 */
const evidencedRay = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 68,
  pieces: [
    { square: "1b", role: "L" },
    { square: "1d", role: "P" },
    { square: "3d", role: "P" },
    { square: "4c", role: "S" },
    { square: "4d", role: "P" },
    { square: "5a", role: "B" },
    { square: "5b", role: "R" },
    { square: "5e", role: "P" },
    { square: "5g", role: "G" },
    { square: "6a", role: "K" },
    { square: "6c", role: "P" },
    { square: "6d", role: "G" },
    { square: "7c", role: "P" },
    { square: "8c", role: "P" },
    { square: "9a", role: "L" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 2 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "5i", age: 1 },
    { square: "4a", age: 1 },
    { square: "8a", age: 2 },
    { square: "6b", age: 5 },
    { square: "2a", age: 17 },
    { square: "2b", age: 20 },
    { square: "2c", age: 21 },
    { square: "5h", age: 24 },
  ],
};

test("v41 prefers the response that does not uncover a fresh evidence ray", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(evidencedRay, { profile, seed: "fixture:v41-evidence-ray" });
  assert.equal(choice.usi, "5b6b");
  assert.notEqual(choice.usi, "5a6b");
});
