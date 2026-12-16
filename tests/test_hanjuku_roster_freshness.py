"""完全名簿の鮮度を使った重複 roster_probe 抑止。"""
from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.strategy import routes
from docich.hanjuku.strategy.orders import _garrison_move
from docich.hanjuku.state.regions import world as _world, plan as _plan_region

HOME = chart.home_castle(1)
TARGET = 'キカンドン'


def fresh_memory():
    mem = {'chapter': 1, 'month': '9-1', 'tick': 100,
           'captured': [HOME], 'lost': [], 'picked': [], '_records': [],
           'plan': {'active': 'probe', 'orders': {'probe': 'pending'}},
           'world': {'garrison': {HOME: ['A']}, 'sorties': {}}}
    routes.note_roster_fresh(mem, HOME, ['A'])
    return mem


def probe_order():
    return {'step': 'probe', 'source': HOME, 'target': TARGET,
            'general': 'A', 'cards': [], 'after': None, 'purpose': 'move',
            'source_probe': True, 'roster_probe': True}


def test_complete_same_month_roster_is_fresh_until_the_window_ends():
    mem = fresh_memory()

    assert routes.roster_fresh(mem, HOME) is True
    mem['tick'] += routes.ROSTER_FRESH_TICKS
    assert routes.roster_fresh(mem, HOME) is False


def test_sortie_return_battle_recruit_and_month_writes_invalidate_freshness():
    for mutate in (
            lambda mem: _garrison_move(mem, 'A', source=HOME),       # 出撃/戦闘後の離城
            lambda mem: _garrison_move(mem, 'B', target=HOME),       # 移動到着・帰還
            lambda mem: (_world(mem).get('garrison') or {}).pop(HOME, None),  # 募集後の再確認要求
            lambda mem: mem.update(month='9-2')):                    # 月替わり
        mem = fresh_memory()
        mutate(mem)
        assert routes.roster_fresh(mem, HOME) is False


def test_fresh_roster_probe_closes_instead_of_reopening_the_list(monkeypatch):
    mem = fresh_memory()
    order = probe_order()
    mem['chart_adjust'] = {'interim_order': order}
    monkeypatch.setattr(deploy, '_hold_unrouted_sortie', lambda *_: None)
    monkeypatch.setattr(deploy, '_hold_locked_boss', lambda *_: None)
    monkeypatch.setattr(deploy, '_broken_hero_order', lambda *_: False)
    monkeypatch.setattr(deploy, '_retake_reserved', lambda *_: False)
    screen = Screen([], (120, 112), 'しゅつげき ステータス', kind='castle_menu')

    assert deploy.deploy_step(screen, mem) == [pad('b')]
    assert _plan_region(mem)['orders']['probe'] == 'done'
    assert any(r['decision'] == 'roster_probe_skipped_fresh' for r in mem['_records'])


def test_a_fresh_roster_is_not_reselected_as_a_stale_probe(monkeypatch):
    from docich.hanjuku.strategy import replan
    mem = fresh_memory()
    source = 'スペンソニア'
    mem['captured'].append(source)
    mem['world']['garrison'][source] = ['B']
    routes.note_roster_fresh(mem, source, ['B'])
    mem['country_general_count'] = {'count': 3}
    monkeypatch.setattr(replan, '_unblocked_boss_source_ready', lambda *_: False)
    monkeypatch.setattr(replan, '_march_blocked', lambda *_: False)
    owned = {HOME, source}

    probe = replan._stale_boss_roster_probe(mem, 1, chart.castles(1), owned, set())
    assert probe is None

    routes.invalidate_roster_freshness(mem, source)
    probe = replan._stale_boss_roster_probe(mem, 1, chart.castles(1), owned, set())
    assert probe is not None and probe['roster_probe'] is True and probe['source'] == source


def test_stale_or_event_invalidated_roster_probe_still_runs(monkeypatch):
    mem = fresh_memory()
    _garrison_move(mem, 'A', source=HOME)
    assert routes.roster_fresh(mem, HOME) is False
    order = probe_order()
    mem['chart_adjust'] = {'interim_order': order}
    monkeypatch.setattr(deploy, '_hold_unrouted_sortie', lambda *_: None)
    monkeypatch.setattr(deploy, '_hold_locked_boss', lambda *_: None)
    monkeypatch.setattr(deploy, '_broken_hero_order', lambda *_: False)
    monkeypatch.setattr(deploy, '_retake_reserved', lambda *_: False)
    monkeypatch.setattr(deploy, '_source_spare_missing', lambda *_args, **_kwargs: False)
    monkeypatch.setattr(deploy, '_check_source_castle', lambda *_: None)
    monkeypatch.setattr(deploy, 'menu_to', lambda *_: 'here')
    monkeypatch.setattr(deploy, '_deploy_input', lambda *_args, **_kwargs: [pad('a')])
    screen = Screen([], (120, 112), 'しゅつげき ステータス', kind='castle_menu')

    assert deploy.deploy_step(screen, mem) == [pad('a')]
    assert _plan_region(mem)['orders']['probe'] == 'pending'
    assert not any(r['decision'] == 'roster_probe_skipped_fresh' for r in mem['_records'])
