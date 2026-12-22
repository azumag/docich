"""g1190 ch12 2026-11-24: the scrolled five-item battle command list.

The real bot sent DOWN four times to look for an おくのて row that this human
list does not have. The list then showed only きりふだ/たいきゃく (the grey
たまご row is unread), so ``battle_menu_close`` answered it with B 297 times;
B does not close this box. The measured recovery is ↑×4 then A on the exact
こうげき row (7 hits, 23 damage). もうこうげき must never be confirmed: in the
same probe Ku-mon swallowed Athena on that row.

These tests drive ``docich.hanjuku_bot.decide`` (the dispatcher), not just the
flow, and use the exact frames saved by the isolated probe. policy is JSON
round-tripped between observations, and policy.battle keeps the live stale
エストラゴン/カシス context so the egg preempt cannot scroll the box back down.

The follow-up reproduced the second silent stop on a real enemy-general
command menu (g747): its rows sit in the left column (x=40) and the player's
up is ignored.  A stale actor must not start the human scroll there, and an
exhausted episode must release the frame within a bounded hold instead of
returning [] forever.
"""
from __future__ import annotations

import json
from itertools import takewhile
from pathlib import Path

from docich.hanjuku_bot import decide
from docich.hanjuku_pixels import read_png

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures' / 'hanjuku'
IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1190-ch1v9',
            'generation': 1190, 'lease_id': '57DCA681-418A-4146-B0D8-13A591B41CC9'}
FRAMES = {
    'bottom': 'g1190-battle-menu-scrolled-bottom.png',
    'up1': 'g1190-battle-menu-scroll-up1.png',
    'up2': 'g1190-battle-menu-scroll-up2.png',
    'up3': 'g1190-battle-menu-scroll-up3.png',
    'top': 'g1190-battle-menu-scroll-up4.png',
}


def stale_policy(*, guard_downs=4):
    """The live 19:38-20:09 policy.battle, still on エストラゴン vs カシス."""
    return {
        'chapter': 12,
        'tick': 504001,
        # Already met: these cases are about the menu, not the form's first sighting.
        'final_boss_form': {'form': 'ボイルド', 'hp': 889, 'tick': 504000},
        'variant': 'chart_adjusted',
        'egg_battle': True,
        'egg_action': 'attack',
        'battle': {
            'ally': 'エストラゴン',
            'enemy': 'カシス',
            'ally_hp': 66,
            'enemy_hp': 889,
            'start_ally_hp': 66,
            'start_enemy_hp': 1200,
            'side': 'defense',
            'castle': 'ファンゴル',
            'egg_battle': True,
            'card_summon_observed': True,
            'enemy_summon_observed': True,
            'summon_egg_unavailable': True,
            'summon_enemy_hp': 889,
            'cards_used': [],
            'cards_selected': [],
            'cards_unclassified': [],
            'planned_cards': [],
            'card_evidence_version': 1,
            'survival': {
                'opens': 1,
                'pending_opens': 0,
                'menu_ticks': 10620,
                'cards_attempted': [],
                'cards_checked': 1,
                'egg_attempted': False,
                'listed_cards': ['クースカン', 'ビッグウェイブ'],
                'cards_exhausted': True,
                'exhausted': True,
                'exhausted_closed': True,
                'exhausted_waits': 10598,
                'exhausted_recloses': 6,
            },
            'okunote_summon_preempt': {
                'downs': guard_downs,
                'opens': 0,
                'stage': 'scrolling',
            },
        },
    }


def state(*, guard_downs=4):
    return {'policy': stale_policy(guard_downs=guard_downs)}


def frame(name):
    return read_png(FIXTURES / FRAMES[name]).resized()


def observe(name, state, records):
    """One dispatcher observation; policy is round-tripped through JSON."""
    actions, updated = decide(frame(name), state, run_identity=IDENTITY)
    records.extend(updated.get('_records') or [])
    next_state = {key: value for key, value in updated.items()
                  if key not in ('_records', '_experience')}
    next_state['policy'] = json.loads(json.dumps(next_state['policy']))
    # The long hold after an attack choice belongs to test_hanjuku_fast_forward_scenes.
    presses = takewhile(lambda a: a.get('type') == 'pad', actions)
    return [list(a.get('buttons') or []) for a in presses], next_state


def test_bottom_page_is_scrolled_up_not_closed_with_b():
    records = []
    actions, _ = observe('bottom', state(), records)
    assert actions == [['up']], actions
    assert [r['decision'] for r in records] == ['battle_menu_scroll_up']


