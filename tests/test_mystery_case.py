"""Deterministic mystery case engine v6: trick archetypes are the deduction.

The case truth (culprit/method/motive/clues) must be reproducible from one
seed, committed before anything is shown, and never present in the public
board before the reveal. v6 cases must also be solvable through the trick
itself: time-shift evidence, a slip of the tongue, a planted object reversal,
or the intersection of two physical constraints.
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.mystery_case import (
    MAX_ROOMS,
    MAX_SUSPECTS,
    MIN_ROOMS,
    MIN_SUSPECTS,
    PATTERNS,
    PATTERN_FRAME_SWAP,
    PATTERN_LABELS,
    PATTERN_SLIP_OF_TONGUE,
    PATTERN_TIME_SHIFT,
    PATTERN_TWO_FACTOR,
    REVEAL_KEYS,
    THEME_PACKS,
    VERSION,
    CaseError,
    COMMITMENT_PREFIX,
    ai_detective_choice,
    clue_for_room,
    commitment,
    contradicted_suspects,
    generate,
    new_seed,
    poll_actions,
    poll_question,
    public_board,
    reveal,
    solve,
    verify_reveal,
    CLUE_KIND_LABELS,
    _textual_contradicted,
)

SWEEP_SEEDS = 240


def _cases(count=SWEEP_SEEDS):
    return [generate(seed) for seed in range(count)]


def _case_for_pattern(pattern, start=0):
    for seed in range(start, start + 500):
        case = generate(seed)
        if case.pattern == pattern:
            return case
    raise AssertionError(f"pattern not found: {pattern}")


def _clue(case, kind):
    return next(clue for clue in case.clues if clue.kind == kind)


def test_engine_version_is_v6_and_seed_generation_is_deterministic():
    assert VERSION == 6
    first = generate(12345)
    second = generate(12345)
    assert first.culprit.name == second.culprit.name
    assert first.method == second.method and first.motive == second.motive
    assert first.pattern == second.pattern
    assert [c.text for c in first.clues] == [c.text for c in second.clues]
    assert [first.alibi_of(i) for i in range(len(first.suspects))] == [
        second.alibi_of(i) for i in range(len(second.suspects))
    ]
    assert first.intro == second.intro

    other = generate(12346)
    assert (first.culprit.name, first.method, first.pattern, first.seed) != (
        other.culprit.name, other.method, other.pattern, other.seed)


def test_commitment_is_the_published_sha256_of_prefix_version_and_seed():
    import hashlib

    seed = new_seed()
    assert commitment(6, seed) == hashlib.sha256(
        f"{COMMITMENT_PREFIX}:6:{seed}".encode()).hexdigest()
    assert len(commitment(6, seed)) == 64
    assert generate(7).commitment == commitment(VERSION, 7)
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
    assert 2 <= len(poll_actions(case, "investigate")) <= 5
    assert 2 <= len(poll_actions(case, "interrogate")) <= 5
    for value, label in poll_actions(case, "investigate") + poll_actions(case, "interrogate"):
        assert 1 <= len(label) <= 25 and value
    assert poll_question(case, "investigate")
    assert poll_question(case, "interrogate")
    with pytest.raises(CaseError):
        poll_actions(case, "reveal")


def test_every_theme_pack_offers_all_four_trick_archetypes():
    assert set(PATTERNS) == {
        PATTERN_TIME_SHIFT,
        PATTERN_SLIP_OF_TONGUE,
        PATTERN_FRAME_SWAP,
        PATTERN_TWO_FACTOR,
    }
    assert set(PATTERN_LABELS) == set(PATTERNS)
    for pack in THEME_PACKS:
        assert set(pack["patterns"]) == set(PATTERNS)
        names = [row[0] for row in pack["suspects"]]
        roles = [row[1] for row in pack["suspects"]]
        traits = [row[2] for row in pack["suspects"]]
        assert len(set(names)) == len(names)
        assert len(set(roles)) == len(roles)
        assert len(set(traits)) == len(traits)
        assert len(pack["suspects"]) >= MAX_SUSPECTS
        assert len(pack["rooms"]) >= MAX_ROOMS
        assert pack["sub_motives"]


def test_seed_sweep_all_archetypes_unique_solution_and_deterministic_reveal():
    seen = set()
    group_alibi_culprits = 0
    for seed in range(SWEEP_SEEDS):
        case = generate(seed)
        seen.add(case.pattern)
        assert solve(case) == case.culprit_index, seed
        assert contradicted_suspects(case) == (case.culprit_index,), seed
        assert _textual_contradicted(case) == (case.culprit_index,), seed
        assert verify_reveal(reveal(case), case), seed
        assert len(case.clues) == len(case.rooms), seed
        assert sorted(c.room_id for c in case.clues) == sorted(
            room.id for room in case.rooms), seed
        assert all(case.alibi_of(index) for index in range(len(case.suspects))), seed
        if case.alibis[case.culprit_index][1]:
            group_alibi_culprits += 1
        again = generate(seed)
        assert (again.pattern, again.culprit_index, again.method,
                [clue.text for clue in again.clues]) == (
                    case.pattern, case.culprit_index, case.method,
                    [clue.text for clue in case.clues]), seed
    assert seen == set(PATTERNS)
    # v5's structural meta-tell is gone: at least some culprits have a real
    # multi-person alibi instead of always claiming to have been alone.
    assert group_alibi_culprits > 0


def test_solo_alibi_is_not_a_case_level_meta_tell():
    for seed in range(SWEEP_SEEDS):
        case = generate(seed)
        culprit_solo = not case.alibis[case.culprit_index][1]
        innocent_solos = [
            index for index in range(len(case.suspects))
            if index != case.culprit_index and not case.alibis[index][1]
        ]
        if culprit_solo:
            assert innocent_solos, (seed, case.pattern)
        else:
            assert case.pattern == PATTERN_TIME_SHIFT


def test_every_theme_pack_is_reachable_in_the_seed_space():
    seen_themes = set()
    for seed in range(400):
        seen_themes.add(generate(seed).theme)
    assert seen_themes == {pack["id"] for pack in THEME_PACKS}


def test_public_character_colour_does_not_make_missing_sub_motive_a_tell():
    culprit_holders = 0
    innocent_holders = 0
    for case in _cases(300):
        holders = 0
        for index, suspect in enumerate(case.suspects):
            assert suspect.trait and len(suspect.trait) <= 25
            assert suspect.relation and len(suspect.relation) <= 25
            if not suspect.sub_motive:
                continue
            holders += 1
            assert len(suspect.sub_motive) <= 60
            if index == case.culprit_index:
                culprit_holders += 1
            else:
                innocent_holders += 1
        assert 1 <= holders <= 2
    assert culprit_holders > 0
    assert innocent_holders > 0


def test_prologue_anomaly_is_part_of_the_linked_trick_and_is_recovered():
    for case in _cases(120):
        assert len(case.intro) == 3
        situation, spark, anomaly = case.intro
        assert case.place in situation and str(len(case.suspects)) in situation
        assert case.victim in spark
        assert 1 <= len(anomaly) <= 80
        timeline_blob = "".join(case_timeline for case_timeline in reveal(case)["timeline"])
        assert anomaly in timeline_blob
        assert case.method_evidence in timeline_blob
        if case.pattern == PATTERN_TIME_SHIFT:
            assert case.fake_time_label in anomaly
            assert case.true_time_label not in anomaly
        elif case.pattern == PATTERN_TWO_FACTOR:
            scene_name = next(room.name for room in case.rooms
                              if room.id == case.culprit_evidence_room_id)
            assert scene_name in anomaly


def test_time_shift_cases_use_fake_and_true_times_as_the_deduction_rule():
    case = _case_for_pattern(PATTERN_TIME_SHIFT)
    assert case.fake_time_label != case.true_time_label
    assert case.alibi_time_of(case.culprit_index) == case.fake_time_label
    culprit_room, culprit_partners = case.alibis[case.culprit_index]
    assert len(culprit_partners) >= 2
    truth = _clue(case, "time_truth")
    assert case.true_time_label in truth.text and case.fake_time_label in truth.text
    corroborated = set()
    for clue in case.clues:
        if clue.kind == "corroboration" and clue.time_label == case.true_time_label:
            corroborated.update(clue.suspects)
            assert case.true_time_label in clue.text
    assert case.culprit_index not in corroborated
    assert corroborated == set(range(len(case.suspects))) - {case.culprit_index}
    text = reveal(case)["contradiction"]
    assert case.fake_time_label in text and case.true_time_label in text
    assert "両立しない" in text


def test_slip_of_tongue_cases_give_everyone_extra_testimony_but_only_culprit_leaks():
    case = _case_for_pattern(PATTERN_SLIP_OF_TONGUE)
    assert case.secret_detail
    assert len(case.sightings) == len(case.suspects)
    speakers = {sighting.speaker_index for sighting in case.sightings}
    assert speakers == set(range(len(case.suspects)))
    scene = _clue(case, "scene_secret")
    assert case.secret_detail in scene.text
    leaking = [s.speaker_index for s in case.sightings if case.secret_detail in s.text]
    assert leaking == [case.culprit_index]
    # The innocent additions are real testimony too, so "extra statement" is
    # not itself a meta-level guilt tell.
    for sighting in case.sightings:
        if sighting.speaker_index != case.culprit_index:
            assert case.secret_detail not in sighting.text
            assert sighting.text
    solo_like = 0
    for index in range(len(case.suspects)):
        if not case.alibis[index][1]:
            solo_like += 1
    assert solo_like >= 2
    assert "公開前" in reveal(case)["contradiction"]


def test_frame_swap_cases_first_mislead_then_reverse_through_the_borrowed_trait():
    case = _case_for_pattern(PATTERN_FRAME_SWAP)
    decoy_index = case.decoy_index
    assert decoy_index is not None and decoy_index != case.culprit_index
    decoy = case.suspects[decoy_index]
    scene = _clue(case, "decoy_trace")
    assert decoy.trait in scene.text
    link = _clue(case, "frame_link")
    assert case.culprit.name in link.text
    assert decoy.name in link.text and decoy.trait in link.text
    assert any(decoy_index in clue.suspects for clue in case.clues
               if clue.kind == "corroboration")
    text = reveal(case)["contradiction"]
    assert decoy.trait in text and "濡れ衣" in text
    assert case.culprit.name in text


def test_two_factor_cases_intersect_two_multi_person_conditions():
    case = _case_for_pattern(PATTERN_TWO_FACTOR)
    assert len(case.factor_a_indexes) >= 2
    assert len(case.factor_b_indexes) >= 2
    assert set(case.factor_a_indexes) & set(case.factor_b_indexes) == {case.culprit_index}
    clue_a = _clue(case, "factor_a")
    clue_b = _clue(case, "factor_b")
    assert "条件A" in clue_a.text and "条件B" in clue_b.text
    for index in case.factor_a_indexes:
        assert case.suspects[index].name in clue_a.text
    for index in case.factor_b_indexes:
        assert case.suspects[index].name in clue_b.text
    exclusions = reveal(case)["exclusions"]
    assert any("条件A" in line or "条件B" in line for line in exclusions)
    assert "両方" in reveal(case)["contradiction"]


def test_method_anomaly_and_evidence_are_not_random_unrelated_decorations():
    for case in _cases(160):
        published = reveal(case)
        story = "".join(published["timeline"])
        assert case.intro[2] in story
        assert case.method_how in story
        assert case.method_evidence in story
        assert published["method_how"] != case.method
        assert published["method_evidence"] == case.method_evidence
        if case.pattern == PATTERN_TIME_SHIFT:
            assert case.fake_time_label in case.method_how
            assert case.true_time_label in case.method_how
        elif case.pattern == PATTERN_SLIP_OF_TONGUE:
            assert case.secret_detail in case.method_how
        elif case.pattern == PATTERN_FRAME_SWAP:
            decoy = case.suspects[case.decoy_index]
            assert decoy.trait in case.method_how
        else:
            assert case.method_evidence in _clue(case, "scene").text


def test_reveal_explains_two_stage_reasoning_and_excludes_every_innocent():
    for seed in (0, 1, 2, 3, 4, 42, 99):
        case = generate(seed)
        published = reveal(case)
        assert len(published["timeline"]) >= 6
        blob = "".join(published["timeline"])
        assert case.culprit.name in blob and case.victim in blob
        assert case.intro[1] in blob and case.intro[2] in blob
        assert case.method_how in blob and case.method_evidence in blob
        assert "両立しない" in published["contradiction"]
        assert len(published["exclusions"]) == len(case.suspects) - 1
        for index, suspect in enumerate(case.suspects):
            if index == case.culprit_index:
                continue
            assert any(suspect.name in line for line in published["exclusions"])
            if suspect.sub_motive:
                assert any(suspect.sub_motive in line for line in published["exclusions"])


def test_verify_reveal_keeps_the_existing_required_keys_and_rejects_tampering():
    assert REVEAL_KEYS == (
        "version", "seed", "commitment", "theme", "pattern", "culprit", "method",
        "motive", "timeline", "method_how", "method_evidence", "motive_reason",
        "motive_evidence", "motive_room", "contradiction", "exclusions",
    )
    case = generate(77)
    published = reveal(case)
    assert verify_reveal(published, case) is True
    for key in ("version", "seed", "commitment", "theme", "pattern", "culprit",
                "method", "motive", "timeline", "method_how", "method_evidence",
                "motive_reason", "motive_evidence", "motive_room", "contradiction",
                "exclusions"):
        assert key in published
        tampered = reveal(case)
        tampered[key] = "改変"
        assert verify_reveal(tampered, case) is False
    assert verify_reveal(None, case) is False
    assert verify_reveal({}, case) is False


def test_public_board_hides_the_truth_until_the_reveal():
    case = generate(99)
    board = public_board(case)
    assert board["version"] == VERSION
    assert case.commitment in board["commitment"]
    assert "method" not in board and "motive" not in board and "seed" not in board
    assert all("alibi" not in s for s in board["suspects"])
    assert all("sighting" not in s for s in board["suspects"])
    assert all(not r.get("clue") for r in board["rooms"])
    for entry, suspect in zip(board["suspects"], case.suspects):
        assert entry["trait"] == suspect.trait
        assert entry["relation"] == suspect.relation

    full = public_board(
        case,
        revealed_rooms=tuple(room.id for room in case.rooms),
        revealed_suspects=tuple(range(len(case.suspects))),
    )
    blob = "".join(str(value) for value in full.values())
    blob += "".join(str(s) for s in full["suspects"])
    blob += "".join(str(r) for r in full["rooms"])
    assert "reveal" not in full and "seed" not in full
    assert case.method not in blob
    assert case.motive not in blob
    assert case.method_how not in blob
    assert case.motive_reason not in blob
    assert all(r.get("clue") for r in full["rooms"])
    assert all(s.get("alibi") for s in full["suspects"])

    published = reveal(case)
    final = public_board(case, revealed=published)
    assert final["reveal"]["culprit"]["name"] == case.culprit.name
    assert final["reveal"]["seed"] == case.seed
    assert final["reveal"]["pattern"] in PATTERN_LABELS.values()
    with pytest.raises(CaseError):
        public_board(case, revealed={**published, "culprit": {"name": "someone", "role": "x"}})


def test_public_board_detail_follows_the_voted_targets():
    """投票で選ばれた対象だけ詳細（証拠分類・時刻・裏付け）を解禁する。

    アンケート参加の報酬: 選んだ調査・尋問の情報が深くなる。選ばれない
    対象は従来どおり粗い公開のみ。
    """
    case = generate(99)
    room = case.rooms[0]
    board = public_board(
        case,
        revealed_rooms=(room.id,),
        revealed_suspects=(0,),
        detail_rooms=(room.id,),
        detail_suspects=(0,),
    )
    room_entry = board["rooms"][0]
    clue = clue_for_room(case, room.id)
    if clue is not None:
        assert room_entry["clue_kind"] in CLUE_KIND_LABELS.values()
        if clue.time_label:
            assert room_entry["clue_time"] == clue.time_label
        else:
            assert "clue_time" not in room_entry
    suspect_entry = board["suspects"][0]
    assert suspect_entry["alibi_time"] == case.alibi_time_of(0)
    published_corr = {
        i for clue in case.clues
        if clue.kind == "corroboration" and clue.room_id == room.id
        for i in clue.suspects
    }
    if published_corr:
        assert suspect_entry["corroborated"] == (0 in published_corr)
    else:
        # 裏付け記録が一つも公開されていない間はキー自体を出さない
        assert "corroborated" not in suspect_entry
    sighting = case.sighting_of(0)
    if sighting is not None and sighting.suspects:
        assert suspect_entry["sighting_names"]

    # 選ばれていない対象は粗い公開のまま（詳細キーなし）
    plain = public_board(
        case, revealed_rooms=(room.id,), revealed_suspects=(0,))
    assert "clue_kind" not in plain["rooms"][0]
    assert "clue_time" not in plain["rooms"][0]
    assert "alibi_time" not in plain["suspects"][0]
    assert "corroborated" not in plain["suspects"][0]
    assert "sighting_names" not in plain["suspects"][0]

    # 未公開の対象へ detail を指定しても詳細は出ず、生の suspects 構造も
    # どのエントリにも現れない（frame_link/factor 系の漏えい防止）。
    other_room = next(r for r in case.rooms if r.id != room.id)
    hidden = public_board(
        case,
        revealed_rooms=(room.id,),
        revealed_suspects=(0,),
        detail_rooms=(other_room.id,),
        detail_suspects=(1,),
    )
    assert "clue_kind" not in hidden["rooms"][1]
    assert "clue_time" not in hidden["rooms"][1]
    assert "alibi_time" not in hidden["suspects"][1]
    assert "corroborated" not in hidden["suspects"][1]
    assert "sighting_names" not in hidden["suspects"][1]
    for entry in hidden["rooms"] + hidden["suspects"]:
        assert "suspects" not in entry


def test_public_board_corroboration_uses_only_published_rooms():
    """裏付け状況は公開済み部屋の記録だけから計算する。

    未調査の corroboration 記録があってもキー自体を出さない
    （未公開証拠のリーク防止＋記録ゼロの一律「未確認」は誤認を招く）。
    記録のある部屋を公開すると、記録に載るメンバーだけが裏付けありに
    なり、載らないメンバーは「未確認」になる。
    """
    case = next(
        generated for seed in range(64)
        for generated in (generate(seed),)
        if any(clue.kind == "corroboration" for clue in generated.clues))
    corr_clue = next(clue for clue in case.clues
                     if clue.kind == "corroboration")
    member = corr_clue.suspects[0]
    outsider = next(index for index in range(len(case.suspects))
                    if index not in corr_clue.suspects)

    hidden = public_board(case, revealed_suspects=(member,),
                          detail_suspects=(member,))
    assert "corroborated" not in hidden["suspects"][member]

    shown = public_board(
        case,
        revealed_rooms=(corr_clue.room_id,),
        revealed_suspects=(member, outsider),
        detail_suspects=(member, outsider),
    )
    assert shown["suspects"][member]["corroborated"] is True
    assert shown["suspects"][outsider]["corroborated"] is False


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
    combos = {(generate(seed).victim, generate(seed).place)
              for seed in range(120)}
    assert len(combos) >= 60
    themes = {generate(seed).theme for seed in range(120)}
    assert len(themes) >= 5


def test_alibi_sentences_are_bounded_and_group_wording_varies():
    group_phrasings = set()
    solo_phrasings = set()
    for seed in range(240):
        case = generate(seed)
        for index in range(len(case.suspects)):
            text = case.alibi_of(index)
            assert isinstance(text, str) and len(text) <= 90
            if case.alibis[index][1]:
                group_phrasings.add(text)
            else:
                solo_phrasings.add(text)
    assert len(group_phrasings) >= 4
    assert len(solo_phrasings) >= 4
