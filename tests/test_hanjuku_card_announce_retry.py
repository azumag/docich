import pytest
"""Owner 2026-11-02 (VSヴィーナス at オトラント): a timed-out card announce means
the list is still open — the carry may never have fired. Retry the same card
once instead of backing out and retreating with it unused."""
from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle
from test_hanjuku_card_damage_gate import memory, cards


@pytest.fixture(autouse=True)
def refused_card(monkeypatch):
    """These tests pin what follows a refusal, so the hit itself is not the reason to allow.

    The rule for hits that do not finish the enemy is in test_hanjuku_card_wear_down.py.
    """
    monkeypatch.setattr('docich.hanjuku.judgment.battle._card_wears_down_enemy', lambda estimate: False)
    # owner 2026-11-25: 総合スコア劣勢の押し込みは tests/test_hanjuku_score_pressure.py が持つ。
    monkeypatch.setattr('docich.hanjuku.judgment.battle._score_pressure', lambda *a: False)


def _first_timeout(mem, names):
    # CARD_ANNOUNCE_LIMIT is 6: the 7th call hits the retry branch.
    for _ in range(7):
        p.card_list_step(cards(names), mem)


def _sha(n):
    return f'{n:064x}'


def _card_screen(names, sha=None):
    screen = cards(names)
    if sha is not None:
        screen.frame_sha256 = sha
    return screen


def _effect_confirmed(mem):
    return next(r for r in mem['_records']
                if r['decision'] == 'battle_card_effect_confirmed')


def test_announce_timeout_retries_same_card_once():
    # ゼンマイン deals 32: lethal against a 32-HP enemy, so the gate allows.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True)
    _first_timeout(mem, ['ゼンマイン'])
    assert flow.get('announce_retried') is True
    assert flow['stage'] == 'list'
    assert mem['battle']['cards_spend_retry'] == ['ゼンマイン']
    assert mem['battle']['cards_spend_attempts'] == {'ゼンマイン': 1}
    assert any(r.get('decision') == 'battle_card_announce_retry'
               for r in mem.get('_records') or [])


def test_retry_reselection_does_not_consume_second_carried_copy():
    # The retry entry is the same physical copy again. With two copies planned,
    # the untouched second copy must remain available instead of being consumed
    # by duplicate entries in the selection-action ledger.
    from docich.hanjuku.flows import battle_menus as menus
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    cur = mem['battle']
    cur['planned_cards'] = ['ゼンマイン', 'ゼンマイン']
    flow = cur['card_flow']
    assert p.card_list_step(cards(['ゼンマイン', 'ゼンマイン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']
    _first_timeout(mem, ['ゼンマイン'])
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    assert p.card_list_step(cards(['ゼンマイン', 'ゼンマイン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン', 'ゼンマイン']
    assert cur['cards_retry_selected'] == ['ゼンマイン']
    assert menus._remaining_carried_cards(mem, cur) == ['ゼンマイン']


def test_announce_retry_still_fires_card_then_second_timeout_backs_out():
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True)
    _first_timeout(mem, ['ゼンマイン'])
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    # List stage re-selects the carried card (A) then re-enters announce.
    out = p.card_list_step(cards(['ゼンマイン']), mem)
    assert out == [p.pad('a')]
    assert flow['stage'] == 'announce' and flow.get('selection_planned')
    # Second timeout gives up bounded — unclassified and B out.
    last = None
    for _ in range(12):
        last = p.card_list_step(cards(['ゼンマイン']), mem)
        if last == [p.pad('b')]:
            break
    assert last == [p.pad('b')]


def test_announce_retry_consumed_card_falls_into_missing_path():
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True)
    _first_timeout(mem, ['ゼンマイン'])
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    # The card is gone from the list (it actually fired): the missing-card
    # path classifies it instead of re-selecting forever.
    outs = [p.card_list_step(cards(['イッテツーン']), mem) for _ in range(6)]
    assert mem['battle']['card_flow'] is None
    assert 'ゼンマイン' in mem['battle'].get('cards_missing', [])


def test_announce_retry_gate_refusal_stays_bounded():
    # A remaining target/ownership guard (boss-only バルムンク outside a boss
    # fight) still exits boundedly through the refusal path, not loop.
    mem = memory('バルムンク')
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True)
    _first_timeout(mem, ['バルムンク'])
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    assert p.card_list_step(cards(['バルムンク']), mem) == [p.pad('b')]
    assert mem['battle']['card_flow'] is None


def test_announce_retry_is_bounded_to_one_attempt():
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True, announce_retried=True)
    # A flow already retried goes straight to unclassified + B on timeout.
    last = None
    for _ in range(10):
        last = p.card_list_step(cards(['ゼンマイン']), mem)
        if last == [p.pad('b')]:
            break
    assert last == [p.pad('b')]


