"""docich#5592: 召喚獣メニューの選択回数に上限を設けて月の占有を防ぐ。"""
from types import SimpleNamespace

from docich.hanjuku.flows import battle_menus as menus


def _screen(cursor=160):
    ally = SimpleNamespace(name='バルーンフィンチ', hp=1000, side='ally')
    enemy = SimpleNamespace(name='ヒュドラ', hp=1000, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + i * 16)
                   for i, s in enumerate(['ふくらむ', 'シャウト', 'たまごに もどれ'])],
        egg_rows=[ally, enemy], menu_cursor=cursor,
    )


def _mem(choices):
    return {'battle': {'ally': 'ヴィーナス', 'enemy': 'クイーン',
                       'monster_menu_choices': choices}}


def test_the_total_choice_cap_closes_the_menu(monkeypatch):
    events = []
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: events.append((event, kw)))
    mem = _mem(menus.MONSTER_MENU_TOTAL_CHOICES + 1)
    assert menus.monster_menu_step(_screen(), mem) == [
        menus.pad('down'), {'type': 'wait', 'ms': 60}, menus.pad('down')]
    assert any(name == 'monster_menu_total_cap' for name, _ in events)


def test_below_the_cap_keeps_the_normal_choice(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _mem(menus.MONSTER_MENU_TOTAL_CHOICES)
    actions = menus.monster_menu_step(_screen(), mem)
    assert actions == [menus.pad('a')]


def test_the_cap_logs_once(monkeypatch):
    events = []
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: events.append((event, kw)))
    mem = _mem(menus.MONSTER_MENU_TOTAL_CHOICES + 1)
    menus.monster_menu_step(_screen(), mem)
    menus.monster_menu_step(_screen(), mem)
    assert sum(1 for name, _ in events if name == 'monster_menu_total_cap') == 1


def test_the_cap_confirms_the_return_row_instead_of_pressing_b(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _mem(menus.MONSTER_MENU_TOTAL_CHOICES + 1)
    assert menus.monster_menu_step(_screen(cursor=160), mem) == [
        menus.pad('down'), {'type': 'wait', 'ms': 60}, menus.pad('down')]
    assert mem['monster_menu_choice'] == 'retreat'
    assert menus.monster_menu_step(_screen(cursor=192), mem) == [menus.pad('a')]


def test_the_cap_counts_choices_without_a_normal_battle_record(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = {}
    assert menus.monster_menu_step(_screen(), mem) == [menus.pad('a')]
    counter = mem['monster_menu_choices_menu']
    assert counter['scope'] == ['バルーンフィンチ', 'ヒュドラ']
    assert counter['count'] == 1
    # An interleaved enemy-owned menu must neither reset the pair counter nor
    # prematurely consume the cap log while holding for enemy AI.
    enemy_screen = SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + i * 16)
                   for i, s in enumerate(['まきつく', 'ウォーター', 'たまごに もどれ'])],
        egg_rows=_screen().egg_rows, menu_cursor=160,
    )
    assert menus.monster_menu_step(enemy_screen, mem) == []
    assert mem['monster_menu_choices_menu']['count'] == 1


def test_the_cap_uses_the_menu_scope_counter_without_a_battle_record(monkeypatch):
    events = []
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: events.append((event, kw)))
    mem = {'monster_menu_choices_menu': {
        'scope': ['バルーンフィンチ', 'ヒュドラ'],
        'count': menus.MONSTER_MENU_TOTAL_CHOICES + 1}}
    assert menus.monster_menu_step(_screen(), mem) == [
        menus.pad('down'), {'type': 'wait', 'ms': 60}, menus.pad('down')]
    assert mem['monster_menu_choice'] == 'retreat'
    assert any(name == 'monster_menu_total_cap' for name, _ in events)
