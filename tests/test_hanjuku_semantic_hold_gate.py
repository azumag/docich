"""Semantic hold keys: menus over an animated map count as one screen (#3599).

The no-input gate (see test_hanjuku_no_input_gate.py) counts observations
whose identity is unchanged. Menu/banner kinds get a semantic key, so a
digest-changing background cannot keep the streak at 1 forever. Kept out of
the gate module so the no-input performance comparison stays apples-to-apples.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku_bot import NO_INPUT_HOLD_MAX, decide
from docich.hanjuku_pixels import Frame


def test_an_animated_castle_menu_is_counted_by_its_semantic_key(monkeypatch):
    # #3599: a castle_menu over the animated map got a fresh frame digest on
    # every observation (water cycles), so the digest-keyed streak never
    # passed 2 and the corner ended input_stalled after ~100 s of no input.
    # The menu's own identity -- kind, text, cursor, hand -- is animation
    # independent, so identical reads must accumulate the hold even when the
    # pixels behind the panel keep changing.
    import copy
    from docich.hanjuku_pixels import read_png
    from docich.hanjuku_screen import parse
    from docich.hanjuku.orchestrator import MENU_HOLD_KINDS
    assert 'castle_menu' in MENU_HOLD_KINDS
    root = Path(__file__).parent / 'fixtures' / 'hanjuku'
    base = read_png(root / 'g1059-snow-castle-status-menu.png')
    assert parse(base).kind == 'castle_menu'
    # Variants differ only in the far bottom-right pixel: the parser reads the
    # identical menu while the frame digest changes every observation.
    frames = []
    for i in range(3):
        rgb = bytearray(base.rgb)
        j = (223 * base.width + 255) * 3
        rgb[j:j + 3] = bytes((i + 10, i + 20, i + 30))
        variant = Frame(base.width, base.height, bytes(rgb))
        assert parse(variant).kind == 'castle_menu'
        assert parse(variant).text == parse(base).text
        frames.append(variant)
    assert len({f.digest() for f in frames}) == 3
    # v646 answers a chapterless castle menu itself (status probe, or B on an
    # ambiguous name such as this fixture's アルマムーン). This test is about
    # the hold key of a menu nobody acts on, so keep that owner silent here.
    from docich.hanjuku.flows import deploy
    monkeypatch.setattr(deploy, 'chapterless_status_step', lambda screen, mem: [])
    state = {}
    for i in range(NO_INPUT_HOLD_MAX + 3):
        actions, state = decide(frames[i % 3], copy.deepcopy(state))
        if actions:
            break
    # The digest-keyed gate stayed at 1 forever; the semantic key must fire.
    assert actions
    assert any(r['decision'] == 'no_input_fallback' for r in state['_records'])


def test_battle_resource_menus_use_the_semantic_hold_key():
    from types import SimpleNamespace
    from docich.hanjuku.orchestrator import MENU_HOLD_KINDS, _no_input_hold_key
    for kind in ('monster_menu', 'okunote_menu', 'egg_choice_menu'):
        assert kind in MENU_HOLD_KINDS
        screen = SimpleNamespace(text='たまごをつかう', menu_cursor=0, selected=None,
                                 hand=(138, 169, 156, 181))
        first = _no_input_hold_key(kind, screen, 'digest-a')
        second = _no_input_hold_key(kind, screen, 'digest-b')
        assert first == second and first.startswith(f'menu:{kind}:')
        moved = SimpleNamespace(text='たまごをつかう', menu_cursor=1, selected=None,
                                hand=(138, 185, 156, 197))
        assert _no_input_hold_key(kind, moved, 'digest-a') != first
        unread = SimpleNamespace(text='', menu_cursor=0, selected=None, hand=None)
        assert _no_input_hold_key(kind, unread, 'digest-a') == 'digest-a'
