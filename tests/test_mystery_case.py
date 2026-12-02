"""Deterministic mystery case engine: fairness is the whole point (#684).

The case truth (culprit/method/motive/clues) must be reproducible from one
seed, committed before anything is shown, and never present in the public
board before the reveal. v4 adds world packs, three-part prologues, suspect
relations/traits/sub-motives and three deduction shapes — every seed must
still yield exactly one culprit derivable from published material alone.
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import mystery_case
from docich.mystery_case import (
    MAX_ROOMS,
    MAX_SUSPECTS,
    MIN_ROOMS,
    MIN_SUSPECTS,
    PATTERN_LABELS,
    PATTERN_RECORD,
    PATTERN_TRACE,
    PATTERN_WITNESS,
    THEME_PACKS,
    CaseError,
    COMMITMENT_PREFIX,
    ai_detective_choice,
    commitment,
    generate,
    new_seed,
    poll_actions,
    poll_question,
    public_board,
    reveal,
    verify_reveal,
)


def _pack(pack_id):
    return next(pack for pack in THEME_PACKS if pack["id"] == pack_id)


def test_same_seed_produces_the_same_case_and_a_different_seed_does_not():
    first = generate(12345)
    second = generate(12345)
    assert first.culprit.name == second.culprit.name
    assert first.method == second.method and first.motive == second.motive
    assert [c.text for c in first.clues] == [c.text for c in second.clues]
    assert first.alibi_of(0) == second.alibi_of(0)
    assert first.theme == second.theme and first.pattern == second.pattern

    other = generate(12346)
    assert (first.culprit.name, first.method, first.seed) != (
        other.culprit.name, other.method, other.seed)


def test_commitment_is_the_published_sha256_of_prefix_and_seed():
    import hashlib

    seed = new_seed()
    assert commitment(1, seed) == hashlib.sha256(
        f"{COMMITMENT_PREFIX}:1:{seed}".encode()).hexdigest()
    assert len(commitment(1, seed)) == 64
    with pytest.raises(CaseError):
        commitment(0, seed)
    with pytest.raises(CaseError):
        commitment(1, -1)
    with pytest.raises(CaseError):
        commitment(1, 2**64)


def test_case_bounds_respect_the_twitch_choice_limits():
    case = generate(7)
    assert MIN_SUSPECTS <= len(case.suspects) <= MAX_SUSPECTS
    assert MIN_ROOMS <= len(case.rooms) <= MAX_ROOMS
    for suspect in case.suspects:
        assert len(suspect.name) <= 25 and len(suspect.role) <= 25
        assert len(suspect.trait) <= 25
        assert suspect.name not in ("\n", "")
    # Poll choices stay within Helix's 2..5 for both phases.
    assert 2 <= len(poll_actions(case, "investigate")) <= 5
    assert 2 <= len(poll_actions(case, "interrogate")) <= 5
    for value, label in poll_actions(case, "investigate") + poll_actions(case, "interrogate"):
        assert 1 <= len(label) <= 25 and value
    assert poll_question(case, "investigate")
    assert poll_question(case, "interrogate")
    with pytest.raises(CaseError):
        poll_actions(case, "reveal")


def test_every_theme_pack_and_deduction_pattern_eventually_appears():
    """The seed must be able to reach every world and every deduction shape."""
    seen_themes = set()
    seen_patterns = set()
    for seed in range(900):
        case = generate(seed)
        seen_themes.add(case.theme)
        seen_patterns.add(case.pattern)
    assert seen_themes == {pack["id"] for pack in THEME_PACKS}
    assert seen_patterns == {PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD}
    assert set(PATTERN_LABELS) == seen_patterns


def test_theme_packs_are_self_consistent():
    """Within a pack, names/roles/traits must be unique: the deduction relies
    on a trait or role authority singling out exactly one suspect."""
    for pack in THEME_PACKS:
        names = [row[0] for row in pack["suspects"]]
        roles = [row[1] for row in pack["suspects"]]
        traits = [row[2] for row in pack["suspects"]]
        assert len(set(names)) == len(names)
        assert len(set(roles)) == len(roles)
        assert len(set(traits)) == len(traits)
        assert len(pack["suspects"]) >= MAX_SUSPECTS
        assert len(pack["rooms"]) >= MAX_ROOMS
        assert pack["sub_motives"]
        assert pack["patterns"]


def test_suspects_carry_public_character_and_bounded_strings():
    for seed in range(200):
        case = generate(seed)
        sub_motive_holders = 0
        for suspect in case.suspects:
            assert suspect.trait and len(suspect.trait) <= 25
            assert suspect.relation and len(suspect.relation) <= 25
            assert len(suspect.name) <= 25 and len(suspect.role) <= 25
            if suspect.sub_motive:
                sub_motive_holders += 1
                assert len(suspect.sub_motive) <= 60
        # 1-2 suspects carry a misdirection sub-motive. #6073: the draw
        # covers every suspect, culprit included — an innocent-only draw
        # made "no sub-motive" a perfect meta-tell for guilt.
        assert 1 <= sub_motive_holders <= 2


def test_sub_motive_can_land_on_the_culprit_too():
    """#6073 regression: over the 600-seed sweep at least one case must give
    the culprit a sub-motive; before the fix this was impossible (0/600)
    and instantly cleared 1-2 innocents by meta-reading."""
    culprit_holders = 0
    innocent_holders = 0
    for seed in range(600):
        case = generate(seed)
        for index, suspect in enumerate(case.suspects):
            if not suspect.sub_motive:
                continue
            if index == case.culprit_index:
                culprit_holders += 1
            else:
                innocent_holders += 1
    assert culprit_holders > 0
    # Innocents still carry grievance hooks across the sweep as well.
    assert innocent_holders > 0


def test_prologue_is_three_theme_linked_parts():
    for seed in range(200):
        case = generate(seed)
        assert len(case.intro) == 3
        situation, spark, anomaly = case.intro
        for line in case.intro:
            assert 1 <= len(line) <= 80
        # Situation: why everyone gathered — names the venue and the count.
        assert case.place in situation and str(len(case.suspects)) in situation
        # Spark: what the victim was about to expose — names the victim.
        assert case.victim in spark
        # Anomaly: the scene oddity that matters later — venue or time anchor.
        assert case.place in anomaly or case.time_label in anomaly


def test_key_clue_contradicts_only_the_culprit_and_stays_in_one_room():
    for seed in range(1, 40):
        case = generate(seed)
        key_clues = [c for c in case.clues if c.key]
        assert len(key_clues) == 1
        key = key_clues[0]
        assert key.room_id in {room.id for room in case.rooms}
        assert case.alibi_of(case.culprit_index)
        if case.pattern == PATTERN_TRACE:
            # The trace clue points at the culprit's carried trait, not the name.
            assert case.culprit.trait in key.text
            assert case.culprit.name not in key.text
            assert key.kind == "contradiction"
        elif case.pattern == PATTERN_RECORD:
            # The access record points at the culprit's unique role authority.
            assert case.culprit.role in key.text
            assert key.kind == "contradiction"
        else:
            # Witness pattern: the scene clue stays neutral; the seed is the
            # sighting testimony delivered through interrogation.
            assert key.kind == "scene"
            assert len(case.sightings) == 1


def test_witness_sighting_is_bounded_and_names_only_the_trait():
    seen = 0
    for seed in range(900):
        case = generate(seed)
        if case.pattern != PATTERN_WITNESS:
            assert not case.sightings
            continue
        seen += 1
        assert len(case.sightings) == 1
        sighting = case.sightings[0]
        assert sighting.speaker_index != case.culprit_index
        assert sighting.suspects == (case.culprit_index,)
        assert sighting.room_id != case.culprit_alibi_room_id
        # #6073: the sighting room is the speaker's own alibi room — the
        # testimony "{time}、{room}…見た" must not contradict the speaker's
        # "{time}、{room}…いた" alibi, and it must never be the culprit's
        # claimed room or the evidence room.
        assert sighting.room_id == case.alibi_room_id(sighting.speaker_index)
        assert sighting.room_id != case.culprit_evidence_room_id
        assert case.culprit.trait in sighting.text
        assert case.time_label in sighting.text
        assert len(sighting.text) <= 120
        # The speaker is an innocent who gave an alibi.
        assert case.alibis[sighting.speaker_index] is not None
    assert seen > 100


def test_public_board_hides_the_truth_until_the_reveal():
    case = generate(99)
    board = public_board(case)
    blob = repr(board)
    assert case.commitment in board["commitment"]
    assert case.commitment in blob
    assert case.culprit.name not in blob or case.culprit.name in "".join(
        s["name"] for s in board["suspects"])  # suspect list is public, guilt is not
    assert "method" not in board and "motive" not in board and "seed" not in board
    assert all("alibi" not in s for s in board["suspects"])
    assert all("sighting" not in s for s in board["suspects"])
    assert all(not r.get("clue") for r in board["rooms"])
    # Public character fields are on the board from the start.
    for entry, suspect in zip(board["suspects"], case.suspects):
        assert entry["trait"] == suspect.trait
        assert entry["relation"] == suspect.relation

    searched = board["rooms"][0]["id"]
    after = public_board(case, revealed_rooms=(searched,))
    entry = next(r for r in after["rooms"] if r["id"] == searched)
    assert entry["searched"] is True and entry["clue"]

    revealed = reveal(case)
    final = public_board(case, revealed=revealed)
    assert final["reveal"]["culprit"]["name"] == case.culprit.name
    assert final["reveal"]["seed"] == case.seed
    assert final["reveal"]["theme"] == case.theme_label
    assert final["reveal"]["pattern"] in PATTERN_LABELS.values()
    with pytest.raises(CaseError):
        public_board(case, revealed={**revealed, "culprit": {"name": "someone", "role": "x"}})


def test_full_pre_reveal_dossier_still_hides_the_solution():
    """#2757 A publishes every clue and alibi before the prediction — the
    answer words themselves must still be absent from that board."""
    for seed in (3, 99, 1234, 98765):
        case = generate(seed)
        board = public_board(
            case,
            revealed_rooms=tuple(room.id for room in case.rooms),
            revealed_suspects=tuple(range(len(case.suspects))),
        )
        blob = "".join(str(value) for value in board.values())
        blob += "".join(str(s) for s in board["suspects"])
        blob += "".join(str(r) for r in board["rooms"])
        assert "reveal" not in board
        assert "seed" not in board
        assert case.method not in blob
        assert case.motive not in blob
        assert case.method_how not in blob
        assert case.motive_reason not in blob
        # The clues themselves are the intended material.
        assert all(r.get("clue") for r in board["rooms"])
        assert all(s.get("alibi") for s in board["suspects"])
        # The witness testimony is interrogation output, published with alibis.
        if case.pattern == PATTERN_WITNESS:
            speaker = case.sightings[0].speaker_index
            assert board["suspects"][speaker].get("sighting")


def test_every_seed_is_uniquely_deducible_from_the_published_material():
    """#2757 A: the culprit is derivable from published material alone, always.

    ``contradicted_suspects`` works from the clues and alibis a viewer sees,
    so the sweep pins the whole acceptance criterion rather than a sample.
    """
    from docich.mystery_case import (
        _textual_contradicted, contradicted_suspects, placements, solve)

    for seed in range(600):
        case = generate(seed)
        assert solve(case) == case.culprit_index, seed
        assert contradicted_suspects(case) == (case.culprit_index,), seed
        # The viewer-side rule (name/trait/role substring matching over the
        # published texts) must also single out exactly the culprit —
        # generation retries draws where e.g. a victim title contains an
        # innocent's role word.
        assert _textual_contradicted(case) == (case.culprit_index,), seed

        # Every room has a clue and every suspect an alibi: nothing is hidden.
        assert len(case.clues) == len(case.rooms)
        assert sorted(c.room_id for c in case.clues) == sorted(
            room.id for room in case.rooms)
        for index in range(len(case.suspects)):
            assert case.alibi_of(index)

        placed = placements(case)
        for index in range(len(case.suspects)):
            alibi_room = case.alibi_room_id(index)
            if index == case.culprit_index:
                # Published material really negates the culprit's own claim.
                assert placed[index], seed
                assert all(room_id != alibi_room for room_id in placed[index])
            else:
                # Innocent placements never contradict their alibi.
                assert set(placed[index]) <= {alibi_room}, seed
                # ... and each innocent alibi is corroborated: either another
                # suspect backs it up, or a time-anchored clue places them in
                # the room they named.
                room, partners = case.alibis[index]
                assert partners or placed[index], seed


def test_method_and_motive_are_tied_to_the_culprit_and_the_evidence():
    """#2757 A/B: the method/motive are not free-floating vocabulary."""
    for seed in range(1, 60):
        case = generate(seed)
        key = next(c for c in case.clues if c.key)
        assert case.method_evidence in key.text
        if case.pattern == PATTERN_TRACE:
            assert case.culprit.trait in key.text
        elif case.pattern == PATTERN_RECORD:
            assert case.culprit.role in key.text
        motive_clue = next(c for c in case.clues if c.kind == "motive")
        assert case.motive_evidence in motive_clue.text
        assert motive_clue.room_id == case.motive_room_id
        assert case.motive_room_id == case.culprit_alibi_room_id
        if case.pattern != PATTERN_WITNESS:
            assert case.time_label in key.text
        # The engine's own narrative is built from those facts.
        story = reveal(case)
        assert story["method_how"] and story["motive_reason"]
        assert story["method_evidence"] == case.method_evidence


