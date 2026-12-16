"""A measured empty battle card list closes every reopen path for that battle."""

from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.judgment import battle as rules
from test_hanjuku_survival import menu


def memory(cards=('ゼンマイン', 'ミックミー')):
    cur = {
        'enemy': 'クミン', 'ally': 'ココット', 'enemy_hp': 40, 'ally_hp': 30,
        'start_enemy_hp': 40, 'start_ally_hp': 30, 'side': 'attack', 'step': 'x',
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': list(cards),
        'card_flow': {'card': cards[0], 'stage': 'list', 'tactic_id': 'test-card'},
    }
    return {'chapter': 1, 'tick': 1, 'battle': cur}


def empty_screen(kind='text'):
    return Screen([], None, 'なにももってない', kind=kind)


def battle_screen(mem, text=''):
    cur = mem['battle']
    return Screen([], None, text, kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))


def empty_battle_screen(mem):
    return battle_screen(mem, 'なにももってない')


def test_empty_first_card_list_latches_every_reopen_path_for_the_battle(monkeypatch):
    mem = memory()
    cur = mem['battle']
    assert battle_menus.card_list_step(empty_screen(), mem) == [p.pad('b'), p.pad('b')]
    assert cur['cards_empty_observed'] is True
    assert cur['survival']['cards_exhausted'] is True
    assert cur['survival']['listed_cards'] == []
    assert 'cards_exhausted_kit' not in cur['survival']
    assert 'card_damage_list_blocked' not in cur
    assert battle_menus._remaining_carried_cards(mem, cur) == []
    assert rules._card_usable_here(cur) is False

    # Even with the cursor on きりふだ, survival navigation may move toward the
    # egg/exit but never spends A to reopen the empty card list.
    actions = battle_menus._survival_menu(menu(selected=1), mem, cur)
    assert actions != [p.pad('a')] or not cur.get('card_flow')
    assert not (cur.get('card_flow') or {}).get('survival')

    # The chart/tactic loop does not mint another card flow while this battle lives.
    monkeypatch.setattr(battle_flow, '_tactics', lambda *args: [
        {'enemy': 'クミン', 'card': 'ミックミー', 'open': True, 'note': '開幕'}])
    cur['card_flow'] = None
    battle_flow.battle_step(battle_screen(mem), mem)
    assert not (cur.get('card_flow') or {}).get('card')

    # Both the critical-card shortcut and the bounded final inspection are
    # closed by the measured empty list.
    monkeypatch.setattr(battle_menus, '_critical_safe_card', lambda *args: 'エンジェリン')
    cur['ally_hp'] = 1
    cur['card_flow'] = None
    battle_menus._survival_menu(menu(selected=1), mem, cur)
    assert not (cur.get('card_flow') or {}).get('survival')
    cur['survival'].update(cards_checked=3, cards_exhausted=False,
                           cards_attempted=['ミックミー'])
    cur['cards_unclassified'] = ['ミックミー']
    battle_menus._survival_menu(menu(selected=1), mem, cur)
    assert not (cur.get('card_flow') or {}).get('survival')


def test_survival_empty_list_latches_immediately_and_rearms_cannot_reopen():
    mem = memory(('エンジェリン',))
    cur = mem['battle']
    cur['survival'] = {'opens': 1, 'menu_ticks': 0, 'cards_checked': 1,
                       'cards_attempted': [], 'egg_attempted': False}
    cur['card_flow'] = {'card': None, 'stage': 'list', 'survival': True, 'list_ticks': 0}
    assert battle_menus.card_list_step(empty_screen(), mem) == [p.pad('b')]
    assert cur['cards_empty_observed'] is True
    assert cur['card_flow'] is None
    assert cur['survival']['cards_exhausted'] is True

    cur['enemy_summon_observed'] = True
    cur['survival']['exhausted'] = True
    assert battle_flow._post_summon_rescue_rearm(mem, cur) is False
    assert cur['survival']['cards_exhausted'] is True

    cur['card_damage_rescue_needed'] = True
    cur['card_damage_list_blocked'] = {'key': 'old', 'cards': ['エンジェリン']}
    cur['ally_soldiers'] = 1
    cur['enemy_soldiers'] = 0
    rules._card_damage_recheck_resources(mem, cur)
    assert cur['survival']['cards_exhausted'] is True