def test_announce_timeout_row_absent_on_two_frames_confirms_use():
    # docich#4977: the card fired and its row left the still-open list, but
    # the announce banner stayed unreadable. Two distinct frames without the
    # row confirm the use instead of retrying.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    cur = mem['battle']
    flow = cur['card_flow']
    flow.update(stage='announce', selection_planned=True,
                names_at_select=['ゼンマイン', 'イッテツーン'])
    outputs = []
    for i in range(7):
        outputs.append(p.card_list_step(_card_screen(['イッテツーン'], sha=_sha(i + 1)), mem))
    # docich#6556: 消費確定で所有者が消えた瞬間、開いたままの一覧が
    # unknown/text のA連打へ落ちた。確定した一覧はBで閉じて戦闘へ戻す。
    assert outputs[-1] == [p.pad('b')]
    assert cur['card_flow'] is None
    assert cur['cards_used'] == ['ゼンマイン']
    assert cur['card_consumption_complete'] is True
    assert _effect_confirmed(mem)['observed_metric']['evidence'] == 'card_row_absent'


def test_announce_timeout_single_absent_frame_still_retries():
    # A lone flickered reading is not a receipt: one absent frame leaves the
    # bounded retry in place.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True,
                names_at_select=['ゼンマイン', 'イッテツーン'])
    for i in range(6):
        p.card_list_step(_card_screen(['ゼンマイン'], sha=_sha(i + 1)), mem)
    p.card_list_step(_card_screen(['イッテツーン'], sha=_sha(7)), mem)
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    assert mem['battle']['cards_used'] == []


def test_announce_absent_evidence_requires_distinct_frames():
    # The same frame re-observed is one observation; identical sha256 repeats
    # cannot stack into the two-frame row-absence evidence.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True,
                names_at_select=['ゼンマイン', 'イッテツーン'])
    for _ in range(7):
        p.card_list_step(_card_screen(['イッテツーン'], sha=_sha(1)), mem)
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    assert mem['battle']['cards_used'] == []


def test_announce_absent_outside_the_selected_list_is_not_evidence():
    # A scrolled window or an OCR misread can show a real card name that was
    # not in the list at selection — that is not the selected row leaving.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    flow.update(stage='announce', selection_planned=True,
                names_at_select=['ゼンマイン', 'イッテツーン'])
    for i in range(7):
        p.card_list_step(_card_screen(['イッテツーン', 'キャトルミュー'], sha=_sha(i + 1)), mem)
    assert flow.get('announce_retried') is True and flow['stage'] == 'list'
    assert mem['battle']['cards_used'] == []


def test_announce_timeout_enemy_soldiers_drop_confirms_use():
    # docich#4977: a live panel on the list shows the enemy soldier count
    # fell after the selection — the card fired even without the banner.
    mem = memory(enemy_hp=32, soldiers=(0, 6))
    cur = mem['battle']
    flow = cur['card_flow']
    flow.update(stage='announce', selection_planned=True,
                enemy_hp_at_open=32, enemy_soldiers_at_open=6,
                names_at_select=['ゼンマイン'])
    for i in range(7):
        screen = _card_screen(['ゼンマイン'], sha=_sha(i + 1))
        screen.battle = Battle('クミン', 32, 'ココット', 22)
        screen.field_soldiers = (0, 3)
        p.card_list_step(screen, mem)
    assert cur['card_flow'] is None
    assert cur['cards_used'] == ['ゼンマイン']
    assert _effect_confirmed(mem)['observed_metric']['evidence'] == 'enemy_soldiers_drop'