def test_the_dispatcher_walks_all_four_pages_then_confirms_exact_kougeki():
    records = []
    st = state()
    sent = []
    for name in ('bottom', 'up1', 'up2', 'up3', 'top'):
        actions, st = observe(name, st, records)
        sent.extend(actions)
    assert sent == [['up'], ['up'], ['up'], ['up'], ['a']], sent
    assert not any(buttons in (['b'], ['down']) for buttons in sent)
    decisions = [r['decision'] for r in records]
    assert decisions.count('battle_menu_scroll_up') == 4
    assert decisions[-1] == 'battle_menu_scroll_attack'
    # A on こうげき pops the episode; the next attack starts a fresh walk.
    assert 'human_command_scroll' not in st['policy']['battle']


def test_the_middle_page_with_the_cursor_on_moukougeki_sends_up_without_a():
    records = []
    actions, st = observe('up3', state(), records)
    assert actions == [['up']], actions
    assert 'battle_menu_scroll_attack' not in [r['decision'] for r in records]
    # もうこうげき was never confirmed; the next top page confirms こうげき.
    actions, st = observe('top', st, records)
    assert actions == [['a']], actions
    assert [r['decision'] for r in records][-1] == 'battle_menu_scroll_attack'


def test_a_carried_card_is_not_walked_past_by_the_attack_scroll():
    # docich#6649 (g1613 ch12): with フットバース still carried, the visible
    # きりふだ row owns the box.  The generic attack-scroll fallback must not
    # keep walking up past it until the row-unread latch releases the turn.
    records = []
    st = state()
    # Keep this card-owner regression on a retreat-forbidden general: strong
    # generals now own the live retreat path instead of the card row probe.
    st['policy']['battle'].update(ally='ポセイドン', side='attack', planned_cards=['フットバース'],
                                  cards_selected=[], cards_used=[], cards_unclassified=[])
    actions, st = observe('up3', st, records)
    assert actions == [['down']], actions
    assert 'human_command_scroll' not in st['policy']['battle']
    assert not any(r['decision'] in ('battle_menu_scroll_up', 'battle_menu_scroll_attack')
                   for r in records)


def test_a_carried_card_under_the_cursor_opens_instead_of_scrolling_to_attack():
    # The same middle page is きりふだ with the cursor already on it.  Without
    # a carried card the anti-stall owner walks it upward toward こうげき;
    # with a usable carried card it must open that row instead.
    records = []
    st = state()
    st['policy']['battle'].update(ally='ポセイドン', side='attack', planned_cards=['フットバース'],
                                  cards_selected=[], cards_used=[], cards_unclassified=[])
    actions, st = observe('up1', st, records)
    assert actions == [['a']], actions
    flow = st['policy']['battle'].get('card_flow')
    assert flow and flow['card'] == 'フットバース'
    assert 'human_command_scroll' not in st['policy']['battle']
    assert any(r['decision'] == 'battle_card' and r.get('card') == 'フットバース'
               for r in records)


def test_upper_page_with_stale_battle_context_does_not_scroll_down_again():
    # No persisted scroll marker and a fresh down budget: the only reason not
    # to send down is the measured ally mismatch (アテナ on screen, エストラ
    # ゴン in policy.battle).
    records = []
    actions, st = observe('top', state(guard_downs=0), records)
    assert actions == [['a']], actions
    assert not any(r.get('decision') == 'battle_okunote_summon_scroll' for r in records)
    assert 'human_command_scroll' not in st['policy']['battle']


def test_the_whole_walk_never_sends_b_or_down_with_stale_policy():
    records = []
    st = state(guard_downs=0)
    sent = []
    for name in ('bottom', 'up1', 'up2', 'up3', 'top'):
        actions, st = observe(name, st, records)
        sent.extend(actions)
    flat = [buttons for buttons in sent]
    assert ['b'] not in flat
    assert ['down'] not in flat
    assert flat[-1] == ['a']
    assert not any(r.get('decision') == 'battle_okunote_summon_scroll' for r in records)


ENEMY_COMMAND_FRAME = 'g747-enemy-command-1310.png'


def observe_png(name, state, records):
    """One dispatcher observation from an arbitrary fixture PNG."""
    actions, updated = decide(read_png(FIXTURES / name).resized(), state,
                              run_identity=IDENTITY)
    records.extend(updated.get('_records') or [])
    next_state = {key: value for key, value in updated.items()
                  if key not in ('_records', '_experience')}
    next_state['policy'] = json.loads(json.dumps(next_state['policy']))
    return [list(a.get('buttons') or []) for a in actions
            if isinstance(a, dict)], next_state


