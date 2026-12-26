from __future__ import annotations

import textwrap
import unittest

import pytest

from docich.nethack_observation import normalize_tty
from docich.nethack_policy import decline_prompt


def tty_layout(*message_rows: str, map_fragment: str = "") -> str:
    """80x24 capture with a stale, playable map behind the message window."""
    lines = [" " * 80 for _ in range(24)]
    lines[10] = " " * 20 + map_fragment
    lines[14] = " " * 38 + "|...|"
    lines[15] = " " * 38 + "|.@.|"
    lines[16] = " " * 38 + "|..#|"
    lines[17] = " " * 38 + "-----"
    lines[22] = "Docich the Stripling St:17 Dx:12 Co:18 In:7 Wi:11 Ch:8 Lawful"
    lines[23] = "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1 T:12"
    lines[:len(message_rows)] = message_rows
    assert all(len(line) <= 80 for line in lines)
    return "\n".join(line.ljust(80) for line in lines)


@pytest.mark.parametrize("message,expected,decline", [
    ("You hit the goblin. --More--", "more", None),
    ("Really save? [yn] (n)", "yes_no", "decline_save"),
    ("Really attack the kitten? [yn] (n)", "yes_no", "decline_attack"),
    ("In what direction?", "direction", None),
    ("What do you want to drink? [a-z or ?*]", "selection", None),
    ("Call a potion:", "text", None),
    ("Name an individual object:", "text", None),
    ("Unknown question?", "unknown", None),
])
def test_top_message_region_in_full_tty_layout(message, expected, decline):
    # Map glyphs must not override a direction, selection or More prompt.
    obs = normalize_tty(tty_layout(message, map_fragment="|.[yn.|"))
    assert obs.prompt == expected
    assert decline_prompt(obs) == decline
    assert obs.player == (40, 14)


@pytest.mark.parametrize("message", ["", "You see here a potion."])
@pytest.mark.parametrize("fragment", [
    "|.[yn.|", "|.(y/n).|", "|.yes or no.|", "|.--More--.|",
    "|.In what direction.|", "|.pick an object.|", "|.(end).|",
])
def test_map_glyphs_are_not_prompt_text(message, fragment):
    obs = normalize_tty(tty_layout(message, map_fragment=fragment))
    assert obs.prompt == "none"
    assert fragment in obs.map_rows[9]
    assert obs.player == (40, 14)


@pytest.mark.parametrize("length", [60, 73, 78])
@pytest.mark.parametrize("map_row", ["-" * 80, "#" * 80, "dfyn" * 20, "[yn" * 26])
def test_long_normal_message_does_not_use_next_map_row_as_wrap_evidence(length, map_row):
    message = "You see " + "x" * (length - len("You see .")) + "."
    assert len(message) == length
    obs = normalize_tty(tty_layout(message, map_row))
    assert obs.prompt == "none"
    assert obs.map_rows[0].rstrip() == map_row
    assert obs.player == (40, 14)


@pytest.mark.parametrize("message", ["Really", "Really save", "Really attack the kitten", "Would you like to inspect"])
@pytest.mark.parametrize("map_row", ["", "-" * 80, "#" * 80, "dfyn" * 20])
def test_incomplete_question_stem_holds_independent_of_next_row(message, map_row):
    obs = normalize_tty(tty_layout(message, map_row))
    assert obs.prompt == "unknown"
    assert decline_prompt(obs) is None


@pytest.mark.parametrize("message", [
    "Would you like to inspect " + "this unusual object " * 5 + "before continuing?",
    "Really attack the " + "very " * 20 + "peaceful kitten? [yn] (n)",
    " " * 68 + "Really save? [yn] (n)",
])
@pytest.mark.parametrize("wrap", ["hard", "word"])
def test_wrapped_questions_in_full_tty_are_unknown_not_answers(message, wrap):
    message_rows = (
        [message[i:i + 80] for i in range(0, len(message), 80)]
        if wrap == "hard" else textwrap.wrap(message, width=80)
    )
    assert len(message_rows) > 1
    obs = normalize_tty(tty_layout(*message_rows))
    assert obs.prompt == "unknown"
    assert decline_prompt(obs) is None
    assert obs.player == (40, 14)  # wrapped text must not shift map coordinates


