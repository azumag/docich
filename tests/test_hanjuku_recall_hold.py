"""docich#5108 — [半熟英雄] キャンプ帰還失敗: ch10 将軍不明

A non-operable screen (an unrelated text panel, a battle foreground) used to
spend the recall's 90-observation step budget, so one long message ended the
return at camp_recall_limit while the camped general stayed in the field.
The recall intent is now held instead: ``steps`` never advances while the
screen cannot be operated, ``hold_since`` bounds the wait at
``RECALL_HOLD_TICK_LIMIT`` ticks, and a resumable screen clears it. The
step-limit abort itself is unchanged — including ``RECALL_LIMIT == 90``.

docich#5134 extends the same contract to the 'map' burn path the original
fix missed: a cursorless 'map' frame in ``to_camp`` is held like any other
unoperable screen (bounded by the same tick limit), and a battle that took
the foreground mid-nav restarts the step budget on return — bounded by
``RECALL_BATTLE_RESET_LIMIT`` and ``RECALL_BATTLE_RESET_TICKS``.
"""
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.os_layer.screen import Frame, Screen
from docich.hanjuku.state.regions import flow as _flow
from test_hanjuku_chart_bot import _camp_frame, camp_menu

FRAME = Frame(256, 224, b'\x00' * (256 * 224 * 3))
# A HUD row keeps a cursorless 'map' frame out of map_step's blind
# (chapter-intermission) classification — post-battle fades look like this.
HUD = {'chapter': 6, 'year': 1, 'month': 1, 'gold': 0}


def memory(stage='dest', tick=100):
    mem = {'chapter': 10, 'tick': tick, 'captured': ['ドミノーラ'], '_records': []}
    _flow(mem)['recall'] = {'stage': stage, 'steps': 5, 'target': [135, 125]}
    return mem


def test_recall_limit_is_unchanged():
    assert recall_flow.RECALL_LIMIT == 90


def test_a_non_operable_text_screen_holds_the_recall_without_steps():
    """91 text observations must not burn the step budget (the old #5108
    failure aborted at 90 while a message it could not operate was shown)."""
    mem = memory()
    text = Screen([], None, 'つぎのひはつづく', kind='text')
    for _ in range(91):
        assert recall_flow.camp_recall_step(text, mem, FRAME) is None
    state = _flow(mem)['recall']
    assert state is not None and state['stage'] == 'dest' and state['steps'] == 5
    assert state['hold_since'] == 100
    assert not any(r['decision'] == 'camp_recall_aborted' for r in mem['_records'])


def test_a_battle_foreground_holds_the_recall_without_steps():
    # docich#5134: ch6's to_camp recall was aborted after 91 battle-heavy
    # observations with input_sent=False. Combat belongs to the battle flow,
    # so it must not consume the camp-return operation budget.
    mem = memory(stage='to_camp')
    mem['chapter'] = 6
    battle = Screen([], None, '', kind='battle')
    for _ in range(91):
        assert recall_flow.camp_recall_step(battle, mem, FRAME) is None
    state = _flow(mem)['recall']
    assert state is not None and state['stage'] == 'to_camp'
    assert state['steps'] == 5 and state['hold_since'] == 100
    assert not any(r['decision'] == 'camp_recall_aborted' for r in mem['_records'])


def test_the_hold_aborts_only_after_the_tick_limit():
    mem = memory()
    text = Screen([], None, 'つぎのひはつづく', kind='text')
    assert recall_flow.camp_recall_step(text, mem, FRAME) is None
    assert _flow(mem)['recall']['hold_since'] == 100
    mem['tick'] = 100 + recall_flow.RECALL_HOLD_TICK_LIMIT - 1
    assert recall_flow.camp_recall_step(text, mem, FRAME) is None
    assert _flow(mem).get('recall') is not None            # still held, no early abort
    mem['tick'] = 100 + recall_flow.RECALL_HOLD_TICK_LIMIT
    assert recall_flow.camp_recall_step(text, mem, FRAME) == []
    assert not _flow(mem).get('recall')
    assert _flow(mem)['recall_skip']['tick'] == mem['tick']
    aborted = [r for r in mem['_records'] if r['decision'] == 'camp_recall_aborted']
    assert aborted and aborted[0]['observed_metric']['held_ticks'] \
        == recall_flow.RECALL_HOLD_TICK_LIMIT


def test_a_resumable_screen_clears_the_hold_and_continues_steps():
    """After the held frame the recall picks up where it left off — the same
    steps value, not a restarted or aborted flow."""
    mem = memory(stage='menu', tick=300)
    text = Screen([], None, 'つぎのひはつづく', kind='text')
    assert recall_flow.camp_recall_step(text, mem, FRAME) is None
    assert _flow(mem)['recall']['hold_since'] == 300
    assert recall_flow.camp_recall_step(camp_menu(1), mem, FRAME) == [recall_flow.pad('up')]
    state = _flow(mem)['recall']
    assert 'hold_since' not in state and state['steps'] == 6