def test_reveal_explains_the_whole_case():
    """#2757 B: the publication carries the full story and the reasoning."""
    for seed in (2711, 42, 777):
        case = generate(seed)
        published = reveal(case)
        innocent_names = {s.name for s in case.suspects} - {case.culprit.name}

        assert len(published["timeline"]) >= 4
        timeline_blob = "".join(published["timeline"])
        assert case.culprit.name in timeline_blob
        assert case.victim in timeline_blob
        assert case.time_label in timeline_blob
        # The prologue spark/anomaly open the story.
        assert case.intro[1] in timeline_blob
        assert case.intro[2] in timeline_blob
        # The method is explained, not just named.
        assert published["method_how"] and published["method_how"] != case.method
        assert published["method_evidence"] in timeline_blob
        # The motive links culprit and victim, and names its evidence and place.
        assert case.culprit.name in published["motive_reason"]
        assert published["motive_evidence"] == case.motive_evidence
        assert published["motive_room"]
        # The contradiction names the broken alibi room and the evidence.
        assert case.culprit.name in published["contradiction"]
        assert "両立しない" in published["contradiction"]
        # Every other suspect gets an explicit reason to be cleared.
        exclusions = published["exclusions"]
        assert len(exclusions) == len(case.suspects) - 1
        for index, suspect in enumerate(case.suspects):
            if suspect.name == case.culprit.name:
                continue
            assert any(suspect.name in line for line in exclusions)
            assert any(case.alibis[index][0].name in line for line in exclusions)
            # Sub-motive holders are cleared *despite* their grievance.
            if suspect.sub_motive:
                assert any(suspect.sub_motive in line for line in exclusions)
        assert innocent_names


