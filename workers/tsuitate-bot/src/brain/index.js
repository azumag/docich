/** Site-independent, visible-information-only Tsuitate move selection. */
// Keep src/docich/tsuitate_brain_changelog.json contiguous: the broadcast
// corner speaks only complete reviewed version-to-version strategy summaries.
export const BRAIN_VERSION = "tsuitate-brain-v53";
const ROLES = new Set(["P", "L", "N", "S", "G", "B", "R", "K", "+P", "+L", "+N", "+S", "+B", "+R"]);
const HAND_ROLES = ["P", "L", "N", "S", "G", "B", "R"];
const HAND_LIMITS = { P: 18, L: 4, N: 4, S: 4, G: 4, B: 2, R: 2 };
// Own-view capture evidence: a square our own piece left without our move now
// holds an opponent piece. `age` counts our turns since that observation.
const KNOWN_ENEMY_LIMIT = 40;
const RECAPTURE_AGE_LIMIT = 2;
const RECAPTURE_MOVE_ORDER_AGE_LIMIT = 4;
const RECAPTURE_MOVE_ORDER_MARGIN = 2;
const KING_RECAPTURE_EXPOSURE_LIMIT = 15;
// A king move onto the freshest capture-evidence square can remove the checker
// itself. Age 0/1 is the fresh tier visible at the start of our turn; older
// squares have survived too many opponent-move opportunities for this ordering.
const KING_EVIDENCE_AGE_LIMIT = 1;
// A long move crosses squares we cannot see, so it can be blocked and foul.
// This only lowers the ordering score; it never claims a move is legal or not.
const PATH_RISK_WEIGHT = 0.25;
// A long move over several unseen squares is not just slightly risky: the
// first unknown square may already block it. v15 lost a real game retrying
// long promoted bishop rays (10 blocked fouls); this extra per-square penalty
// beyond the first unknown keeps such rays below shorter safe moves.
const DEEP_PATH_PENALTY = 1.5;
// In the check-response pool a move near the king is a more likely block of a
// hidden checker than a distant probe. v29 widened that priority radius to two
// squares; v35 narrowed it back to one after the larger same-position replay
// archive favored visible escapes over two-square speculative responses.
const CLOSE_RESPONSE_DISTANCE = 1;
const CLOSE_RESPONSE_PRIORITY = 2;
const FINAL_NO_KING_DROP_RESPONSE_PRIORITY = 3;
// Distant knight hypotheses carry no normal coverage weight because their
// multiplicity is noise. On the final response, exactly one active knight
// origin is concentrated enough to order its capture ahead of a blocking drop.
const FINAL_LONE_KNIGHT_CAPTURE_RESPONSE_PRIORITY = 4;
// While checked, a visible king escape is tried before a blind block/capture.
// The 2026-11-24 50-game replay A/B found that probing even highly exposed
// escapes first reduced fouls and foul-limit losses versus switching to blocks
// at 18; the final single attempt still uses the response pool. Ordering only:
// this threshold never claims any move is legal.
const ESCAPE_EXPOSURE_LIMIT = 48;
// Weighted single-checker hypotheses are only ordering evidence. Fresh adjacent
// capture evidence is strong but not proof that the piece is the checker. Distant
// hypotheses carry no weight in v20: their large multiplicity was ordering noise,
// while fresh evidence still has its own response tier outside this coverage score.
const CHECK_HYPOTHESIS_RESPONSE_WEIGHT = 10;
const CHECK_HYPOTHESIS_RESPONSE_THRESHOLD = 0.3;
const CHECK_HYPOTHESIS_MIN_ATTEMPT_BUDGET = 2;
const LOW_RISK_KING_PROBE_LIMIT = 15;
const FRESH_EVIDENCE_HYPOTHESIS_WEIGHT = 100;
const DISTANT_CHECK_HYPOTHESIS_WEIGHT = 0;
const EARLY_DISTANT_CHECK_HYPOTHESIS_WEIGHT = 0.02;
const EARLY_DISTANT_CHECK_MIN_ATTEMPT_BUDGET = 3;
const DISTANT_AGE2_EVIDENCE_HYPOTHESIS_WEIGHT = 0.2;
const FRESH_EVIDENCE_DISTANT_HYPOTHESIS_WEIGHT = 0.1;
const FRESH_EVIDENCE_ESCAPE_WEIGHT = 5;
const RECENT_EVIDENCE_ESCAPE_WEIGHT = 8;
const STALE_EVIDENCE_ESCAPE_WEIGHT = 2;
const ESCAPE_EVIDENCE_AGE_LIMIT = 7;
// A failed king probe is only soft evidence: the foul may have come from a
// second hidden attacker rather than the original checker. These factors
// re-order hypotheses within the same turn; they never eliminate one.
const KING_FOUL_HYPOTHESIS_SUPPORT = 4;
const KING_FOUL_HYPOTHESIS_OPPOSE = 0.5;
const KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT = 8;
const CHECK_STALE_EVIDENCE_AGE_LIMIT = 4;
const CHECK_AGE2_EVIDENCE_HYPOTHESIS_WEIGHT = 5;
const CHECK_EVIDENCE_RESPONSE_COVERAGE_THRESHOLD = 0.3;
const FINAL_LOW_COVERAGE_RESPONSE_THRESHOLD = 0.25;
const FINAL_VACATED_EVIDENCE_COVERAGE_THRESHOLD = 0.55;
const FINAL_LOW_COVERAGE_BASE_THRESHOLD = 0.15;
const FINAL_LOW_RISK_FALLBACK_LIMIT = 20;
const FINAL_FALLBACK_COVERAGE_RESCUE_MARGIN = 0.3;
const FINAL_FALLBACK_COVERAGE_RESCUE_EXPOSURE_SLACK = 16;
const FINAL_FALLBACK_COVERAGE_RESCUE_MIN_EXPOSURE = 25;
const DROP_HOME_RANK_WEIGHT = 0.30;
const DROP_EVIDENCE_NEIGHBOR_AGE_LIMIT = 3;
const DROP_EVIDENCE_NEIGHBOR_WEIGHT = 1;
const VACATED_KING_RAY_HIDDEN_TAIL_LIMIT = 3;
const VACATED_KING_RAY_LATE_ATTEMPT_BUDGET = 2;
const VACATED_KING_RAY_SCORE_WEIGHT = 0.2;
// Capture evidence also marks the nearest visible endpoint of a ray that a
// moving piece may uncover. Fresh evidence is more likely still to be there,
// but every tier is only ordering evidence; the server decides legality.
const VACATED_KING_RAY_EVIDENCE_SCORE_WEIGHT = 0.5;
// Cross-turn move memory is only ordering evidence, never a legality claim.
// Outside check a non-king move can self-check only by vacating a ray on the
// own king, and such pins persist while the hidden attacker holds the line, so
// even the first past foul is meaningful for one-step jumps and visibly clear
// paths. v29 gated the same penalty on two fouls over paths with unknown
// squares; the same-position replay archive favored using the first occurrence
// for every non-king non-drop move. King moves keep their own escape ordering.
const PAST_RAY_FOUL_SCORE_PENALTY = 1;
const PAST_DROP_FOUL_SCORE_PENALTY = 1;
const FEATURE_NAMES = ["advance", "centrality", "promotion", "drop", "kingMove", "distance", "repeat"];
const SQUARE = /^[1-9][a-i]$/;
const USI_MOVE = /^(?:[1-9][a-i][1-9][a-i]\+?|[PLNSGBR]\*[1-9][a-i])$/;
const GOLD = [[0, 1], [-1, 1], [1, 1], [-1, 0], [1, 0], [0, -1]];
const DIAGONALS = [[-1, -1], [-1, 1], [1, -1], [1, 1]];
const ORTHOGONALS = [[0, -1], [0, 1], [-1, 0], [1, 0]];

export const LEGACY_PROFILE = Object.freeze({
  schemaVersion: 1, id: "observed-sfen-heuristic-v1", policy: "legacy-v1",
});
export const LINEAR_PROFILE = Object.freeze({
  schemaVersion: 1,
  id: "linear-baseline-v1",
  policy: "linear-v1",
  weights: Object.freeze({
    advance: 1.2, centrality: 0.25, promotion: 1.4, drop: 0.25,
    kingMove: -0.35, distance: 0.1, repeat: -1.5,
  }),
  exploration: 0,
});