def test_retry_then_measured_use_leaves_no_remaining_copy(tmp_path):
    # docich#6777 design change: cards_selected is an action ledger. The retry
    # re-selects the same physical card, so two entries plus one confirmed use
    # are one consumed copy, not evidence of another remaining copy.
    from docich.hanjuku import month_audit as audit
    from test_hanjuku_month_audit import state as audit_state

    mem = memory(enemy_hp=32, soldiers=(0, 0))
    cur = mem['battle']
    flow = cur['card_flow']
    flow.update(enemy_hp_at_open=32, enemy_soldiers_at_open=0)
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']

    for i in range(7):
        screen = _card_screen(['ゼンマイン'], sha=_sha(i + 1))
        screen.battle = Battle('クミン', 32, 'ココット', 22)
        screen.field_soldiers = (0, 0)
        p.card_list_step(screen, mem)
    assert flow['stage'] == 'list' and flow['announce_retried'] is True
    assert cur['cards_spend_retry'] == ['ゼンマイン']
    assert cur['cards_spend_attempts'] == {'ゼンマイン': 1}

    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン', 'ゼンマイン']
    assert cur['cards_retry_selected'] == ['ゼンマイン']
    for i in range(7):
        screen = _card_screen(['ゼンマイン'], sha=_sha(i + 10))
        screen.battle = Battle('クミン', 16, 'ココット', 22)
        screen.field_soldiers = (0, 0)
        p.card_list_step(screen, mem)
    assert cur['card_flow'] is None
    assert cur['cards_used'] == ['ゼンマイン']

    cur.update(ally_hp=0, enemy_hp=16)
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    result = next(r for r in reversed(mem['_records']) if r['decision'] == 'battle_result')
    assert result['outcome'] == 'loss'
    assert result['observed_metric']['cards_selected'] == ['ゼンマイン', 'ゼンマイン']
    assert result['observed_metric']['cards_used'] == ['ゼンマイン']
    assert result['observed_metric']['cards_spend_retry'] == ['ゼンマイン']
    assert result['observed_metric']['cards_retry_selected'] == ['ゼンマイン']

    value = audit_state(7, '6-5', 0)
    audit.observe(tmp_path, audit.capture(value), value, [result], now=1000)
    assert audit.load_incidents(tmp_path) == []


def test_unreadable_list_wait_counts_only_distinct_frames():
    # docich#4977: battle_card_list_unclassified waits for four observations,
    # but the same frame re-observed is not a new one — identical sha256
    # repeats must not spend the bounded wait.
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    for _ in range(8):
        assert p.card_list_step(_card_screen((), sha=_sha(1)), mem) == []
    assert flow.get('list_observations') == 1
    outs = [p.card_list_step(_card_screen((), sha=_sha(i)), mem) for i in (2, 3, 4)]
    assert outs == [[], [], [p.pad('b'), p.pad('b')]]
    assert any(r['decision'] == 'battle_card_list_unclassified' for r in mem['_records'])


def test_nanimomottenai_empty_card_list_backs_out_immediately():
    from docich.hanjuku_screen import Screen
    mem = memory(enemy_hp=37, soldiers=(0, 0))
    mem['battle']['card_flow'] = {'card': 'クースカン', 'stage': 'list', 'list_observations': 0}
    screen = Screen(lines=[], hand=None, text='なにももってない', kind='text', frame_sha256=_sha(1))
    assert p.card_list_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert mem['battle']['card_flow'] is None
    assert mem['battle']['cards_empty_observed'] is True
    assert not mem['battle'].get('cards_missing')
    assert any(r['decision'] == 'battle_card_missing' for r in mem['_records'])


def test_nanimomottenai_defense_kit_read_backs_out_immediately():
    from docich.hanjuku_screen import Screen
    mem = memory(enemy_hp=37, soldiers=(0, 0))
    mem['battle']['card_flow'] = {'card': None, 'stage': 'list', 'read_kit': True, 'list_ticks': 0}
    screen = Screen(lines=[], hand=None, text='なにももってない', kind='text', frame_sha256=_sha(1))
    assert p.card_list_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert mem['battle']['card_flow'] is None
    assert mem['battle']['defense_card_menu']['cards'] == []
    assert mem['battle']['defense_egg_kit_read']['read_done'] is True
    assert mem['battle']['cards_empty_observed'] is True