BANNER = "Konnichi wa docich, welcome to NetHack!  You are a lawful female human Samurai."


@pytest.mark.parametrize(("length", "expected"), [(71, "none"), (72, "more"), (79, "more")])
def test_more_marker_next_row_starts_at_tty_co_minus_marker_width(length, expected):
    message = "x" * length
    obs = normalize_tty(tty_layout(message, "--More--"))
    assert obs.prompt == expected


def test_more_marker_pushed_to_the_next_row_is_a_more_prompt():
    # Production 2026-09-28 gen427: the 79-column banner leaves no room for
    # ``--More--``, so NetHack prints the marker alone on the next row. That
    # row carries no question text; treating it as a wrapped question held
    # every input until the corner's stall guard fired.
    assert len(BANNER) == 79
    obs = normalize_tty(tty_layout(BANNER, "--More--"))
    assert obs.prompt == "more"
    assert obs.player == (40, 14)


def test_wrapped_initial_welcome_role_more_is_a_pager():
    # NetHack word-wraps shorter greetings before the role. The continuation
    # then shares row one with the pager marker instead of leaving a bare
    # marker: ``Archeologist.--More--``. Production 2026-12-18 sat on this
    # exact screen while the policy kept sending rest/movement keys that the
    # pager ignored.
    obs = normalize_tty(tty_layout(
        "Hello ubuntu, welcome to NetHack!  You are a neutral female gnomish",
        "Archeologist.--More--",
    ))
    assert obs.prompt == "more"
    assert obs.player == (40, 14)


def test_wrapped_statement_continuation_more_is_a_pager():
    obs = normalize_tty(tty_layout(
        'You read: "When ? ?ier??r drops in on you, you wil| |c ?empt?c to hit the',
        'ceilin?!".--More--',
    ))
    assert obs.prompt == "more"
    assert obs.player == (40, 14)


@pytest.mark.parametrize("continuation", [
    "Continue?--More--",
    "save? [yn] (n)--More--",
])
def test_wrapped_question_continuation_more_stays_blocking(continuation):
    obs = normalize_tty(tty_layout(
        "Would you like to continue this very dangerous action and then",
        continuation,
    ))
    assert obs.prompt != "more"


def test_complete_initial_welcome_does_not_trust_role_continuation_marker():
    # A complete banner plus arbitrary continuation text is still ambiguous
    # wrap evidence. Only the incomplete greeting's exact role suffix is a
    # pager.
    obs = normalize_tty(tty_layout(BANNER, "Archeologist.--More--"))
    assert obs.prompt != "more"


@pytest.mark.parametrize("marker", ["--More--", "|.........+ --More--"])
def test_multiline_pager_above_a_visible_map_is_more(marker):
    obs = normalize_tty(tty_layout(
        "An introduction is displayed over the dungeon.",
        "The adventure begins after this page.",
        "", marker,
    ))
    assert obs.prompt == "more"


@pytest.mark.parametrize("message,expected", [
    ("Really save? [yn] (n)", "yes_no"),
    ("Really attack the kitten? [yn] (n)", "yes_no"),
    ("What do you want to drink? [a-z or ?*]", "selection"),
    ("In what direction?", "direction"),
    ("Would you like to inspect", "unknown"),
    ("x" * 79, "unknown"),
])
def test_lower_pager_does_not_override_a_question_or_wrapped_message(message, expected):
    obs = normalize_tty(tty_layout(message, "continued text", "--More--"))
    assert obs.prompt == expected


@pytest.mark.parametrize("marker", [
    "|.--More--.|", "x --More--", "--More-- y", "--More--?",
    "|.[yn] --More--", "Read --More--",
])
def test_lower_prompt_vocabulary_is_not_a_pager(marker):
    obs = normalize_tty(tty_layout("You see a room.", "", "", marker))
    assert obs.prompt == "none"


@pytest.mark.parametrize("deity", ["Example", "Example Name", "Example-Name"])
def test_known_legacy_intro_heading_is_not_an_unknown_colon_prompt(deity):
    obs = normalize_tty(tty_layout(
        f"It is written in the Book of {deity}:",
        "After the Creation, Moloch begins this fixture story.",
        "This fixture also names Marduk the Creator.",
        "|.........+ --More--",
    ))
    assert obs.prompt == "more"


