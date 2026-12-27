"""あたし♥ panel-name canonicalization and support-skill latch regressions."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.judgment.events import _MONSTER_DISPLAY_ALIASES, _monster_owner
from docich.hanjuku_speedrun.hanjuku.os_layer import screen as screen_mod
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad


class _Line:
    def __init__(self, y, spans):
        self.y = y
        self._spans = spans

    def spans(self):
        return list(self._spans)

    def words(self, x0, x1):
        return [(x, w) for x, w in self._spans if x0 <= x < x1]


class _Frame:
    height = 224

    def pixel(self, x, y):
        return screen_mod.ALLY_MARK


@pytest.mark.parametrize('symbols', [('あ', 'た', 'し', '♥'), ('あ', 'た', 'し', '☆'), ('あ', 'た', 'し')])
def test_egg_rows_canonicalizes_gapped_atashi_panel_name(monkeypatch, symbols):
    spans = [(8 + 8 * i, ch) for i, ch in enumerate(symbols)]
    spans.append((48, '770'))
    monkeypatch.setattr(screen_mod, 'read_lines',
                        lambda *args, **kwargs: [_Line(180, spans)])
    rows = screen_mod._egg_rows(_Frame())
    assert [(row.name, row.hp, row.side) for row in rows] == [
        ('あ た し ♥', 770, 'ally')]


def _view(ally_name, ally_hp=60, enemy_hp=100):
    ally = SimpleNamespace(name=ally_name, hp=ally_hp, side='ally')
    enemy = SimpleNamespace(name='コロコロムシ', hp=enemy_hp, side='enemy')
    skills = ('くちづけ♥', 'かたらい♥')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate([*skills, 'たまごにもどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160, field_soldiers=(None, 0),
    ), SimpleNamespace(name=ally_name, hp=ally_hp)


def _step(sc, mem):
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    for _ in range(10):
        acts = menus.monster_menu_step(sc, mem)
        if acts == [pad('a')]:
            record = next(r for r in mem['_records']
                          if r.get('decision') == 'monster_menu_choice')
            return mem['monster_menu_choice'], record
        choice = mem.get('monster_menu_choice')
        if choice == 'skill1':
            sc.menu_cursor = sc.menu_rows[0].y
        elif choice == 'skill2':
            sc.menu_cursor = sc.menu_rows[1].y
        else:
            sc.menu_cursor = sc.menu_rows[-1].y
    raise AssertionError('never sent')


@pytest.fixture(autouse=True)
def no_return_risk(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})


def test_atashi_status_skill_is_latched_and_attack_takes_over(monkeypatch):
    sc, ally = _view('あ た し ♥')
    enemy = SimpleNamespace(name='コロコロムシ', hp=100)
    skill_lines = [SimpleNamespace(known=s, spans=lambda: [(176, s)])
                   for s in ('くちづけ♥', 'かたらい♥')]
    assert _monster_owner(skill_lines, ally, enemy) == 'ally'

    mem = {'chapter': 3, 'tick': 1, 'battle': {}}
    first, first_record = _step(sc, mem)
    assert first == 'skill2'
    assert first_record['observed_metric']['monster_attack_policy']['rule'] == 'status_when_losing'
    assert mem['battle']['monster_status_tried']['tried'] == {'skill2': 'かたらい♥'}

    second, second_record = _step(sc, mem)
    assert second == 'skill1'
    assert second_record['observed_metric']['monster_status_repeat_blocked'] == ['skill2']
    assert '状態異常技はこの敵モンスターに1回試行済み' in second_record['reason']


@pytest.mark.parametrize('raw', ['あたし♥', 'あたし☆', 'あ　た　し　☆'])
def test_legacy_atashi_spellings_resolve_to_the_canonical_monster(raw):
    assert _MONSTER_DISPLAY_ALIASES[raw] == 'あ た し ♥'