def test_static_unreadable_card_list_is_bounded():
    from docich.hanjuku.flows.battle_menus import CARD_LIST_SAME_FRAME_LIMIT
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    flow = mem['battle']['card_flow']
    for _ in range(CARD_LIST_SAME_FRAME_LIMIT - 1):
        assert p.card_list_step(_card_screen((), sha=_sha(1)), mem) == []
    assert flow.get('list_observations') == 1
    assert p.card_list_step(_card_screen((), sha=_sha(1)), mem) == [p.pad('b'), p.pad('b')]
    assert mem['battle']['card_flow'] is None
    assert any(r['decision'] == 'battle_card_list_unclassified' for r in mem['_records'])

def test_uncalibrated_card_text_owned_by_card_flow_past_text_fallback(monkeypatch):
    # docich#6394: 使用告知が未校正の text 画面を card_list_step が所有している
    # のに、FIELD_TEXT_HOLD_MAX=4 の汎用fallbackが先にAを押していた。
    from docich.hanjuku import orchestrator
    from docich.hanjuku.os_layer import screen as screen_mod

    mem = memory(enemy_hp=32, soldiers=(0, 0))
    mem['battle']['card_flow'].update(stage='announce', selection_planned=True)
    screen = cards(['ゼンマイン'])
    monkeypatch.setattr(screen_mod, 'parse', lambda frame, phase=None: screen)
    monkeypatch.setattr(orchestrator, 'classify', lambda frame: 'field')

    class DummyFrame:
        def digest(self):
            return 'card-announce-text'

    state = {'policy': mem}
    for _ in range(6):
        actions, state = orchestrator.decide(DummyFrame(), state)
        assert actions == []
    assert not any(r.get('decision') == 'no_input_fallback'
                   for r in state['policy'].get('_records') or [])
    assert state['policy']['battle'].get('card_flow') is not None


def _announce_mem(card):
    from test_hanjuku_card_damage_gate import memory as _memory
    mem = _memory(card=card)
    mem['battle']['card_flow'].update(stage='announce', selection_planned=True)
    return mem


def test_non_damage_card_announce_confirms_on_combat_return():
    # Loss corpus 2026-12-14: non-damage cards (ノリウツール hp_scaled, no
    # damage estimate) have no damage-text receipt, so they always ran to
    # CARD_ANNOUNCE_LIMIT, retried, and booked unclassified.  Returning to
    # the live panel after the effect is their receipt.
    from docich.hanjuku.flows.battle_menus import observe_card_announce_text
    from test_hanjuku_card_damage_gate import panel

    mem = _announce_mem('ノリウツール')
    assert observe_card_announce_text(panel(mem), mem) is True
    cur = mem['battle']
    assert 'ノリウツール' in cur['cards_used']
    assert cur.get('card_flow') is None
    confirmed = _effect_confirmed(mem)
    assert confirmed['observed_metric']['evidence'] == 'combat_return_after_announce'


def test_damage_card_with_missed_text_confirms_on_combat_return():
    from docich.hanjuku.flows.battle_menus import observe_card_announce_text
    from test_hanjuku_card_damage_gate import panel

    mem = _announce_mem('ゼンマイン')
    assert observe_card_announce_text(panel(mem), mem) is True
    assert _effect_confirmed(mem)['observed_metric']['evidence'] == 'combat_return_after_announce'


def test_open_card_list_does_not_confirm_announce():
    from docich.hanjuku.flows.battle_menus import observe_card_announce_text

    mem = _announce_mem('ノリウツール')
    assert observe_card_announce_text(cards(['ノリウツール']), mem) is False
    assert mem['battle'].get('card_flow') is not None
    assert not any(r['decision'] == 'battle_card_effect_confirmed'
                   for r in mem.get('_records') or [])


def test_other_battle_panel_does_not_confirm_announce():
    from docich.hanjuku.flows.battle_menus import observe_card_announce_text
    from docich.hanjuku_screen import Screen

    mem = _announce_mem('ノリウツール')
    other = Screen([], None, '', kind='battle',
                   battle=Battle('別の敵', 30, mem['battle']['ally'], 22))
    assert observe_card_announce_text(other, mem) is False
    assert mem['battle'].get('card_flow') is not None