@pytest.mark.parametrize("changed_row,value", [
    (0, "A different heading:"),
    (0, "It is written in the Book of Example?"),
    (0, "It is written in the Book of Example: [yn]"),
    (1, "Unrecognized page body."),
    (2, "Unrecognized page body."),
    (2, "Marduk the Creator asks: continue? [yn]"),
    (3, ""),
])
def test_partial_or_question_bearing_legacy_intro_holds(changed_row, value):
    page = [
        "It is written in the Book of Example:",
        "After the Creation, Moloch begins this fixture story.",
        "This fixture also names Marduk the Creator.",
        "--More--",
    ]
    page[changed_row] = value
    assert normalize_tty(tty_layout(*page)).prompt != "more"


@pytest.mark.parametrize("heading", [
    "It is written in the Book of Example:", "A dungeon introduction.",
])
@pytest.mark.parametrize("question", [
    "Really save", "Really attack the kitten", "What do you want to drink",
    "Call a potion:", "Name an individual object:", "In what direction",
    "Would you like to inspect", "Unknown menu:",
])
def test_lower_pager_does_not_answer_incomplete_page_inputs(heading, question):
    obs = normalize_tty(tty_layout(
        heading,
        "After the Creation, Moloch begins this fixture story.",
        "This fixture also names Marduk the Creator.",
        question,
        "--More--",
    ))
    assert obs.prompt == "unknown"


def test_intro_page_input_checks_stop_at_its_pager_marker():
    obs = normalize_tty(tty_layout(
        "It is written in the Book of Example:",
        "After the Creation, Moloch begins this fixture story.",
        "This fixture also names Marduk the Creator.",
        "|.........+ --More--",
        "|....[.]..|",
        "[Adventurer ] St:16 Dx:12",
    ))
    assert obs.prompt == "more"


@pytest.mark.parametrize("location", ["status", "scrollback", "clipped_column"])
def test_pager_outside_the_visible_pre_status_rows_is_ignored(location):
    lines = tty_layout("You see a room.").splitlines()
    if location == "status":
        lines[23] += " --More--"
    elif location == "scrollback":
        lines.append("--More--")
    else:
        lines[3] = " " * 80 + "--More--"
    assert normalize_tty("\n".join(lines)).prompt == "none"


@pytest.mark.parametrize("message", [
    "Really attack the " + "very " * 12 + "peaceful kitten? [yn] (n)",
    "Would you like to inspect " + "this unusual object " * 2 + "before continuing now",
    "x" * 79 + ":",
])
def test_more_marker_row_never_turns_a_full_width_question_into_more(message):
    row = message[:80]
    assert len(row) >= 79
    obs = normalize_tty(tty_layout(row, "--More--"))
    assert obs.prompt == "unknown"
    assert decline_prompt(obs) is None


@pytest.mark.parametrize("continuation", ["--More-- y", "x --More--", "--More--?"])
def test_only_a_bare_more_marker_row_is_trusted(continuation):
    obs = normalize_tty(tty_layout(BANNER, continuation))
    assert obs.prompt == "unknown"


def test_hard_wrap_without_recognizable_question_stem_is_unknown():
    # The only question mark is on the second row. The top row's width, not
    # the following glyphs or question vocabulary, is the blocking evidence.
    obs = normalize_tty(tty_layout("An unusual object " + "x" * 62, "continue?"))
    assert len(obs.message) == 80
    assert obs.prompt == "unknown"


def test_short_split_save_is_not_reconstructed_into_an_allowed_answer():
    obs = normalize_tty(tty_layout("Really save?", "[yn] (n)"))
    assert obs.prompt == "unknown"
    assert decline_prompt(obs) is None


def test_truncated_joined_unknown_question_is_not_gameplay():
    message = "Would you like to inspect " + "this unusual object " * 5 + "before continuing?"
    text = message + "\n" + tty_layout().split("\n", 1)[1]
    obs = normalize_tty(text)
    assert "?" not in obs.message  # beyond the captured first-row width
    assert obs.prompt == "unknown"