def test_a_camp_menu_is_never_treated_as_a_hold():
    """The operable camp menu clears a stale hold instead of being held."""
    mem = memory(stage='menu')
    _flow(mem)['recall']['hold_since'] = 50
    assert recall_flow.camp_recall_step(camp_menu(0), mem, FRAME) == [recall_flow.pad('a')]
    assert 'hold_since' not in _flow(mem)['recall']


def test_a_cursorless_map_frame_in_to_camp_holds_without_steps():
    """docich#5134: the frames that actually burned the ch6 recall were 'map'
    observations with no cursor sprite (the post-battle return animation).
    91 of them must not spend the step budget — the 'battle'-kind version
    above could not have reproduced the failure."""
    mem = memory(stage='to_camp')
    mem['chapter'] = 6
    fade = Screen([], None, '', kind='map', header=dict(HUD))
    for _ in range(91):
        assert recall_flow.camp_recall_step(fade, mem, FRAME) == []
    state = _flow(mem)['recall']
    assert state is not None and state['stage'] == 'to_camp' and state['steps'] == 5
    assert state['hold_since'] == 100
    assert not any(r['decision'] == 'camp_recall_aborted' for r in mem['_records'])


def test_the_cursorless_map_hold_aborts_only_after_the_tick_limit():
    mem = memory(stage='to_camp')
    fade = Screen([], None, '', kind='map', header=dict(HUD))
    assert recall_flow.camp_recall_step(fade, mem, FRAME) == []
    assert _flow(mem)['recall']['hold_since'] == 100
    mem['tick'] = 100 + recall_flow.RECALL_HOLD_TICK_LIMIT - 1
    assert recall_flow.camp_recall_step(fade, mem, FRAME) == []
    assert _flow(mem).get('recall') is not None            # still held, no early abort
    mem['tick'] = 100 + recall_flow.RECALL_HOLD_TICK_LIMIT
    assert recall_flow.camp_recall_step(fade, mem, FRAME) == []
    assert not _flow(mem).get('recall')
    aborted = [r for r in mem['_records'] if r['decision'] == 'camp_recall_aborted']
    assert aborted and aborted[0]['observed_metric']['held_ticks'] \
        == recall_flow.RECALL_HOLD_TICK_LIMIT


def test_a_hudless_map_is_not_held_as_a_fade():
    """A chapter intermission parks on a map with no cursor/HUD/text — the
    blind map map_step advances with A. It keeps the old counted path so the
    recall still releases instead of holding the field for the tick limit."""
    mem = memory(stage='to_camp')
    blind = Screen([], None, '', kind='map')
    assert recall_flow.camp_recall_step(blind, mem, FRAME) == []
    state = _flow(mem)['recall']
    assert 'hold_since' not in state and state['steps'] == 6


def test_a_battle_return_restarts_the_to_camp_budget():
    """Combat pulls the field cursor back to the battle site, so the steps
    burned before it are debt on a position that no longer exists. The first
    operable map frame restarts the budget instead of aborting on it."""
    mem = memory(stage='to_camp')
    mem['chapter'] = 6
    state = _flow(mem)['recall']
    state['steps'] = 90                              # the next counted frame used to abort
    battle = Screen([], None, '', kind='battle')
    assert recall_flow.camp_recall_step(battle, mem, FRAME) is None
    assert state['battle_return'] is True
    field = _camp_frame()                            # the tent is back in view
    actions = recall_flow.camp_recall_step(
        Screen([], None, '', kind='map', cursor=(80, 90)), mem, field)
    assert actions[0]['buttons'] == ['left', 'up']
    assert any(action['buttons'] == ['left'] for action in actions[1:])
    assert state['steps'] == 1 and state['battle_resets'] == 1
    assert 'battle_return' not in state
    assert any(r['decision'] == 'camp_recall_battle_reset' for r in mem['_records'])


def test_a_battle_return_marker_survives_resumable_text_until_map():
    """A menu-stage status panel is resumable; reset only on the later map."""
    mem = memory(stage='menu')
    state = _flow(mem)['recall']
    state['steps'] = 89                              # text takes this to 90; map would abort at 91
    battle = Screen([], None, '', kind='battle')
    assert recall_flow.camp_recall_step(battle, mem, FRAME) is None
    assert state['battle_return'] is True
    status = Screen([], None, 'ステータス', kind='text')
    assert recall_flow.camp_recall_step(status, mem, FRAME) == []
    assert state['steps'] == 90 and state['battle_return'] is True
    field = _camp_frame()
    assert recall_flow.camp_recall_step(
        Screen([], None, '', kind='map', cursor=(80, 90)), mem, field) == []
    assert state['steps'] == 1 and state['battle_resets'] == 1
    assert 'battle_return' not in state


def test_battle_resets_do_not_stretch_a_recall_forever():
    """After RECALL_BATTLE_RESET_LIMIT restarts an eighth battle's return no
    longer refunds the budget: the counted observations run out and the
    recall aborts as before."""
    mem = memory(stage='to_camp')
    state = _flow(mem)['recall']
    state['battle_resets'] = recall_flow.RECALL_BATTLE_RESET_LIMIT
    state['steps'] = 90
    battle = Screen([], None, '', kind='battle')
    assert recall_flow.camp_recall_step(battle, mem, FRAME) is None
    field = _camp_frame()
    assert recall_flow.camp_recall_step(
        Screen([], None, '', kind='map', cursor=(80, 90)), mem, field) == []
    assert not _flow(mem).get('recall')              # 91 > RECALL_LIMIT: aborted
    assert any(r['decision'] == 'camp_recall_aborted' for r in mem['_records'])


