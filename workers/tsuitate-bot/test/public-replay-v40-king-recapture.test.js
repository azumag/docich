import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view shapes distilled from public replay turns. In the first position the
 * king can step onto the age-2 capture-evidence square 5c, but that destination
 * is exposed to many hidden rays; in the real game v39 probed 6b5c and it was
 * rejected as a self-check before B*3a was accepted. Outside check, evidence
 * proves only that an enemy was there, not that the king can capture it safely.
 * v40 keeps fresh evidence recaptures for non-king pieces, but admits a king
 * recapture into that dedicated evidence pool only in the low-exposure tier.
 */
const exposedKingRecapture = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 80,
  pieces: [
    { square: "1a", role: "L" },
    { square: "1c", role: "P" },
    { square: "2c", role: "P" },
    { square: "4d", role: "P" },
    { square: "5a", role: "G" },
    { square: "5g", role: "+N" },
    { square: "6b", role: "K" },
    { square: "6d", role: "P" },
    { square: "7c", role: "P" },
    { square: "8a", role: "N" },
    { square: "8b", role: "R" },
    { square: "8c", role: "P" },
    { square: "9a", role: "L" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 1, R: 1, S: 2, B: 1 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 6,
  knownEnemies: [
    { square: "5c", age: 2 },
    { square: "6c", age: 4 },
    { square: "4b", age: 8 },
    { square: "3c", age: 14 },
    { square: "5d", age: 17 },
    { square: "5f", age: 23 },
    { square: "5h", age: 25 },
  ],
};

/**
 * In this second public-replay position, v39 used the ordinary move 6e5f while
 * the age-3 evidence square 5d was still a plausible delayed capture for the
 * silver on 6e. v40 may reorder toward that older evidence only when the normal
 * choice was already a non-king move; it never uses the older tier to suppress
 * a drop choice.
 */
const olderEvidenceMove = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 56,
  pieces: [
    { square: "1a", role: "L" },
    { square: "1c", role: "P" },
    { square: "2a", role: "N" },
    { square: "2b", role: "B" },
    { square: "2c", role: "P" },
    { square: "3c", role: "P" },
    { square: "4a", role: "K" },
    { square: "4c", role: "P" },
    { square: "5b", role: "P" },
    { square: "6d", role: "P" },
    { square: "6e", role: "S" },
    { square: "7c", role: "P" },
    { square: "9b", role: "L" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 2 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "5d", age: 3 },
    { square: "5g", age: 4 },
    { square: "7a", age: 7 },
    { square: "5h", age: 8 },
    { square: "8a", age: 9 },
    { square: "5e", age: 11 },
    { square: "8c", age: 14 },
  ],
};

test("v40 does not send the king onto a high-exposure evidence square outside check", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(exposedKingRecapture, { profile, seed: "fixture:king-recapture-exposure" });
  assert.equal(choice.usi, "B*3a");
  assert.notEqual(choice.usi, "6b5c");
});

test("v40 reorders an existing non-king move toward age-3 capture evidence", () => {
  const choice = chooseMove(olderEvidenceMove, { profile, seed: "fixture:older-evidence-move" });
  assert.equal(choice.usi, "6e5d");
});
