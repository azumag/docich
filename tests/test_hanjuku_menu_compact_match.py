"""#5919 のセルフレビュー: 圧縮テキストの行一致が別行を拾わないこと。"""
from docich.hanjuku.os_layer import commands


class _Line:
    def __init__(self, text, y):
        self.text = text
        self.y = y


class _Screen:
    hand = None
    menu_cursor = 40
    kind = "menu"

    def __init__(self, lines):
        self.lines = lines


def test_a_longer_row_does_not_satisfy_a_shorter_label(monkeypatch):
    # Only もうこうげき exists: a request for こうげき must not match it.
    screen = _Screen([_Line("もうこうげき", 40)])
    monkeypatch.setattr(commands, "_options", lambda s: [])
    assert commands._battle_menu_to(screen, 'こうげき') is None
    assert commands._battle_menu_to(screen, 'もうこうげき') == 'here'


def test_the_exact_compact_row_still_moves_the_cursor(monkeypatch):
    screen = _Screen([_Line("もうこうげき", 40), _Line("たまごをつかう", 56)])
    monkeypatch.setattr(commands, "_options", lambda s: [])
    move = commands._battle_menu_to(screen, 'たまごをつかう')
    assert move is not None and move != 'here'