def test_enemy_general_left_column_with_stale_context_is_not_a_human_scroll():
    # Real g747 frame: the enemy general's command menu is in the left column
    # (x=40) and ignores the player's up/down.  The stale policy.battle ally
    # (エストラゴン) is not the panel's ally (てつじん8ごう), but that alone
    # must not turn this box into the human five-item list.
    records = []
    actions, st = observe_png(ENEMY_COMMAND_FRAME, state(guard_downs=0), records)
    assert actions == [], actions
    assert 'human_command_scroll' not in st['policy']['battle']
    assert [r['decision'] for r in records] == ['enemy_general_menu_wait']
    assert not any('scroll' in str(r.get('decision')) for r in records)


def test_enemy_left_column_never_holds_a_persisted_episode():
    # Even if an older observation had started the episode, the first live
    # enemy frame releases it instead of spending six no-op ups and holding.
    records = []
    st = state(guard_downs=0)
    st['policy']['battle']['human_command_scroll'] = {
        'active': True, 'ups': 3, 'observations': 3, 'actor': 'てつじん8ごう'}
    actions, st = observe_png(ENEMY_COMMAND_FRAME, st, records)
    assert actions == [], actions
    assert 'human_command_scroll' not in st['policy']['battle']
    assert records[0]['decision'] == 'battle_menu_scroll_released'


def test_exhausted_episode_releases_within_bounded_observations():
    # A persisted exhausted episode may hold only HUMAN_COMMAND_SCROLL_
    # EXHAUSTED_HOLD observations and then returns the frame to its owner.
    # The old code returned [] on every subsequent observation.
    from docich.hanjuku.flows.battle_menus import HUMAN_COMMAND_SCROLL_EXHAUSTED_HOLD
    records = []
    st = state()
    st['policy']['battle']['human_command_scroll'] = {
        'active': True, 'ups': 6, 'observations': 6, 'actor': 'アテナ',
        'exhausted': True}
    sent = []
    released = False
    for _ in range(HUMAN_COMMAND_SCROLL_EXHAUSTED_HOLD + 2):
        actions, st = observe('bottom', st, records)
        sent.extend(actions)
        if 'human_command_scroll' not in st['policy']['battle']:
            released = True
        if sent:
            break
    assert released
    assert any(r['decision'] == 'battle_menu_scroll_released' for r in records)
    assert sent, 'an input must come out within the bounded hold'


def test_changed_ally_releases_the_old_actor_and_scopes_the_new_episode():
    # The live panel is アテナ; an episode remembered under a different general
    # cannot keep ownership.  The same five-item frame is then owned by アテナ.
    records = []
    st = state()
    st['policy']['battle']['human_command_scroll'] = {
        'active': True, 'ups': 3, 'observations': 3, 'actor': '別の将軍'}
    actions, st = observe('bottom', st, records)
    assert actions == [['up']], actions
    assert records[0]['decision'] == 'battle_menu_scroll_released'
    marker = st['policy']['battle']['human_command_scroll']
    assert marker['actor'] == 'アテナ'


def test_leaving_the_battle_menu_clears_the_episode():
    records = []
    st = state()
    st['policy']['battle']['human_command_scroll'] = {
        'active': True, 'ups': 2, 'observations': 2, 'actor': 'アテナ'}
    actions, st = observe_png('g1075-barmiseri-attack-dialogue.png', st, records)
    assert 'human_command_scroll' not in st['policy']['battle']
    assert any(r['decision'] == 'battle_menu_scroll_released' for r in records)


def test_cursor_row_text_joins_split_spans_but_ignores_the_left_column():
    from docich.hanjuku.flows.battle_menus import _cursor_row_text
    from docich.hanjuku_font import TextLine
    from docich.hanjuku_screen import Screen

    split = Screen([TextLine(176, ((176, 'こう'), (200, 'げき')))], None, 'こうげき')
    split.menu_rows = list(split.lines)
    split.menu_cursor = 176
    assert _cursor_row_text(split) == 'こうげき'
    left = Screen([TextLine(176, ((40, 'こうげき'),))], None, 'こうげき')
    left.menu_rows = list(left.lines)
    left.menu_cursor = 176
    assert _cursor_row_text(left) is None
