"""Entering the boss castle proves it stands, without reading its ドクロ.

Production g2025 2026-12-31, chapter 5: the first army entered ボス at 73.9 min,
the ドクロ was first read at 94.9 min, and in between every castle kept its only
general at home. No sortie left from 76.1 to 96.8 min.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart, hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

ENTRY = 'フェデリーニしょうぐんがボスじょうにせめこんだ!!'
# The lists as the month's visit at 92.2 min recorded them.
GARRISON = {
    'アイアイエー': ['リーキ'], 'アルマムーン': ['シェーブル'], 'オトラント': [],
    'カルーン': ['どうし', 'エピィ'], 'クロチェット': ['タルタル'], 'ジュメルズ': ['ガルバンゾー'],
    'テラビル': ['カペリーニ'], 'バスカビル': ['ココット'], 'ヒュペルボレア': ['ヴィーナス'],
    'プトレマイス': ['デュオニソス'], 'ボッサール': ['セミヨン']}


def normal(chapter):
    return [c for c in chart.castles(chapter) if not chart.is_boss_castle(c)]


def memory(chapter=5, **extra):
    return {'chapter': chapter, 'captured': normal(chapter), 'lost': [], 'rta_shopped': chapter,
            'world': {'garrison': {c: list(g) for c, g in GARRISON.items()} if chapter == 5 else {}},
            '_records': [], **extra}


def enter(mem):
    policy.message_step(Screen(lines=[], hand=None, text=ENTRY, kind='boss_attack_started'), mem)


def boss_sends(mem, monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    request = {'chapter': 5, 'owned': sorted(GARRISON), 'lost': [], 'garrison': GARRISON}
    with chart.map_context(mem):
        return [o for o in rta_chart.arrange(mem, {}, request).values() if o['target'] == 'ボス']


def test_the_entry_message_opens_the_boss_castle_and_says_so():
    mem = memory()
    enter(mem)
    assert mem['rta_boss_open'] == 5
    assert [r['decision'] for r in mem['_records']].count('rta_boss_entered') == 1
    mem['boss_entry_hold'] = None
    enter(mem)
    assert [r['decision'] for r in mem['_records']].count('rta_boss_entered') == 1


def test_the_entry_counts_even_while_its_order_is_unmatched():
    mem = memory()
    enter(mem)          # no launched order: the message itself is held
    assert 'attack_observed' not in [r['decision'] for r in mem['_records']]
    assert mem['rta_boss_open'] == 5


def test_the_only_general_of_a_castle_marches_once_the_boss_was_entered(monkeypatch):
    mem = memory()
    assert boss_sends(mem, monkeypatch) == []
    enter(mem)
    sends = boss_sends(mem, monkeypatch)
    assert sends and {o['source'] for o in sends} <= {c for c, g in GARRISON.items() if len(g) == 1}


def test_a_roster_read_no_longer_waits_for_the_armies_on_the_road():
    mem = memory(rta_marches={'ラビオリ': {'target': 'ボス', 'due': 10 ** 6}})
    read = {'step': 'M1', 'general': None, 'source': 'ジュメルズ', 'target': 'ボス',
            'purpose': 'attack', 'roster_probe': True}
    with chart.map_context(mem):
        assert rta_chart.hands_off(mem, read)
        enter(mem)
        assert not rta_chart.hands_off(mem, read)


def test_the_boss_stays_open_when_a_side_castle_falls_afterwards():
    mem = memory()
    enter(mem)
    mem.update(captured=[c for c in normal(5) if c != 'クロチェット'], lost=['クロチェット'])
    assert rta_chart.situation(mem)['boss_open']
    assert not [r['id'] for r in rta_chart.matched(mem) if r['id'].startswith('5-retake')]


@pytest.mark.parametrize('chapter', [1, 4])
def test_the_chapters_with_their_own_proof_keep_it(chapter):
    mem = memory(chapter)
    enter(mem)
    assert 'rta_boss_open' not in mem


def test_what_the_chart_records_after_the_step_reaches_the_log(monkeypatch):
    policy_mem = memory(boss_skull_seen=5)
    policy_mem.pop('_records')
    monkeypatch.setattr(orchestrator, '_decide_impl',
                        lambda *a, **k: ([], {'policy': policy_mem, '_records': [{'decision': 'first'}]}))
    _actions, updated = orchestrator.decide(None, {'policy': policy_mem})
    assert [r['decision'] for r in updated['_records']] == ['first', 'rta_boss_appeared']
    assert '_records' not in updated['policy']