function record(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Return a fresh allowlisted profile, or null. No arbitrary model/code loading. */
export function validateProfile(raw) {
  if (!record(raw) || raw.schemaVersion !== 1
      || typeof raw.id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(raw.id)) return null;
  if (raw.policy === "legacy-v1") {
    return { schemaVersion: 1, id: raw.id, policy: raw.policy };
  }
  if (raw.policy !== "linear-v1" || !record(raw.weights)
      || typeof raw.exploration !== "number" || !Number.isFinite(raw.exploration)
      || raw.exploration < 0 || raw.exploration > 1) return null;
  const weights = {};
  for (const name of FEATURE_NAMES) {
    if (!Object.hasOwn(raw.weights, name) || typeof raw.weights[name] !== "number"
        || !Number.isFinite(raw.weights[name]) || Math.abs(raw.weights[name]) > 10) return null;
    weights[name] = raw.weights[name];
  }
  return { schemaVersion: 1, id: raw.id, policy: raw.policy, weights, exploration: raw.exploration };
}

/**
 * This boundary carries own pieces and own hand only; unknown squares are not
 * empty-square evidence. Adapters must filter site-specific ownership first.
 * Explicit opponent/unknown ownership is also excluded as defence in depth.
 */
export function normalizeObservation(raw) {
  if (!record(raw) || raw.ruleset !== "tsuitate-9x9"
      || !["b", "w"].includes(raw.color) || !["b", "w"].includes(raw.turn)
      || !Number.isSafeInteger(raw.moveNumber) || raw.moveNumber < 1
      || !Array.isArray(raw.pieces) || raw.pieces.length > 81 || !record(raw.hand)) return null;
  const pieces = [];
  const occupied = new Set();
  for (const piece of raw.pieces) {
    if (!record(piece)) return null;
    if ((Object.hasOwn(piece, "owner") && piece.owner !== raw.color)
        || (Object.hasOwn(piece, "color") && piece.color !== raw.color)) continue;
    if (typeof piece.square !== "string" || !SQUARE.test(piece.square) || !ROLES.has(piece.role)
        || occupied.has(piece.square)) return null;
    occupied.add(piece.square);
    pieces.push({ square: piece.square, role: piece.role });
  }
  pieces.sort((a, b) => rank(a.square) - rank(b.square) || file(b.square) - file(a.square));
  const hand = {};
  for (const role of HAND_ROLES) {
    const count = Object.hasOwn(raw.hand, role) ? raw.hand[role] : 0;
    if (!Number.isSafeInteger(count) || count < 0 || count > HAND_LIMITS[role]) return null;
    hand[role] = count;
  }
  const checks = {};
  for (const name of ["inCheck", "opponentInCheck"]) {
    const value = raw[name] ?? null;
    if (value !== null && typeof value !== "boolean") return null;
    checks[name] = value;
  }
  const attemptBudget = raw.attemptBudget ?? null;
  if (attemptBudget !== null && (!Number.isSafeInteger(attemptBudget)
      || attemptBudget < 0 || attemptBudget > 1001)) return null;
  const knownEnemies = [];
  if (Object.hasOwn(raw, "knownEnemies")) {
    if (!Array.isArray(raw.knownEnemies) || raw.knownEnemies.length > KNOWN_ENEMY_LIMIT) return null;
    const freshest = new Map();
    for (const item of raw.knownEnemies) {
      if (!record(item) || typeof item.square !== "string" || !SQUARE.test(item.square)
          || !Number.isSafeInteger(item.age) || item.age < 0 || item.age > 999) return null;
      if (!freshest.has(item.square) || item.age < freshest.get(item.square)) freshest.set(item.square, item.age);
    }
    for (const [key, age] of freshest) knownEnemies.push({ square: key, age });
  }
  return {
    ruleset: "tsuitate-9x9", color: raw.color, turn: raw.turn,
    moveNumber: raw.moveNumber, pieces, hand, ...checks, attemptBudget, knownEnemies,
  };
}

function file(square) { return Number(square[0]); }
function rank(square) { return square.charCodeAt(1) - 96; }
function square(fileNumber, rankNumber) { return `${fileNumber}${String.fromCharCode(96 + rankNumber)}`; }
function inBounds(fileNumber, rankNumber) { return fileNumber >= 1 && fileNumber <= 9 && rankNumber >= 1 && rankNumber <= 9; }
function mustPromote(color, role, rankNumber) {
  const finalRank = color === "b" ? rankNumber === 1 : rankNumber === 9;
  return (["P", "L"].includes(role) && finalRank)
    || (role === "N" && (color === "b" ? rankNumber <= 2 : rankNumber >= 8));
}
function promotionZone(color, rankNumber) { return color === "b" ? rankNumber <= 3 : rankNumber >= 7; }

function movement(role, forward, legacy) {
  if (["G", "+P", "+L", "+N", "+S"].includes(role)) {
    return { steps: GOLD.map(([x, y]) => [x, y * forward]), rays: [] };
  }
  if (role === "P") return { steps: [[0, forward]], rays: [] };
  if (role === "N") return { steps: [[-1, 2 * forward], [1, 2 * forward]], rays: [] };
  if (role === "S") {
    return { steps: [[0, forward], [-1, forward], [1, forward], [-1, -forward], [1, -forward]], rays: [] };
  }
  if (role === "K") return { steps: legacy ? [] : [...ORTHOGONALS, ...DIAGONALS], rays: [] };
  const rays = role === "L" ? [[0, forward]] : role.endsWith("B") ? DIAGONALS : ORTHOGONALS;
  const steps = role === "+B" ? ORTHOGONALS : role === "+R" ? DIAGONALS : [];
  return legacy ? { steps: [...rays, ...steps], rays: [] } : { steps, rays };
}

function candidatesFor(observation, legacy) {
  const occupied = new Set(observation.pieces.map((piece) => piece.square));
  // Capture evidence marks occupied squares: a drop there is a certain foul, so
  // it never enters the candidate set. Moves keep every own-piece candidate.
  const knownEnemy = new Set(observation.knownEnemies.map((item) => item.square));
  const knownEnemyRay = new Set(observation.knownEnemies
    .filter((item) => observation.inCheck !== true || item.age <= CHECK_STALE_EVIDENCE_AGE_LIMIT)
    .map((item) => item.square));
  const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  const forward = observation.color === "b" ? -1 : 1;
  const pieces = [...observation.pieces].sort((a, b) => Math.abs(file(a.square) - 5) - Math.abs(file(b.square) - 5)
    || rank(a.square) - rank(b.square) || file(b.square) - file(a.square));
  const candidates = [];
  for (const piece of pieces) {
    const sourceFile = file(piece.square); const sourceRank = rank(piece.square);
    const { steps, rays } = movement(piece.role, forward, legacy);
    const append = (destinationFile, destinationRank) => {
      const destination = square(destinationFile, destinationRank);
      const usi = `${piece.square}${destination}`;
      const mandatory = mustPromote(observation.color, piece.role, destinationRank);
      if (!mandatory) candidates.push({ usi, role: piece.role });
      if (mandatory || (!legacy && !piece.role.startsWith("+") && "PLNSBR".includes(piece.role)
          && (promotionZone(observation.color, sourceRank) || promotionZone(observation.color, destinationRank)))) {
        candidates.push({ usi: `${usi}+`, role: piece.role });
      }
    };
    for (const [dx, dy] of steps) {
      const x = sourceFile + dx; const y = sourceRank + dy;
      if (inBounds(x, y) && !occupied.has(square(x, y))) append(x, y);
    }
    for (const [dx, dy] of rays) {
      for (let step = 1; step <= 8; step += 1) {
        const x = sourceFile + dx * step; const y = sourceRank + dy * step;
        if (!inBounds(x, y) || occupied.has(square(x, y))) break;
        append(x, y);
        // 証拠のある相手駒のマスは、その先へは通れない。そのマス自体への
        // 着手は捕獲として成立するので到達してから射線を止める。王手中だけ、
        // さらに先により新しい証拠がある場合は古い証拠で止めず、新しい証拠への
        // 捕獲候補を残す。証拠の占有や合法手を断定するものではない。
        const evidenceKey = square(x, y);
        if (knownEnemyRay.has(evidenceKey)) {
          const blockerAge = evidenceAge.get(evidenceKey);
          let fresherBeyond = false;
          if (observation.inCheck === true) {
            for (let ahead = step + 1; ahead <= 8; ahead += 1) {
              const ax = sourceFile + dx * ahead;
              const ay = sourceRank + dy * ahead;
              if (!inBounds(ax, ay) || occupied.has(square(ax, ay))) break;
              const aheadAge = evidenceAge.get(square(ax, ay));
              if (aheadAge !== undefined && aheadAge < blockerAge) {
                fresherBeyond = true;
                break;
              }
            }
          }
          if (!fresherBeyond) break;
        }
      }
    }
  }
  if (!legacy) {
    const pawnFiles = new Set(observation.pieces.filter((piece) => piece.role === "P").map((piece) => file(piece.square)));
    for (const role of HAND_ROLES) {
      if (observation.hand[role] === 0) continue;
      for (let y = 1; y <= 9; y += 1) {
        for (let x = 9; x >= 1; x -= 1) {
          const destination = square(x, y);
          if (occupied.has(destination) || knownEnemy.has(destination) || mustPromote(observation.color, role, y)
              || (role === "P" && pawnFiles.has(x))) continue;
          candidates.push({ usi: `${role}*${destination}`, role });
        }
      }
    }
  }
  return candidates;
}

/** Necessary check-response geometry, not evidence of an enemy or a legal move. */
function checkResponses(observation, candidates) {
  const kings = observation.pieces.filter((piece) => piece.role === "K");
  if (kings.length !== 1) return candidates;
  const king = kings[0].square;
  const occupied = new Set(observation.pieces.map((piece) => piece.square));
  for (const item of observation.knownEnemies) {
    if (item.age <= CHECK_STALE_EVIDENCE_AGE_LIMIT) occupied.add(item.square);
  }
  const forward = observation.color === "b" ? -1 : 1;
  const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  return candidates.filter((candidate) => {
    if (candidate.role === "K") return true;
    const destination = candidate.usi.slice(2, 4);
    const dx = file(destination) - file(king); const dy = rank(destination) - rank(king);
    // A checking knight can only be captured by a move, not blocked by a drop.
    // Its origin is two ranks forward; own pieces between do not obstruct it.
    if (Math.abs(dx) === 1 && dy === 2 * forward) return candidate.usi[1] !== "*";
    if (dx !== 0 && dy !== 0 && Math.abs(dx) !== Math.abs(dy)) return false;
    const distance = Math.max(Math.abs(dx), Math.abs(dy));
    const destinationAge = evidenceAge.get(destination);
    for (let step = 1; step < distance; step += 1) {
      const crossing = square(file(king) + Math.sign(dx) * step,
        rank(king) + Math.sign(dy) * step);
      if (occupied.has(crossing)) {
        const blockerAge = evidenceAge.get(crossing);
        if (!(blockerAge !== undefined && destinationAge !== undefined && destinationAge < blockerAge)) return false;
      }
    }
    return true;
  });
}

/**
 * Visible-only exposure of a possible king escape: how many unknown squares
 * have an unobstructed line to the destination. Own pieces block and never
 * count as attackers, and no enemy piece is assumed. Unknown squares on our
 * own king's rays count double: the check must come from one of them, so they
 * are the most plausible hidden attackers. This orders candidates only; it
 * never claims a destination is legal.
 */
function escapeExposure(observation, king, destination) {
  const own = new Set(observation.pieces.map((piece) => piece.square));
  const escapeEvidenceAgeLimit = observation.knownEnemies.some((item) => item.age === 0)
    ? 1 : ESCAPE_EVIDENCE_AGE_LIMIT;
  const recentEnemy = new Map(observation.knownEnemies
    .filter((item) => item.age <= escapeEvidenceAgeLimit)
    .map((item) => [item.square, item.age]));
  const tf = file(destination);
  const tr = rank(destination);
  const kf = file(king);
  const kr = rank(king);
  const weight = (key) => {
    const dx = file(key) - kf;
    const dy = rank(key) - kr;
    if (dx !== 0 && dy !== 0 && Math.abs(dx) !== Math.abs(dy)) return 1;
    const distance = Math.max(Math.abs(dx), Math.abs(dy));
    for (let step = 1; step < distance; step += 1) {
      if (own.has(square(kf + Math.sign(dx) * step, kr + Math.sign(dy) * step))) return 1;
    }
    return 2;
  };
  const evidenceWeight = (key) => {
    const age = recentEnemy.get(key);
    return age === 0 ? FRESH_EVIDENCE_ESCAPE_WEIGHT
      : age === 1 ? RECENT_EVIDENCE_ESCAPE_WEIGHT : STALE_EVIDENCE_ESCAPE_WEIGHT;
  };
  let count = 0;
  for (const [dx, dy] of [...ORTHOGONALS, ...DIAGONALS]) {
    let x = tf;
    let y = tr;
    for (let step = 1; step <= 8; step += 1) {
      x += dx;
      y += dy;
      if (!inBounds(x, y)) break;
      const key = square(x, y);
      if (recentEnemy.has(key)) {
        count += weight(key) * evidenceWeight(key);
        break;
      }
      if (own.has(key)) break;
      count += weight(key);
    }
  }
  for (const [dx, dy] of [...ORTHOGONALS, ...DIAGONALS]) {
    const x = tf + dx;
    const y = tr + dy;
    const key = square(x, y);
    if (inBounds(x, y) && recentEnemy.has(key)) count += weight(key) * evidenceWeight(key);
    else if (inBounds(x, y) && !own.has(key)) count += weight(key);
  }
  const knightForward = observation.color === "b" ? 1 : -1;
  for (const [dx, dy] of [[-1, -2 * knightForward], [1, -2 * knightForward]]) {
    const x = tf + dx;
    const y = tr + dy;
    const key = square(x, y);
    if (inBounds(x, y) && recentEnemy.has(key)) count += weight(key) * evidenceWeight(key);
    else if (inBounds(x, y) && !own.has(key)) count += weight(key);
  }
  return count;
}

/** Shorten a rejected ray using only current own geometry and foul feedback. */
function shortRayRetries(observation, candidates, rejected, forbidden) {
  if (observation.inCheck !== false) return [];
  const kings = observation.pieces.filter((piece) => piece.role === "K");
  if (kings.length !== 1) return [];
  const king = kings[0].square;
  const forward = observation.color === "b" ? -1 : 1;
  const rejectedPaths = new Set(candidates.filter((candidate) => rejected.has(candidate.usi))
    .map((candidate) => candidate.usi.replace(/\+$/, "")));
  const adjacent = new Set();
  for (const candidate of candidates) {
    if (!rejected.has(candidate.usi) || candidate.usi[1] === "*") continue;
    const from = candidate.usi.slice(0, 2); const to = candidate.usi.slice(2, 4);
    const dx = file(to) - file(from); const dy = rank(to) - rank(from);
    const distance = Math.max(Math.abs(dx), Math.abs(dy));
    if (distance < 2 || !movement(candidate.role, forward, false).rays
      .some(([x, y]) => dx === x * distance && dy === y * distance)) continue;
    // A source on a king ray may be shielding a hidden attacker. Do not
    // prescribe another move of that piece based on a possible blocker alone.
    const kingDx = file(from) - file(king); const kingDy = rank(from) - rank(king);
    if (kingDx === 0 || kingDy === 0 || Math.abs(kingDx) === Math.abs(kingDy)) continue;
    const shorter = from + square(file(from) + Math.sign(dx), rank(from) + Math.sign(dy));
    if (!rejectedPaths.has(shorter)) adjacent.add(shorter);
  }
  return candidates.filter((candidate) => !forbidden.has(candidate.usi)
    && adjacent.has(candidate.usi.replace(/\+$/, "")));
}

function shortRayPrefixOfRejected(observation, candidates, rejected, selected) {
  if (observation.inCheck !== true || !selected || selected.usi[1] === "*") return false;
  const kings = observation.pieces.filter((piece) => piece.role === "K");
  if (kings.length !== 1) return false;
  const king = kings[0].square;
  const forward = observation.color === "b" ? -1 : 1;
  const from = selected.usi.slice(0, 2);
  const to = selected.usi.slice(2, 4);
  const stepX = file(to) - file(from);
  const stepY = rank(to) - rank(from);
  if (Math.max(Math.abs(stepX), Math.abs(stepY)) !== 1) return false;
  const kingDx = file(from) - file(king);
  const kingDy = rank(from) - rank(king);
  if (kingDx === 0 || kingDy === 0 || Math.abs(kingDx) === Math.abs(kingDy)) return false;
  for (const move of rejected) {
    if (move[1] === "*") continue;
    const rejectedCandidate = candidates.find((candidate) => candidate.usi === move);
    if (!rejectedCandidate || rejectedCandidate.usi.slice(0, 2) !== from) continue;
    const rejectedTo = rejectedCandidate.usi.slice(2, 4);
    const dx = file(rejectedTo) - file(from);
    const dy = rank(rejectedTo) - rank(from);
    const distance = Math.max(Math.abs(dx), Math.abs(dy));
    if (distance < 2 || Math.sign(dx) !== stepX || Math.sign(dy) !== stepY) continue;
    if (!movement(selected.role, forward, false).rays
      .some(([x, y]) => dx === x * distance && dy === y * distance)) continue;
    return true;
  }
  return false;
}


// Weighted single-checker hypotheses are built only from own pieces, own-view
// capture evidence and the public in-check flag. They are ordering evidence,
// never a claim that a hidden square is occupied or a move is legal. Promoted
// minor pieces are represented by their gold-like movement rather than tracked
// as separate hidden roles. The enemy king is omitted: a king can only give
// check from an adjacent square, and adjacent kings cannot occur in a legal
// position because each king attacks the other.
const HYP_ROLES = ["P", "L", "N", "S", "G", "B", "R", "+B", "+R"];
const MAX_CHECK_HYPOTHESIS_PRIORS = 128;
const hf = (s) => Number(s[0]);
const hr = (s) => s.charCodeAt(1) - 96;
const hsq = (x, y) => `${x}${String.fromCharCode(96 + y)}`;

function hypAttacks(piece, target, occupied, enemyForward) {
  const dx = hf(target) - hf(piece.square);
  const dy = hr(target) - hr(piece.square);
  const ax = Math.abs(dx); const ay = Math.abs(dy);
  const forward = dy * enemyForward;
  if (ax === 0 && ay === 0) return false;
  switch (piece.role) {
    case "P": return dx === 0 && forward === 1;
    case "N": return ax === 1 && forward === 2;
    case "S": return (forward === 1 && ax <= 1) || (forward === -1 && ax === 1);
    case "G": return (forward === 1 && ax <= 1) || (dy === 0 && ax === 1) || (dx === 0 && forward === -1);
    case "K": return Math.max(ax, ay) === 1;
    case "+B": if (ax + ay === 1) return true; break;
    case "+R": if (ax === 1 && ay === 1) return true; break;
    default: break;
  }
  const ray = piece.role === "L" ? dx === 0 && forward > 0
    : piece.role.endsWith("B") ? ax === ay
      : piece.role.endsWith("R") && (dx === 0 || dy === 0);
  if (!ray) return false;
  for (let step = 1; step < Math.max(ax, ay); step += 1) {
    if (occupied.has(hsq(hf(piece.square) + Math.sign(dx) * step,
      hr(piece.square) + Math.sign(dy) * step))) return false;
  }
  return true;
}

function hypContext(observation) {
  const kings = observation.pieces.filter((piece) => piece.role === "K");
  const own = new Set(observation.pieces.map((piece) => piece.square));
  const freshEnemies = new Set(observation.knownEnemies.filter((item) => item.age === 0)
    .map((item) => item.square));
  const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  return { king: kings.length === 1 ? kings[0].square : null, own,
    occupied: new Set([...own, ...freshEnemies]), evidenceAge,
    earlyDistant: Number.isInteger(observation.attemptBudget)
      && observation.attemptBudget >= EARLY_DISTANT_CHECK_MIN_ATTEMPT_BUDGET,
    enemyForward: observation.color === "b" ? 1 : -1 };
}

// Visible stock accounting gives a sound upper bound on hidden opponent
// material. Any surplus over our initial stock in visible own pieces plus hand
// must have come from the opponent; because losses of our own pieces only hide
// additional captures, the resulting bound is conservative. Ordering only.
const INITIAL_ROLE_STOCK = { P: 9, L: 2, N: 2, S: 2, G: 2, B: 1, R: 1, K: 1 };
function baseStockRole(role) {
  return role.startsWith("+") ? role.slice(1) : role;
}
function opponentRoleUpperBounds(observation) {
  const controlled = Object.fromEntries(Object.keys(INITIAL_ROLE_STOCK).map((role) => [role, 0]));
  for (const piece of observation.pieces) controlled[baseStockRole(piece.role)] += 1;
  for (const [role, count] of Object.entries(observation.hand)) controlled[baseStockRole(role)] += count;
  const upper = {};
  for (const [role, initial] of Object.entries(INITIAL_ROLE_STOCK)) {
    const opponentOriginControlled = Math.max(0, controlled[role] - initial);
    upper[role] = Math.max(0, initial - opponentOriginControlled);
  }
  upper.goldLike = upper.G + upper.P + upper.L + upper.N + upper.S;
  return upper;
}

function hypPieces(observation, context) {
  if (observation.inCheck !== true || !context.king) return [];
  const hypotheses = [];
  const roleUpper = opponentRoleUpperBounds(observation);
  for (let y = 1; y <= 9; y += 1) for (let x = 1; x <= 9; x += 1) {
    const origin = hsq(x, y);
    if (context.own.has(origin)) continue;
    for (const role of HYP_ROLES) {
      const stockRole = role === "G" ? "goldLike" : baseStockRole(role);
      if ((roleUpper[stockRole] ?? 0) <= 0) continue;
      const piece = { square: origin, role };
      if (hypAttacks(piece, context.king, context.occupied, context.enemyForward)) hypotheses.push(piece);
    }
  }
  return hypotheses.length > MAX_CHECK_HYPOTHESIS_PRIORS ? [] : hypotheses;
}

function hypCrosses(from, to, obstacle) {
  const dx = hf(to) - hf(from); const dy = hr(to) - hr(from);
  if (dx !== 0 && dy !== 0 && Math.abs(dx) !== Math.abs(dy)) return false;
  for (let step = 1; step < Math.max(Math.abs(dx), Math.abs(dy)); step += 1) {
    if (hsq(hf(from) + Math.sign(dx) * step, hr(from) + Math.sign(dy) * step) === obstacle) return true;
  }
  return false;
}

function hypWeight(piece, king, context, useDistantAge2Evidence = false) {
  const evidenceAge = context?.evidenceAge?.get(piece.square);
  const evidenceWeight = evidenceAge === 0
    ? FRESH_EVIDENCE_HYPOTHESIS_WEIGHT : evidenceAge === 2 ? CHECK_AGE2_EVIDENCE_HYPOTHESIS_WEIGHT : 1;
  const distance = Math.max(Math.abs(hf(piece.square) - hf(king)), Math.abs(hr(piece.square) - hr(king)));
  const feedbackWeight = context?.hypothesisFeedback?.get(piece) ?? 1;
  const freshEvidence = evidenceAge === 0;
  const distantEvidenceWeight = useDistantAge2Evidence && evidenceAge === 2
    ? DISTANT_AGE2_EVIDENCE_HYPOTHESIS_WEIGHT
    : (context?.earlyDistant ? EARLY_DISTANT_CHECK_HYPOTHESIS_WEIGHT : DISTANT_CHECK_HYPOTHESIS_WEIGHT);
  return evidenceWeight * (distance === 1 ? 1 : freshEvidence ? FRESH_EVIDENCE_DISTANT_HYPOTHESIS_WEIGHT : distantEvidenceWeight)
    * feedbackWeight;
}

function hypCoverage(candidate, context, hypotheses, useDistantAge2Evidence = false) {
  if (!context.king || !hypotheses.length) return { covered: 0, total: 0, fraction: null, uncovered: null };
  const drop = candidate.usi[1] === "*";
  const from = candidate.usi.slice(0, 2); const to = candidate.usi.slice(2, 4);
  const king = candidate.role === "K" ? to : context.king;
  const after = new Set(context.occupied);
  if (!drop) after.delete(from);
  after.add(to);
  let covered = 0;
  let total = 0;
  for (const checker of hypotheses) {
    const weight = hypWeight(checker, context.king, context, useDistantAge2Evidence);
    total += weight;
    if (drop && checker.square === to) continue;
    if (!drop && hypCrosses(from, to, checker.square)) continue;
    if (!drop && checker.square === to) { covered += weight; continue; }
    if (!hypAttacks(checker, king, after, context.enemyForward)) covered += weight;
  }
  const fraction = total ? covered / total : null;
  return { covered, total, fraction, uncovered: fraction === null ? null : 1 - fraction };
}

function hypMoveCovers(candidate, context, checker) {
  const drop = candidate.usi[1] === "*";
  const from = candidate.usi.slice(0, 2);
  const to = candidate.usi.slice(2, 4);
  const king = candidate.role === "K" ? to : context.king;
  const after = new Set(context.occupied);
  if (!drop) after.delete(from);
  after.add(to);
  if (drop && checker.square === to) return false;
  if (!drop && hypCrosses(from, to, checker.square)) return false;
  if (!drop && checker.square === to) return true;
  return !hypAttacks(checker, king, after, context.enemyForward);
}

/**
 * Count the still-hidden tail behind a piece that is leaving a ray through the
 * own king. This is only geometric ordering evidence: it never infers that a
 * hidden attacker is actually present.
 */
function vacatedKingRayExposure(observation, from, to) {
  const kingPiece = observation.pieces.find((piece) => piece.role === "K");
  if (!kingPiece) return 0;
  const dx = file(from) - file(kingPiece.square);
  const dy = rank(from) - rank(kingPiece.square);
  if (!(dx === 0 || dy === 0 || Math.abs(dx) === Math.abs(dy))) return 0;
  const distance = Math.max(Math.abs(dx), Math.abs(dy));
  if (distance === 0) return 0;
  const sx = Math.sign(dx);
  const sy = Math.sign(dy);
  const tdx = file(to) - file(kingPiece.square);
  const tdy = rank(to) - rank(kingPiece.square);
  const sameRay = (sx === 0 ? tdx === 0 : tdx !== 0 && Math.sign(tdx) === sx)
    && (sy === 0 ? tdy === 0 : tdy !== 0 && Math.sign(tdy) === sy)
    && (sx === 0 || sy === 0 || Math.abs(tdx) === Math.abs(tdy));
  if (sameRay) return 0;
  const own = new Set(observation.pieces.map((piece) => piece.square));
  const evidence = new Set(observation.knownEnemies.map((item) => item.square));
  let hiddenTail = 0;
  for (let step = distance + 1; step <= 9; step += 1) {
    const x = file(kingPiece.square) + sx * step;
    const y = rank(kingPiece.square) + sy * step;
    if (!inBounds(x, y)) break;
    const key = square(x, y);
    if (own.has(key) || evidence.has(key)) break;
    hiddenTail += 1;
  }
  return hiddenTail;
}

/**
 * Age-weighted evidence endpoint that a non-king move may expose on a king
 * ray. The evidence square is known to hold (or recently have held) an enemy,
 * but not its role. Stock upper bounds therefore only decide whether any ray
 * piece with the required line can still exist; they never claim that the
 * endpoint attacks the king. A nearer own or evidence square already closes
 * the line, and a destination staying on the same ray does not expose it.
 */
function vacatedKingRayEvidenceRisk(observation, from, to) {
  const kingPiece = observation.pieces.find((piece) => piece.role === "K");
  if (!kingPiece) return 0;
  const dx = file(from) - file(kingPiece.square);
  const dy = rank(from) - rank(kingPiece.square);
  if (!(dx === 0 || dy === 0 || Math.abs(dx) === Math.abs(dy))) return 0;
  const distance = Math.max(Math.abs(dx), Math.abs(dy));
  if (distance === 0) return 0;
  const sx = Math.sign(dx);
  const sy = Math.sign(dy);
  const tdx = file(to) - file(kingPiece.square);
  const tdy = rank(to) - rank(kingPiece.square);
  const sameRay = (sx === 0 ? tdx === 0 : tdx !== 0 && Math.sign(tdx) === sx)
    && (sy === 0 ? tdy === 0 : tdy !== 0 && Math.sign(tdy) === sy)
    && (sx === 0 || sy === 0 || Math.abs(tdx) === Math.abs(tdy));
  if (sameRay) return 0;
  const own = new Set(observation.pieces.map((piece) => piece.square));
  const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  for (let step = 1; step < distance; step += 1) {
    const x = file(kingPiece.square) + sx * step;
    const y = rank(kingPiece.square) + sy * step;
    const key = square(x, y);
    if (own.has(key) || evidenceAge.has(key)) return 0;
  }
  for (let step = distance + 1; step <= 9; step += 1) {
    const x = file(kingPiece.square) + sx * step;
    const y = rank(kingPiece.square) + sy * step;
    if (!inBounds(x, y)) break;
    const key = square(x, y);
    if (own.has(key)) break;
    const age = evidenceAge.get(key);
    if (age === undefined) continue;
    const bounds = opponentRoleUpperBounds(observation);
    const orthogonal = sx === 0 || sy === 0;
    const enemyForward = observation.color === "b" ? 1 : -1;
    const forwardToKing = (rank(kingPiece.square) - rank(key)) * enemyForward > 0;
    const stockPossible = orthogonal
      ? bounds.R > 0 || (bounds.L > 0 && forwardToKing)
      : bounds.B > 0;
    if (!stockPossible) return 0;
    return age === 0 ? 4 : age === 1 ? 3 : age <= 4 ? 2 : 1;
  }
  return 0;
}

function validRecentMoves(raw) {
  return Array.isArray(raw) ? raw.slice(-64).filter((move) => typeof move === "string" && USI_MOVE.test(move)) : [];
}

/**
 * How many squares we cannot account for lie strictly between source and
 * destination. Own pieces and capture evidence are known; every other square on
 * the ray may hide an opponent piece, which would make the move a blocked foul.
 * This is a score penalty for ordering only, not a legality decision: the trial
 * still goes to the server, which owns the board.
 */
function pathRisk(observation, candidate) {
  if (candidate.usi[1] === "*") return 0;
  const from = candidate.usi.slice(0, 2);
  const to = candidate.usi.slice(2, 4);
  const dx = file(to) - file(from);
  const dy = rank(to) - rank(from);
  if ((dx === 0 && dy === 0) || (dx !== 0 && dy !== 0 && Math.abs(dx) !== Math.abs(dy))) return 0;
  const distance = Math.max(Math.abs(dx), Math.abs(dy));
  if (distance < 2) return 0;
  const occupied = new Set(observation.pieces.map((piece) => piece.square));
  let unknown = 0;
  for (let step = 1; step < distance; step += 1) {
    const crossing = square(file(from) + Math.sign(dx) * step, rank(from) + Math.sign(dy) * step);
    if (!occupied.has(crossing)) unknown += 1;
  }
  return unknown * PATH_RISK_WEIGHT;
}

function features(observation, candidate, recentMoves) {
  const drop = candidate.usi[1] === "*";
  const from = candidate.usi.slice(0, 2); const to = candidate.usi.slice(2, 4);
  return {
    advance: drop ? 0 : (rank(to) - rank(from)) * (observation.color === "b" ? -1 : 1) / 8,
    centrality: (4 - Math.abs(file(to) - 5)) / 4,
    promotion: candidate.usi.endsWith("+") ? 1 : 0,
    drop: drop ? 1 : 0,
    kingMove: candidate.role === "K" ? 1 : 0,
    distance: drop ? 0 : Math.max(Math.abs(file(to) - file(from)), Math.abs(rank(to) - rank(from))) / 8,
    repeat: recentMoves.includes(candidate.usi) ? 1 : 0,
  };
}

/** Recompute features from observation, never from untrusted game-log scores. */
export function featuresForMove(rawObservation, usi, recentMoves = []) {
  const observation = normalizeObservation(rawObservation);
  if (!observation || observation.turn !== observation.color || typeof usi !== "string") return null;
  const candidate = candidatesFor(observation, false).find((item) => item.usi === usi);
  return candidate ? features(observation, candidate, validRecentMoves(recentMoves)) : null;
}

/**
 * Private/offline inspection boundary for experimental policies. This does not
 * change chooseMove or publish anything to Worker status/broadcast. Candidates
 * satisfy own-view constraints, not hidden-board legality. Score is the same
 * linear feature score (including path penalty) used by the v11 baseline.
 */
export function inspectMoveCandidates(rawObservation, options = {}) {
  if (!record(options)) return null;
  const { profile = LINEAR_PROFILE, seed = "", recentMoves = [],
    forbiddenMoves = [], foulMoves = [] } = options;
  const observation = normalizeObservation(rawObservation);
  const selectedProfile = validateProfile(profile);
  if (!observation || observation.turn !== observation.color || observation.attemptBudget === 0
      || selectedProfile?.policy !== "linear-v1" || typeof seed !== "string" || seed.length > 512
      || !Array.isArray(forbiddenMoves) || forbiddenMoves.length > 4096
      || !Array.isArray(foulMoves) || foulMoves.length > 4096) return null;
  const recent = validRecentMoves(recentMoves);
  const generated = candidatesFor(observation, false);
  if (generated.length > 4096) return null;
  const rejected = new Set(foulMoves.filter((move) => typeof move === "string" && USI_MOVE.test(move)));
  const forbidden = new Set([...rejected,
    ...forbiddenMoves.filter((move) => typeof move === "string" && USI_MOVE.test(move))]);
  // Unknown acknowledgements exclude only their exact attempt. Only confirmed,
  // visibly valid fouls exclude the corresponding promotion sibling as in v11.
  const rejectedPaths = new Set(generated.filter((candidate) => rejected.has(candidate.usi))
    .map((candidate) => candidate.usi.replace(/\+$/, "")));
  const available = generated.filter((candidate) => !forbidden.has(candidate.usi)
    && !rejectedPaths.has(candidate.usi.replace(/\+$/, "")));
  const responses = observation.inCheck === true ? checkResponses(observation, available) : available;
  const eligible = responses.length ? responses : available;
  const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  const candidates = eligible.map((candidate) => {
    const values = features(observation, candidate, recent);
    const pathPenalty = pathRisk(observation, candidate);
    const age = evidenceAge.get(candidate.usi.slice(2, 4));
    return {
      usi: candidate.usi, role: candidate.role, features: values,
      score: FEATURE_NAMES.reduce((sum, name) => sum + values[name] * selectedProfile.weights[name], 0)
        - pathPenalty - DEEP_PATH_PENALTY * Math.max(0, pathPenalty / PATH_RISK_WEIGHT - 1),
      unknownPathSquares: pathPenalty / PATH_RISK_WEIGHT,
      // Only geometry-compatible, non-king moves get the v11 check evidence tier.
      evidenceCapture: candidate.usi[1] !== "*" && age !== undefined && age <= RECAPTURE_AGE_LIMIT
        && (observation.inCheck !== true || (responses.length > 0 && candidate.role !== "K")),
    };
  });
  return { observation, profile: selectedProfile, seed, candidates };
}

function hash(text) {
  return [...text].reduce((value, char) => (value * 33 + char.charCodeAt(0)) >>> 0, 5381);
}

/**
 * These candidates satisfy visible own-piece constraints only. Hidden blockers,
 * enemy attacks and pawn-drop mate remain the site's legality responsibility.
 */
export function chooseMove(rawObservation, { profile = LINEAR_PROFILE, seed = "", recentMoves = [], forbiddenMoves = [], foulMoves = [], pastFoulMoves = [] } = {}) {
  const observation = normalizeObservation(rawObservation);
  const selectedProfile = validateProfile(profile);
  if (!observation || observation.turn !== observation.color || observation.attemptBudget === 0 || !selectedProfile
      || typeof seed !== "string" || seed.length > 512 || !Array.isArray(forbiddenMoves)
      || forbiddenMoves.length > 4096 || !Array.isArray(foulMoves) || foulMoves.length > 4096
      || !Array.isArray(pastFoulMoves) || pastFoulMoves.length > 4096) return null;
  const recent = validRecentMoves(recentMoves);
  // Attempts with an unknown/error ACK stay excluded without supplying legality
  // evidence. Only confirmed fouls can rule out sibling moves or shorten rays.
  const rejected = new Set(foulMoves.filter((move) => typeof move === "string" && USI_MOVE.test(move)));
  const pastFoulCounts = new Map();
  for (const move of pastFoulMoves.filter((item) => typeof item === "string" && USI_MOVE.test(item))) {
    const path = move.replace(/\+$/, "");
    pastFoulCounts.set(path, (pastFoulCounts.get(path) ?? 0) + 1);
  }
  const forbidden = new Set([...rejected,
    ...forbiddenMoves.filter((move) => typeof move === "string" && USI_MOVE.test(move))]);
  const legacy = selectedProfile.policy === "legacy-v1";
  if (legacy && recent.length) forbidden.add(recent.at(-1));
  const generated = candidatesFor(observation, legacy && observation.inCheck !== true);
  // Both visibly valid promotion variants have the same path, destination
  // occupancy and own-king safety. A foul on either rules out that path here.
  // Invalid variants (outside-zone or missing mandatory promotion) establish
  // nothing about the valid move and must not exclude it.
  const rejectedPaths = new Set(generated.filter((candidate) => rejected.has(candidate.usi))
    .map((candidate) => candidate.usi.replace(/\+$/, "")));
  const available = generated.filter((candidate) => !forbidden.has(candidate.usi)
    && !rejectedPaths.has(candidate.usi.replace(/\+$/, "")));
  // Probe escapes only while another attempt can follow a foul, and only while
  // some way out still looks sheltered. Otherwise rank possible blocks and
  // captures first, not unrelated attacking advances.
  const canProbeEscapes = observation.inCheck === true
    && (observation.attemptBudget === null || observation.attemptBudget > 1);
  const escapeCandidates = canProbeEscapes ? available.filter((candidate) => candidate.role === "K") : [];
  const checkedKing = canProbeEscapes ? observation.pieces.find((piece) => piece.role === "K") : null;
  const escapeMinExposure = (escapeCandidates.length && checkedKing)
    ? Math.min(...escapeCandidates.map((candidate) =>
      escapeExposure(observation, checkedKing.square, candidate.usi.slice(2, 4))))
    : Infinity;
  const prioritizeEscapes = canProbeEscapes && escapeMinExposure < ESCAPE_EXPOSURE_LIMIT;
  const escapes = prioritizeEscapes ? escapeCandidates : [];
  const responses = observation.inCheck === true ? checkResponses(observation, available) : available;
  const retries = shortRayRetries(observation, generated, rejected, forbidden);
  const checkContext = observation.inCheck === true ? hypContext(observation) : null;
  const checkHypotheses = checkContext ? hypPieces(observation, checkContext) : [];
  if (checkContext && checkHypotheses.length) {
    const feedback = new Map();
    for (const move of foulMoves) {
      const candidate = generated.find((item) => item.usi === move);
      if (!candidate || candidate.role !== "K" || candidate.usi[1] === "*") continue;
      const destination = candidate.usi.slice(2, 4);
      const after = new Set(checkContext.occupied);
      after.delete(candidate.usi.slice(0, 2));
      after.add(destination);
      for (const checker of checkHypotheses) {
        const consistent = hypAttacks(checker, destination, after, checkContext.enemyForward);
        feedback.set(checker, (feedback.get(checker) ?? 1)
          * (consistent ? KING_FOUL_HYPOTHESIS_SUPPORT : KING_FOUL_HYPOTHESIS_OPPOSE));
      }
    }
    if (feedback.size) checkContext.hypothesisFeedback = feedback;
  }
  const failedHypotheses = new Set();
  if (checkContext && checkHypotheses.length) {
    for (const move of foulMoves) {
      const candidate = generated.find((item) => item.usi === move);
      if (!candidate || candidate.usi[1] === "*" || candidate.role === "K"
          || pathRisk(observation, candidate) !== 0) continue;
      for (const checker of checkHypotheses) {
        if (hypMoveCovers(candidate, checkContext, checker)) failedHypotheses.add(checker);
      }
    }
  }
  const activeCheckHypotheses = checkHypotheses.filter((checker) => !failedHypotheses.has(checker));
  // Capture evidence outranks the ray-shortening heuristic: an own piece that
  // vanished without our move proves an opponent piece on that square, so a
  // move there recaptures it (or reaches an empty square without a foul) while
  // a drop there would foul. Never act on it during check: a recapture that
  // fails to resolve the check is a certain foul, and the king escape is not.
  const recaptureAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
  const recaptures = observation.inCheck === true ? [] : available.filter((candidate) => {
    if (candidate.usi[1] === "*") return false;
    const age = recaptureAge.get(candidate.usi.slice(2, 4));
    if (age === undefined || age > RECAPTURE_AGE_LIMIT) return false;
    if (candidate.role !== "K") return true;
    const kingPiece = observation.pieces.find((piece) => piece.role === "K");
    return kingPiece && escapeExposure(observation, kingPiece.square, candidate.usi.slice(2, 4)) < KING_RECAPTURE_EXPOSURE_LIMIT;
  });
  // While checked, fresh capture evidence on a response line is a plausible
  // checker: a move there can capture it, while a drop can only block. These
  // moves are ordered ahead of the escapes; the evidence never claims legality.
  const evidenceResponses = observation.inCheck === true ? responses.filter((candidate) => {
    if (candidate.role === "K" || candidate.usi[1] === "*") return false;
    const age = recaptureAge.get(candidate.usi.slice(2, 4));
    return age !== undefined && age <= RECAPTURE_AGE_LIMIT;
  }) : [];

  // Only a known sufficient budget may spend an early attempt on a speculative
  // capture/block instead of a visible escape. With two attempts that probe is
  // further limited to positions where even the best visible king escape is
  // risky. Once the response pool is already in use, hypothesis coverage still
  // orders it; an unknown budget stays on the conservative escape-first ordering.
  const minimumKingRisk = observation.inCheck === true && prioritizeEscapes && checkedKing
    ? Math.min(...escapes.map((candidate) => escapeExposure(observation, checkedKing.square, candidate.usi.slice(2, 4))
      + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * (hypCoverage(candidate, checkContext, activeCheckHypotheses, pathRisk(observation, candidate) === 0).uncovered ?? 1)))
    : Infinity;
  const hypothesisProbe = observation.inCheck === true && prioritizeEscapes && checkContext
    && Number.isInteger(observation.attemptBudget)
    && (observation.attemptBudget >= 3
      || (observation.attemptBudget >= CHECK_HYPOTHESIS_MIN_ATTEMPT_BUDGET
        && minimumKingRisk >= LOW_RISK_KING_PROBE_LIMIT));
  const strongResponses = hypothesisProbe
    ? responses.filter((candidate) => {
      if (candidate.role === "K" || candidate.usi[1] === "*") return false;
      const coverage = hypCoverage(candidate, checkContext, activeCheckHypotheses, pathRisk(observation, candidate) === 0);
      const kingPiece = observation.pieces.find((piece) => piece.role === "K");
      const destination = candidate.usi.slice(2, 4);
      const close = kingPiece && Math.max(Math.abs(file(destination) - file(kingPiece.square)),
        Math.abs(rank(destination) - rank(kingPiece.square))) <= CLOSE_RESPONSE_DISTANCE;
      return close && coverage.fraction !== null && coverage.fraction >= CHECK_HYPOTHESIS_RESPONSE_THRESHOLD;
    }) : [];
  // Preserve the existing fallback for incomplete own-king observations or
  // exhausted response candidates; geometry cannot prove mate or legality.
  const candidates = recaptures.length ? recaptures
    : escapes.length ? [...evidenceResponses, ...strongResponses, ...escapes]
      : retries.length ? retries : responses.length ? responses : available;
  if (!candidates.length) return null;
  const scored = candidates.map((candidate) => {
    const values = features(observation, candidate, recent);
    const pathPenalty = pathRisk(observation, candidate);
    const unknownPath = pathPenalty / PATH_RISK_WEIGHT;
    const vacated = candidate.role !== "K" && candidate.usi[1] !== "*"
      ? vacatedKingRayExposure(observation, candidate.usi.slice(0, 2), candidate.usi.slice(2, 4)) : 0;
    const lateVacatedRay = Number.isInteger(observation.attemptBudget)
      && observation.attemptBudget <= VACATED_KING_RAY_LATE_ATTEMPT_BUDGET;
    const vacatedEvidenceRisk = !legacy && observation.inCheck === true
      && candidate.role !== "K" && candidate.usi[1] !== "*"
      ? vacatedKingRayEvidenceRisk(observation, candidate.usi.slice(0, 2), candidate.usi.slice(2, 4)) : 0;
    const vacatedPenalty = !legacy && observation.inCheck !== true
      && vacated >= VACATED_KING_RAY_HIDDEN_TAIL_LIMIT
      ? vacated * (lateVacatedRay ? 1 : VACATED_KING_RAY_SCORE_WEIGHT) : 0;
    const score = legacy ? 0
      : FEATURE_NAMES.reduce((sum, name) => sum + values[name] * selectedProfile.weights[name], 0)
        - pathPenalty - DEEP_PATH_PENALTY * Math.max(0, unknownPath - 1)
        - PAST_RAY_FOUL_SCORE_PENALTY * ((observation.inCheck !== true
          && candidate.role !== "K" && candidate.usi[1] !== "*"
          && (pastFoulCounts.get(candidate.usi.replace(/\+$/, "")) ?? 0) >= 1) ? 1 : 0)
        - PAST_DROP_FOUL_SCORE_PENALTY * ((candidate.usi[1] === "*"
          && (pastFoulCounts.get(candidate.usi) ?? 0) >= 1) ? 1 : 0)
        - vacatedPenalty
        - VACATED_KING_RAY_EVIDENCE_SCORE_WEIGHT * vacatedEvidenceRisk;
    const coverage = checkContext ? hypCoverage(candidate, checkContext, activeCheckHypotheses, pathRisk(observation, candidate) === 0) : { fraction: null, uncovered: null };
    const adjustedScore = observation.inCheck === true && coverage.uncovered !== null
      ? score - CHECK_HYPOTHESIS_RESPONSE_WEIGHT * coverage.uncovered : score;
    return { usi: candidate.usi, role: candidate.role, features: values, score: adjustedScore, priority: 0, coverage, vacatedEvidenceRisk };
  });
  // A drop needs its destination to be empty, while a path-safe non-king move
  // to the same unknown square can capture a hidden occupant. Defer only that
  // fragile drop for one trial; if the move itself fouls, it is excluded on the
  // retry and the drop returns to the normal pool. This is ordering only and
  // never treats the hidden square as occupied or the move as legal.
  const pathSafeMoveDestinations = new Set(scored.filter((candidate) => candidate.usi[1] !== "*"
    && candidate.role !== "K" && pathRisk(observation, candidate) === 0)
    .map((candidate) => candidate.usi.slice(2, 4)));
  for (const candidate of scored) {
    if (candidate.usi[1] === "*" && pathSafeMoveDestinations.has(candidate.usi.slice(2, 4))) {
      candidate.priority = -1;
    }
  }
  // 王手時は、新鮮な証拠（自分の駒が消えたマス）への幾何応手を先頭にする。
  // そこが実際の王手駒なら捕獲で王手が解ける。打駒は捕獲できないので含めない。
  if (observation.inCheck === true && evidenceResponses.length) {
    const evidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
    const evidenceSet = new Set(evidenceResponses.map((candidate) => candidate.usi));
    scored.filter((candidate) => evidenceSet.has(candidate.usi))
      .sort((a, b) => (evidenceAge.get(a.usi.slice(2, 4)) - evidenceAge.get(b.usi.slice(2, 4)))
        || b.score - a.score)
      .forEach((candidate, index) => {
        if (candidate.coverage.fraction !== null
            && candidate.coverage.fraction >= CHECK_EVIDENCE_RESPONSE_COVERAGE_THRESHOLD) {
          candidate.priority = 100 - index;
        }
      });
  }
  // 脱出候補がどれも露出過多（閾値以上）のときは、ブロック・捕獲になり得る
  // 移動を先に試し、玉の移動は後ろに回す。残り予算が少ないときは後回しに
  // しない（合法な玉脱出が応手の後ろに隠れたまま試行を使い切るのを避ける）。
  if (observation.inCheck === true && !prioritizeEscapes
      && (observation.attemptBudget === null || observation.attemptBudget >= 3)
      && scored.some((candidate) => candidate.role !== "K")) {
    for (const candidate of scored) if (candidate.role === "K") candidate.priority = -1;
  }
  // 王手中は玉の脱出候補を露出度の低い順に試す。特徴量スコアは前進を
  // 好むため、そのままでは隠れた駒の多い方向へ玉を運び反則になる。
  if (prioritizeEscapes && checkedKing) {
    const kingEvidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
    scored.filter((candidate) => candidate.role === "K")
      .map((candidate) => ({ candidate, exposure: escapeExposure(observation, checkedKing.square, candidate.usi.slice(2, 4)),
        hypothesisRisk: hypCoverage(candidate, checkContext, activeCheckHypotheses, pathRisk(observation, candidate) === 0).uncovered ?? 1,
        evidenceCapture: (kingEvidenceAge.get(candidate.usi.slice(2, 4)) ?? Infinity) <= KING_EVIDENCE_AGE_LIMIT ? 1 : 0 }))
      .sort((a, b) => b.evidenceCapture - a.evidenceCapture
        || ((a.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * a.hypothesisRisk)
          - (b.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * b.hypothesisRisk))
        || b.candidate.score - a.candidate.score)
      .forEach((entry, index) => { entry.candidate.priority = -index; });
  }
  // When the visible escapes are exhausted we are guessing at the hidden
  // checker. A non-king move can capture it or block the line; a drop can only
  // block. The 51-game replay A/B preferred those moves over drops in the
  // response pool: fouls 298→284, captured value 1273→1311, foul-limit ends
  // 20→14 versus v14. King moves keep their existing order (the final attempt
  // must not spend itself on a king probe). Ordering only: no legality claim.
  if (observation.inCheck === true && !prioritizeEscapes) {
    for (const candidate of scored) {
      if (candidate.priority === 0 && candidate.role !== "K" && candidate.usi[1] !== "*") {
        candidate.priority = 1;
      }
    }
  }
  if (!legacy && observation.inCheck === true) {
    const kingPiece = observation.pieces.find((piece) => piece.role === "K");
    if (kingPiece) for (const candidate of scored) {
      if (candidate.role === "K" || candidate.usi[1] === "*") continue;
      const destination = candidate.usi.slice(2, 4);
      const distance = Math.max(Math.abs(file(destination) - file(kingPiece.square)),
        Math.abs(rank(destination) - rank(kingPiece.square)));
      if (distance <= CLOSE_RESPONSE_DISTANCE) {
        candidate.priority = Math.max(candidate.priority, CLOSE_RESPONSE_PRIORITY);
      }
    }
  }
  const selectFrom = (pool) => {
    if (legacy || hash(`${seed}:explore`) / 2 ** 32 < selectedProfile.exploration) {
      return pool[hash(seed) % pool.length];
    }
    const maximum = Math.max(...pool.map((candidate) => candidate.score));
    const best = pool.filter((candidate) => candidate.score === maximum);
    const tiedDrops = best.filter((candidate) => candidate.usi[1] === "*");
    const forwardRank = (candidate) => {
      const destination = candidate.usi.slice(2, 4);
      return observation.color === "b" ? 10 - rank(destination) : rank(destination);
    };
    const minimumForwardRank = tiedDrops.length > 1 && tiedDrops.length === best.length
      ? Math.min(...tiedDrops.map(forwardRank)) : null;
    const selectable = minimumForwardRank === null ? best
      : tiedDrops.filter((candidate) => forwardRank(candidate) === minimumForwardRank);
    return selectable[hash(seed) % selectable.length];
  };
  // A checking knight cannot be blocked. When exactly one active knight
  // origin remains, a non-king move to that square is the only response class
  // that can capture that checker. This is ordering only; the hidden square
  // may be empty or hold a different piece, and the server remains the oracle.
  const activeKnightCheckers = activeCheckHypotheses.filter((piece) => piece.role === "N");
  if (!legacy && observation.inCheck === true && observation.attemptBudget === 1
      && !scored.some((candidate) => candidate.role === "K")
      && activeKnightCheckers.length === 1) {
    const knightOrigin = activeKnightCheckers[0].square;
    for (const candidate of scored) {
      if (candidate.role !== "K" && candidate.usi[1] !== "*" && candidate.usi.slice(2, 4) === knightOrigin) {
        candidate.priority = Math.max(candidate.priority, FINAL_LONE_KNIGHT_CAPTURE_RESPONSE_PRIORITY);
      }
    }
  }
  // With no king candidate on the final check response, a drop may be the only
  // remaining interposition. Keep fresh-evidence captures ahead, but order
  // otherwise eligible drops before speculative move probes. Ordering only:
  // this never claims that the drop square is empty or that the move is legal.
  if (!legacy && observation.inCheck === true && observation.attemptBudget === 1
      && !scored.some((candidate) => candidate.role === "K")) {
    for (const candidate of scored) {
      if (candidate.usi[1] === "*" && candidate.priority >= 0 && candidate.priority < 100) {
        candidate.priority = FINAL_NO_KING_DROP_RESPONSE_PRIORITY;
      }
    }
  }
  const topPriority = Math.max(...scored.map((candidate) => candidate.priority));
  const pool = scored.filter((candidate) => candidate.priority === topPriority);
  let selected = selectFrom(pool);
  if (observation.inCheck !== true && selected.usi[1] === "*") {
    const forwardRank = (candidate) => {
      const destination = candidate.usi.slice(2, 4);
      return observation.color === "b" ? 10 - rank(destination) : rank(destination);
    };
    const dropPool = pool.filter((candidate) => candidate.usi[1] === "*");
    if (dropPool.length) {
      const evidenceNeighborCount = (candidate) => {
        const destination = candidate.usi.slice(2, 4);
        return observation.knownEnemies.filter((item) => item.age <= DROP_EVIDENCE_NEIGHBOR_AGE_LIMIT
          && Math.max(Math.abs(file(item.square) - file(destination)),
            Math.abs(rank(item.square) - rank(destination))) === 1).length;
      };
      const dropScore = (candidate) => candidate.score - DROP_HOME_RANK_WEIGHT * forwardRank(candidate)
        - DROP_EVIDENCE_NEIGHBOR_WEIGHT * evidenceNeighborCount(candidate);
      dropPool.sort((a, b) => dropScore(b) - dropScore(a) || b.score - a.score
        || forwardRank(a) - forwardRank(b)
        || hash(`${seed}:${a.usi}`) - hash(`${seed}:${b.usi}`)
        || (a.usi < b.usi ? -1 : a.usi > b.usi ? 1 : 0));
      selected = dropPool[0];
    }
  }
  if (observation.inCheck !== true && selected.role !== "K" && selected.usi[1] !== "*") {
    const olderRecaptures = pool.filter((candidate) => candidate.role !== "K" && candidate.usi[1] !== "*"
      && (recaptureAge.get(candidate.usi.slice(2, 4)) ?? Infinity) > RECAPTURE_AGE_LIMIT
      && (recaptureAge.get(candidate.usi.slice(2, 4)) ?? Infinity) <= RECAPTURE_MOVE_ORDER_AGE_LIMIT
      && (pastFoulCounts.get(candidate.usi.replace(/\+$/, "")) ?? 0) < 1
      && vacatedKingRayExposure(observation, candidate.usi.slice(0, 2), candidate.usi.slice(2, 4)) < VACATED_KING_RAY_HIDDEN_TAIL_LIMIT
      && candidate.score + RECAPTURE_MOVE_ORDER_MARGIN >= selected.score);
    if (olderRecaptures.length) selected = selectFrom(olderRecaptures);
  }
  if (observation.inCheck === true && observation.attemptBudget === 1
      && selected.role !== "K" && selected.usi[1] !== "*" && selected.priority > 0 && selected.priority < 100
      && selected.coverage.fraction !== null
      && selected.coverage.fraction < (selected.vacatedEvidenceRisk > 0
        ? FINAL_VACATED_EVIDENCE_COVERAGE_THRESHOLD : FINAL_LOW_COVERAGE_RESPONSE_THRESHOLD)) {
    const fallbackPool = scored.filter((candidate) => candidate.priority >= 0 && candidate.priority < 100
      && candidate.role === "K");
    if (fallbackPool.length) {
      const kingPiece = observation.pieces.find((piece) => piece.role === "K");
      const kingEvidenceAge = new Map(observation.knownEnemies.map((item) => [item.square, item.age]));
      const fallbackRisk = fallbackPool.map((candidate) => ({
        candidate,
        exposure: kingPiece ? escapeExposure(observation, kingPiece.square, candidate.usi.slice(2, 4)) : 0,
        hypothesisRisk: candidate.coverage.uncovered ?? 1,
        evidenceCapture: ((kingEvidenceAge.get(candidate.usi.slice(2, 4)) ?? Infinity) <= KING_EVIDENCE_AGE_LIMIT
        || (observation.attemptBudget === 1 && (kingEvidenceAge.get(candidate.usi.slice(2, 4)) ?? -1) >= 5)) ? 1 : 0,
      }));
      const minimumCombinedRisk = Math.min(...fallbackRisk.map((entry) =>
        entry.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * entry.hypothesisRisk));
      const fullyCoveredFallback = fallbackRisk.some((entry) => entry.hypothesisRisk === 0
        && entry.exposure < ESCAPE_EXPOSURE_LIMIT);
      const selectedShortRayRetry = shortRayPrefixOfRejected(observation, generated, rejected, selected);
      const keepOriginalResponse = selectedShortRayRetry
        || (selected.coverage.fraction >= FINAL_LOW_COVERAGE_BASE_THRESHOLD
          && minimumCombinedRisk >= FINAL_LOW_RISK_FALLBACK_LIMIT && !fullyCoveredFallback);
      if (!keepOriginalResponse && Math.min(...fallbackRisk.map((entry) => entry.exposure)) < ESCAPE_EXPOSURE_LIMIT) {
        const rankedFallback = fallbackRisk.sort((a, b) => b.evidenceCapture - a.evidenceCapture
          || ((a.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * a.hypothesisRisk)
            - (b.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * b.hypothesisRisk))
          || b.candidate.score - a.candidate.score);
        const firstFallback = rankedFallback[0];
        // Once even the exposure-first escape is already exposed, a much better
        // single-checker coverage fit is stronger ordering evidence than a small
        // exposure difference. Do not sacrifice a genuinely sheltered escape to
        // that model: multiple hidden attackers can make coverage overconfident.
        const coverageRescue = fallbackRisk.filter((entry) => entry !== firstFallback
          && !entry.evidenceCapture
          && entry.hypothesisRisk + FINAL_FALLBACK_COVERAGE_RESCUE_MARGIN <= firstFallback.hypothesisRisk
          && entry.exposure <= firstFallback.exposure + FINAL_FALLBACK_COVERAGE_RESCUE_EXPOSURE_SLACK
          && firstFallback.exposure >= FINAL_FALLBACK_COVERAGE_RESCUE_MIN_EXPOSURE)
          .sort((a, b) => (a.hypothesisRisk - b.hypothesisRisk)
            || ((a.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * a.hypothesisRisk)
              - (b.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * b.hypothesisRisk))
            || b.candidate.score - a.candidate.score)[0];
        if (coverageRescue) {
          selected = coverageRescue.candidate;
        } else if (firstFallback.evidenceCapture && firstFallback.exposure >= ESCAPE_EXPOSURE_LIMIT) {
          const shelteredFallback = fallbackRisk.filter((entry) => !entry.evidenceCapture
            && entry.hypothesisRisk <= firstFallback.hypothesisRisk
            && entry.exposure < firstFallback.exposure);
          if (shelteredFallback.length) {
            selected = shelteredFallback.sort((a, b) =>
              ((a.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * a.hypothesisRisk)
                - (b.exposure + KING_ESCAPE_HYPOTHESIS_RISK_WEIGHT * b.hypothesisRisk))
              || b.candidate.score - a.candidate.score)[0].candidate;
          } else {
            selected = firstFallback.candidate;
          }
        } else {
          selected = firstFallback.candidate;
        }
      } else if (!keepOriginalResponse) {
        selected = selectFrom(fallbackPool);
      }
    }
  }
  if (!legacy && observation.inCheck === true && observation.attemptBudget === 1
      && selected.role !== "K" && selected.usi[1] !== "*" && checkContext) {
    const destination = selected.usi.slice(2, 4);
    const evidenceAge = recaptureAge.get(destination);
    const vacatedEvidence = vacatedKingRayEvidenceRisk(observation, selected.usi.slice(0, 2), destination);
    if (evidenceAge !== undefined && evidenceAge <= RECAPTURE_AGE_LIMIT && vacatedEvidence > 0) {
      const kingAlternative = scored.find((candidate) => candidate.role === "K"
        && candidate.usi.slice(2, 4) === destination);
      if (kingAlternative) selected = kingAlternative;
    }
  }
  if (!legacy && observation.inCheck === true && observation.attemptBudget === 1
      && foulMoves.length === 0 && selected.role !== "K" && selected.usi[1] !== "*" && checkContext) {
    const destination = selected.usi.slice(2, 4);
    const evidenceAge = recaptureAge.get(destination);
    if (evidenceAge !== undefined && evidenceAge > ESCAPE_EVIDENCE_AGE_LIMIT) {
      const originWeights = new Map();
      for (const checker of activeCheckHypotheses) {
        const weight = hypWeight(checker, checkContext.king, checkContext, true);
        originWeights.set(checker.square, (originWeights.get(checker.square) ?? 0) + weight);
      }
      const destinationWeight = originWeights.get(destination) ?? 0;
      const maximumWeight = Math.max(0, ...originWeights.values());
      const topOriginCount = [...originWeights.values()].filter((weight) => weight === maximumWeight).length;
      if (destinationWeight > 0 && destinationWeight === maximumWeight && topOriginCount === 1) {
        const kingAlternative = scored.find((candidate) => candidate.role === "K"
          && candidate.usi.slice(2, 4) === destination);
        if (kingAlternative) selected = kingAlternative;
      }
    }
  }
  return {
    usi: selected.usi, features: selected.features, score: selected.score,
    brainVersion: BRAIN_VERSION, profileId: selectedProfile.id, candidateCount: candidates.length,
  };
}