def test_battle_resets_expire_outside_the_tick_window():
    mem = memory(stage='to_camp', tick=2000)
    state = _flow(mem)['recall']
    state['battle_resets'] = 1
    state['battle_reset_since'] = 2000 - recall_flow.RECALL_BATTLE_RESET_TICKS
    state['steps'] = 90
    battle = Screen([], None, '', kind='battle')
    assert recall_flow.camp_recall_step(battle, mem, FRAME) is None
    field = _camp_frame()
    assert recall_flow.camp_recall_step(
        Screen([], None, '', kind='map', cursor=(80, 90)), mem, field) == []
    assert not _flow(mem).get('recall')              # window expired: no restart
    assert any(r['decision'] == 'camp_recall_aborted' for r in mem['_records'])


def test_a_castle_menu_opened_instead_of_the_camp_menu_backs_out_and_retries_the_body():
    mem = memory(stage='menu')
    state = _flow(mem)['recall']
    state['target'] = [26, 66]
    state['last_seen'] = [26, 66]
    state['camp_body'] = [34, 76]
    castle = Screen([], None, 'しゅつげきステータス', kind='castle_menu')
    assert recall_flow.camp_recall_step(castle, mem, FRAME) == [recall_flow.pad('b')]
    assert state['stage'] == 'to_camp'
    assert state['target'] == [34, 76]
    assert state['last_seen'] == [34, 76]
    assert state['menu_reopens'] == 1
    rows = [r for r in mem['_records'] if r['decision'] == 'camp_recall_wrong_menu']
    assert len(rows) == 1
    assert rows[0]['observed_metric']['body_retry'] is True


def test_a_repeated_castle_menu_aborts_the_recall_instead_of_waiting_out_the_budget():
    mem = memory(stage='menu')
    state = _flow(mem)['recall']
    state['menu_reopens'] = recall_flow.MENU_REOPEN_LIMIT
    castle = Screen([], None, 'しゅつげきステータス', kind='castle_menu')
    assert recall_flow.camp_recall_step(castle, mem, FRAME) == [recall_flow.pad('b')]
    assert not _flow(mem).get('recall')
    assert mem['uncertain'] is True
    rows = [r for r in mem['_records'] if r['decision'] == 'camp_recall_aborted']
    assert rows and rows[-1]['resulting_event'] == 'wrong_menu_opened'


def test_an_unreadable_status_only_text_menu_backs_out_after_the_open_wait():
    mem = memory(stage='menu')
    state = _flow(mem)['recall']
    state['target'] = [26, 66]
    state['last_seen'] = [26, 66]
    state['camp_body'] = [34, 76]
    foreign = Screen([], None, 'ステータス', kind='text')
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == []
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == []
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == [recall_flow.pad('b')]
    assert state['stage'] == 'to_camp' and state['target'] == [34, 76]
    rows = [r for r in mem['_records'] if r['decision'] == 'camp_recall_wrong_menu']
    assert rows and rows[0]['observed_metric']['screen'] == 'text'


def test_an_unreadable_unknown_menu_backs_out_after_the_open_wait():
    mem = memory(stage='menu')
    state = _flow(mem)['recall']
    foreign = Screen([], None, '', kind='unknown')
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == []
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == []
    assert recall_flow.camp_recall_step(foreign, mem, FRAME) == [recall_flow.pad('b')]
    assert state['stage'] == 'to_camp'
    rows = [r for r in mem['_records'] if r['decision'] == 'camp_recall_wrong_menu']
    assert rows and rows[0]['observed_metric']['screen'] == 'unknown'


def test_a_partial_castle_command_menu_reaches_the_wrong_menu_recovery():
    mem = memory(stage='menu')
    partial_castle = Screen([], None, 'しゅつげき', kind='text')
    assert recall_flow.camp_recall_step(partial_castle, mem, FRAME) == []
    assert recall_flow.camp_recall_step(partial_castle, mem, FRAME) == []
    assert recall_flow.camp_recall_step(partial_castle, mem, FRAME) == [recall_flow.pad('b')]
    rows = [r for r in mem['_records'] if r['decision'] == 'camp_recall_wrong_menu']
    assert rows and rows[0]['observed_metric']['screen'] == 'text'


def test_a_partial_camp_menu_word_is_not_closed_as_a_foreign_menu():
    mem = memory(stage='menu')
    partial = Screen([], None, 'いどう', kind='text')
    for _ in range(4):
        assert recall_flow.camp_recall_step(partial, mem, FRAME) == []
    assert _flow(mem)['recall']['stage'] == 'menu'
    assert not any(r['decision'] == 'camp_recall_wrong_menu' for r in mem['_records'])