def test_empty_text_on_a_battle_kind_frame_is_routed_to_the_card_list_owner():
    mem = memory()
    cur = mem['battle']
    assert battle_flow.battle_step(empty_battle_screen(mem), mem) == [p.pad('b'), p.pad('b')]
    assert cur['cards_empty_observed'] is True
    assert any(r['decision'] == 'battle_cards_empty_observed' for r in mem['_records'])


def test_the_latch_does_not_leak_into_the_next_battle_state():
    cur = {
        'enemy': 'クミン', 'ally': 'ココット', 'enemy_hp': 40, 'ally_hp': 30,
        'side': 'attack', 'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
    }
    assert 'cards_empty_observed' not in cur
    assert rules._card_usable_here(cur) is True


def _orphan_empty_text_state(monkeypatch, mem):
    from docich.hanjuku import orchestrator
    from docich.hanjuku.os_layer import screen as screen_mod

    screen = empty_screen()
    monkeypatch.setattr(screen_mod, 'parse', lambda frame, phase=None: screen)
    monkeypatch.setattr(orchestrator, 'classify', lambda frame: 'dialogue')

    class DummyFrame:
        def digest(self):
            return 'orphan-empty-card-list-text'

    return orchestrator, DummyFrame(), {'policy': mem}


def test_orchestrator_routes_orphan_empty_card_text_to_b_and_latches(monkeypatch):
    mem = memory()
    cur = mem['battle']
    cur['card_flow'] = None
    cur['summon_scene'] = True

    orchestrator, frame, state = _orphan_empty_text_state(monkeypatch, mem)
    actions, updated = orchestrator.decide(frame, state)

    assert actions == [p.pad('b')]
    assert cur['cards_empty_observed'] is True
    assert any(r.get('decision') == 'battle_cards_empty_observed'
               and (r.get('observed_metric') or {}).get('source') == 'orphan_empty_card_list'
               for r in updated.get('_records') or [])
    assert not any(r.get('decision') == 'summon_dialogue_advanced'
                   for r in updated.get('_records') or [])


def test_repeated_orphan_empty_card_text_keeps_returning_b(monkeypatch):
    mem = memory()
    cur = mem['battle']
    cur['card_flow'] = None
    cur['summon_scene'] = True

    orchestrator, frame, state = _orphan_empty_text_state(monkeypatch, mem)
    seen_records = []
    for _ in range(6):
        actions, updated = orchestrator.decide(frame, state)
        assert actions == [p.pad('b')]
        seen_records.extend(updated.get('_records') or [])
        state = updated

    assert cur['cards_empty_observed'] is True
    assert not any(r.get('decision') == 'summon_dialogue_advanced'
                   for r in seen_records)


def test_orphan_empty_card_text_outside_battle_does_not_take_the_battle_route(monkeypatch):
    mem = {'chapter': 1, 'tick': 1}
    orchestrator, frame, state = _orphan_empty_text_state(monkeypatch, mem)
    calls = []
    real = battle_menus.card_list_step

    def spy(screen, memory):
        calls.append((screen, memory))
        return real(screen, memory)

    monkeypatch.setattr(battle_menus, 'card_list_step', spy)
    _, updated = orchestrator.decide(frame, state)

    assert calls == []
    assert 'battle' not in updated['policy']
    assert not any(r.get('decision') == 'battle_cards_empty_observed'
                   for r in updated.get('_records') or [])


def test_summon_dialogue_pace_never_holds_a_on_an_empty_card_list_text():
    mem = memory()
    cur = mem['battle']
    cur['card_flow'] = None
    cur['summon_scene'] = True

    for i in range(10):
        actions = battle_menus.summon_dialogue_pace(
            empty_screen(), mem, 'dialogue', 'text', [], f'digest-{i}')
        assert actions == []
    assert battle_menus.summon_dialogue_pace(
        empty_screen(), mem, 'dialogue', 'text', [p.pad('b')], 'digest-b') == [p.pad('b')]
    assert not any(r.get('decision') == 'summon_dialogue_advanced'
                   for r in mem.get('_records') or [])