class TestNethackObservation(unittest.TestCase):
    def test_visible_status_and_local_map_are_normalized(self) -> None:
        text = (
            "You see here a potion.\n"
            "..@d....\n"
            "..#.....\n"
            "Dlvl:3 $:42 HP:5(20) Pw:7(10) AC:2 Exp:4\n"
            "T:123 Hungry Blind\n"
        )
        obs = normalize_tty(text, cols=80, rows=5)
        self.assertEqual(obs.message, "You see here a potion.")
        self.assertEqual(obs.player, (2, 0))
        self.assertEqual(obs.vitals.hp, 5)
        self.assertEqual(obs.vitals.hp_max, 20)
        self.assertEqual(obs.vitals.hp_ratio, 0.25)
        self.assertEqual(obs.vitals.power, 7)
        self.assertEqual(obs.vitals.power_max, 10)
        self.assertEqual(obs.vitals.ac, 2)
        self.assertEqual(obs.vitals.experience_level, 4)
        self.assertEqual(obs.vitals.dungeon_level, 3)
        self.assertEqual(obs.vitals.gold, 42)
        self.assertEqual(obs.vitals.turn, 123)
        self.assertEqual(obs.conditions, ("Hungry", "Blind"))
        self.assertEqual(obs.prompt, "none")
        self.assertIn("d", obs.visible_neighbors())

        summary = obs.public_summary()
        self.assertEqual(summary["message"], "You see here a potion.")
        self.assertEqual(summary["vitals"]["hp"], 5)
        self.assertEqual(summary["conditions"], ["Hungry", "Blind"])
        self.assertEqual(len(summary["local_map"]), 5)
        # The summary contains only visible terminal-derived fields; it has no
        # monster identity, item identity or unseen-map key.
        self.assertNotIn("monster_identity", summary)
        self.assertNotIn("identified_items", summary)
        self.assertNotIn("unseen_map", summary)

    def test_prompt_types_are_visible_only(self) -> None:
        base = "\n.@..\n....\nHP:10(10) Pw:3(3) AC:5 Exp:1\nDlvl:1 T:2\n"
        cases = {
            "You hit it. --More--": "more",
            "In what direction?": "direction",
            "Really attack? [yn]": "yes_no",
            "What do you want to drink?": "selection",
            "What do you want to name? [abcde or ?*]": "selection",
            "Call a potion:": "text",
            "What do you want to call the kitten?": "text",
            "What do you want to name this long sword?": "text",
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                obs = normalize_tty(message + base, cols=80, rows=5)
                self.assertEqual(obs.prompt, expected)

    def test_ambiguous_player_glyph_fails_soft(self) -> None:
        text = (
            "msg\n"
            ".@.@....\n"
            "........\n"
            "HP:10(10) Pw:3(3) AC:5 Exp:1\n"
            "Dlvl:1 T:2\n"
        )
        obs = normalize_tty(text, cols=80, rows=5)
        self.assertIsNone(obs.player)
        self.assertEqual(obs.local_map(), ())
        self.assertEqual(obs.visible_neighbors(), ())

    def test_pane_cursor_disambiguates_multiple_player_glyphs(self) -> None:
        # Production frame shape (2026-12-16 stall): a restored gameplay
        # frame carried two '@' glyphs; the pane cursor sat on the player.
        # The '@' glyphs are on pane row 1 (map row 0; pane row 0 is the
        # message), cols 1 and 3.
        text = (
            "Hello docich, welcome back to NetHack!\n"
            ".@.@....\n"
            "........\n"
            "HP:15(15) Pw:2(2) AC:7 Exp:1\n"
            "Dlvl:2 T:652\n"
        )
        obs = normalize_tty(text, cols=80, rows=5, pane_cursor=(3, 1))
        self.assertEqual(obs.player, (3, 0))
        # A cursor naming neither candidate changes nothing.
        self.assertIsNone(
            normalize_tty(text, cols=80, rows=5, pane_cursor=(0, 1)).player
        )
        # A cursor on the message row (a pager) must not invent a player.
        self.assertIsNone(
            normalize_tty(text, cols=80, rows=5, pane_cursor=(1, 0)).player
        )
        # Malformed cursors are ignored, never trusted.
        for bad in ((True, 2), (3, -1), ("3", 2)):
            self.assertIsNone(
                normalize_tty(text, cols=80, rows=5, pane_cursor=bad).player
            )
        # A single '@' needs no cursor and ignores a stray one.
        single = text.replace(".@.@....", ".@......")
        self.assertEqual(
            normalize_tty(single, cols=80, rows=5, pane_cursor=(9, 9)).player,
            (1, 0),
        )

    def test_status_block_is_found_without_the_legacy_two_trailing_rows(self) -> None:
        # Real 3.6.7 frame: the status row is second-to-last because a message
        # and a trailing blank row follow it, and the row above the map is the
        # message the map was drawn with. The player must still be seen and the
        # vitals parsed.
        text = (
            "Really save? [yn] (n)\n"
            "------------\n"
            "|$....f.....|\n"
            "|......@...|\n"
            "|..........|\n"
            "------------\n"
            "[Docich the Stripling ] St:17 Dx:12 Co:18 In:7 Wi:11 Ch:8 Lawful\n"
            "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1\n"
        )
        obs = normalize_tty(text, cols=80, rows=24)
        self.assertEqual(obs.player, (7, 2))
        self.assertEqual(obs.vitals.hp, 16)
        self.assertEqual(obs.vitals.hp_max, 16)
        self.assertEqual(obs.vitals.dungeon_level, 1)
        self.assertTrue(any("Dlvl:1" in line for line in obs.status_lines))
        # The map starts below the message row and stops before the status row.
        self.assertTrue(any("|$....f.....|" in row for row in obs.map_rows))

    def test_invalid_local_radius_is_rejected(self) -> None:
        obs = normalize_tty("", cols=8, rows=5)
        with self.assertRaises(ValueError):
            obs.local_map(-1)
        with self.assertRaises(ValueError):
            obs.local_map(9)


if __name__ == "__main__":
    unittest.main()


@pytest.mark.parametrize("message", [
    # Production 2026-10-23 01:02 JST: the resumed run reprinted the dust
    # engraving and the agent held with 0 actions for 608 s (finish_reason
    # stalled, repeated_hold=300, prompt=unknown). It is prose, not a prompt.
    'Something is written here in the dust. You read: "?d acra ??m".',
    "You read: \"Is this a question?\" -- and shrug.",
    "The oracle speaks of a ?d acra ??m. You nod.",
])
def test_sentence_terminated_message_with_question_marks_is_not_a_prompt(message):
    obs = normalize_tty(tty_layout(message))
    assert obs.prompt == "none"


@pytest.mark.parametrize("message", [
    "Really save?",
    "Would you like to inspect this unusual object.",
    "What do you want to eat?",
    "Call a potion:",
    "Choose a spell [a-z].",
    "Continue?",
])
def test_question_forms_keep_blocking_even_with_odd_punctuation(message):
    obs = normalize_tty(tty_layout(message))
    assert obs.prompt not in {"none"}

def test_multi_item_floor_listing_pager_is_a_more_prompt():
    # Harness val4-c 2026-12-25: stepping onto a cluttered tile overlays the
    # "Things that are here:" listing; the trailing ':' masqueraded as an
    # input prompt and the run idled at T21. The listing is generated item
    # prose, never an input request.
    lines = [" " * 80 for _ in range(24)]
    lines[0] = " " * 41 + "Things that are here:"
    lines[1] = " " * 41 + "a human corpse"
    lines[2] = "     ------------                        a yellow gem"
    lines[3] = "     |..<.......|                        7 darts"
    lines[4] = "     |..........+                        --More--"
    lines[5] = "     |..........|"
    lines[18] = "         -.-.----"
    lines[19] = "         |...>..|"
    lines[20] = "         |.@....|"
    lines[21] = "         --------"
    lines[22] = "Bot0 the Stripling             St:16 Dx:15 Co:16 In:12 Wi:9 Ch:7 Lawful"
    lines[23] = "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1 T:21"
    text = "\n".join(line.ljust(80) for line in lines)
    obs = normalize_tty(text)
    assert obs.prompt == "more"


def test_floor_listing_heading_with_map_glyph_prefix_is_a_more_prompt():
    # Harness baseline r0 2026-12-25: the multi-item floor overlay was written
    # over the existing dungeon without clearing the cells before its starting
    # column. The generated heading appeared as ``--- Things that are here:``
    # and the marker row as ``#|$. --More--``. Because the heading was not an
    # exact row, prompt stayed non-more and the run idled at inspect_screen.
    lines = [" " * 80 for _ in range(24)]
    lines[0] = " " * 41 + "There is a doorway here."
    lines[2] = " " * 37 + "--- Things that are here:"
    lines[3] = " " * 37 + "|.. a kobold lord corpse"
    lines[4] = " " * 37 + "|.. 5 darts"
    lines[5] = " " * 36 + "#|$. --More--"
    lines[10] = "     -------#"
    lines[11] = "     |.....|"
    lines[12] = "     |..@..|"
    lines[13] = "     -------"
    lines[22] = "Bot0 the Skirmisher            St:18/02 Dx:13 Co:18 In:8 Wi:8 Ch:8 Lawful"
    lines[23] = "Dlvl:5 $:1 HP:27(36) Pw:6(6) AC:6 Xp:3 T:1321"
    text = "\n".join(line.ljust(80) for line in lines)
    obs = normalize_tty(text)
    assert obs.prompt == "more"


def test_floor_listing_suffix_does_not_hide_question_text_before_it():
    # The row-prefix concession is only for non-letter dungeon/overlay glyphs.
    # If prose containing a real question survives before the heading, the
    # exact heading suffix must not launder it into a page advance.
    lines = [" " * 80 for _ in range(24)]
    lines[0] = ""
    lines[1] = "Really attack the kitten? Things that are here:"
    lines[4] = "     |..........+                        --More--"
    lines[22] = "Bot0 the Stripling             St:16 Dx:15 Co:16 In:12 Wi:9 Ch:7 Lawful"
    lines[23] = "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1 T:21"
    text = "\n".join(line.ljust(80) for line in lines)
    obs = normalize_tty(text)
    assert obs.prompt != "more"


def test_floor_listing_pager_does_not_override_a_real_question_row():
    # If any row inside the pager page is a genuine question the frame must
    # stay blocking; the heading alone never authorizes input.
    lines = [" " * 80 for _ in range(24)]
    lines[0] = " " * 41 + "Things that are here:"
    lines[1] = " " * 41 + "Really attack the kitten? [yn] (n)"
    lines[4] = "     |..........+                        --More--"
    lines[22] = "Bot0 the Stripling             St:16 Dx:15 Co:16 In:12 Wi:9 Ch:7 Lawful"
    lines[23] = "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1 T:21"
    text = "\n".join(line.ljust(80) for line in lines)
    obs = normalize_tty(text)
    assert obs.prompt != "more"

def test_status_attributes_row_is_not_part_of_the_map():
    # Harness val5-a 2026-12-25: the hero walked to the bottom map row and the
    # parser kept the name/attributes status row in the map. Its letters parse
    # as creature glyphs ("I" of "In:9" sat directly below the hero), so the
    # resolver spent 840 iterations bumping a phantom at the map edge.
    lines = [" " * 80 for _ in range(24)]
    lines[0] = ""
    lines[20] = "     -----%#--"
    lines[21] = "          @d"
    lines[22] = "Bot0 the Stripling             St:17 Dx:13 Co:18 In:9 Wi:9 Ch:9 Lawful"
    lines[23] = "Dlvl:1 $:0 HP:16(16) Pw:2(2) AC:6 Xp:1 T:1096"
    text = "\n".join(line.ljust(80) for line in lines)
    obs = normalize_tty(text)
    assert obs.player is not None
    px, py = obs.player
    # No row below the hero may exist in the map: the attributes line is
    # status, not terrain.
    assert py + 1 >= len(obs.map_rows)
    joined = "\n".join(obs.map_rows)
    assert "St:17" not in joined
    assert "In:9" not in joined
    glyphs = set(obs.visible_neighbors())
    assert "I" not in glyphs
    assert "W" not in glyphs
    assert "S" not in glyphs