def test_verify_reveal_covers_the_explanation_fields():
    case = generate(77)
    published = reveal(case)
    assert verify_reveal(published, case) is True
    for key in ("timeline", "contradiction", "exclusions", "motive_reason",
                "theme", "pattern"):
        tampered = reveal(case)
        tampered[key] = "改変"
        assert verify_reveal(tampered, case) is False


def test_verify_reveal_accepts_only_the_exact_case():
    case = generate(5)
    assert verify_reveal(reveal(case), case) is True
    tampered = reveal(case)
    tampered["method"] = "別の手法"
    assert verify_reveal(tampered, case) is False
    assert verify_reveal(None, case) is False
    assert verify_reveal({}, case) is False


def test_ai_detective_choice_is_seeded_and_bounded():
    case = generate(11)
    import random

    rng_a = random.Random(f"{case.seed}:investigate:solo")
    rng_b = random.Random(f"{case.seed}:investigate:solo")
    values = {value for value, _label in poll_actions(case, "investigate")}
    pick = ai_detective_choice(case, "investigate", rng_a)
    assert pick == ai_detective_choice(case, "investigate", rng_b)
    assert pick in values


def test_the_scenario_pools_are_wide_enough_for_repeat_airings():
    # owner 2026-11-23: 「毎回同じシナリオ」— the world packs multiply the
    # combination space far beyond the old flat pools.
    combos = {(generate(seed).victim, generate(seed).place)
              for seed in range(120)}
    assert len(combos) >= 60
    themes = {generate(seed).theme for seed in range(120)}
    assert len(themes) >= 5


def test_alibi_phrasing_varies_so_alone_is_not_a_meta_tell():
    # Culprit and solo innocents draw from the same phrasing pool; over many
    # seeds the wording must vary so "was alone" alone never gives anyone away.
    solo_phrasings = set()
    for seed in range(300):
        case = generate(seed)
        solo_phrasings.add(case.alibi_of(case.culprit_index))
    assert len(solo_phrasings) >= 4


def test_alibi_of_unknown_partner_forms_a_bounded_sentence():
    case = generate(3)
    for index in range(len(case.suspects)):
        text = case.alibi_of(index)
        assert isinstance(text, str) and len(text) <= 80
