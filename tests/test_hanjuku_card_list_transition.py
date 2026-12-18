"""docich#4645: the card list's draw frames are a bounded open transition,
not a melee return; a picker box over the HP panel still selects."""
from pathlib import Path

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku_font import TextLine, UNKNOWN
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import Battle, Screen, parse
from docich.hanjuku.os_layer.commands import _battle_menu_to
from docich.hanjuku.os_layer.readers import ALL_CARD_NAMES, _options
from docich.hanjuku.os_layer.screen import _card_picker_rows
from docich.hanjuku_bot import decide
from docich.hanjuku.flows import battle_menus

from test_hanjuku_card_damage_gate import cards, memory, panel
from test_hanjuku_chart_bot import Canvas

FIXTURES = Path(__file__).parent / 'fixtures/hanjuku'


def transition_memory():
    # ゼンマイン (32 dmg) vs クミン 27 HP without soldiers: a lethal pick.
    return memory('ゼンマイン', soldiers=(0, 0))


def transition_panel(mem):
    return panel(mem, soldiers=(0, 0))


def picker_panel(mem, *names, cursor=176):
    """A battle-classified panel whose lower-right box reads picker rows."""
    screen = transition_panel(mem)
    rows = [TextLine(176 + 16 * i, tuple((176 + 8 * j, ch) for j, ch in enumerate(name)))
            for i, name in enumerate(names)]
    screen.lines = list(rows)
    screen.menu_rows = list(rows)
    screen.menu_cursor = cursor
    screen.text = ''.join(names)
    return screen


@pytest.mark.parametrize('stage', ['down', 'list'])
def test_open_transition_battle_frames_hold_the_flow_until_the_list_arrives(stage):
    # g1190-local ch1: きりふだ選択から一覧の描画まで数観測掛かる。間の実戦闘
    # パネルは白兵復帰ではなく開き途中なので、有界の範囲ではフローを保持する。
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = stage
    for _ in range(p.CARD_LIST_OPEN_WAITS - 1):
        assert p.battle_step(transition_panel(mem), mem) == []
        assert cur['card_flow']['card'] == 'ゼンマイン'
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']
    assert cur['card_flow']['stage'] == 'announce'


@pytest.mark.parametrize('stage', ['down', 'list'])
def test_open_transition_wait_is_bounded_and_records_stage_and_cause(stage):
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = stage
    for _ in range(p.CARD_LIST_OPEN_WAITS):
        assert p.battle_step(transition_panel(mem), mem) == []
    assert cur['card_flow'] is None
    assert cur['cards_selected'] == cur['cards_used'] == cur['cards_unclassified'] == []
    assert not mem.get('kit_spent')
    record = mem['_records'][-1]
    assert record['decision'] == 'battle_card_open_unclassified'
    assert record['general'] == 'ココット'
    assert record['observed_metric']['selection_planned'] is False
    assert record['observed_metric']['stage'] == stage
    assert '一覧' in record['observed_metric']['cause']


def test_picker_rows_on_a_battle_panel_delegate_to_the_list_step():
    # 実切り札一覧がHPパネルと併存して battle 分類のまま残る実画面では、
    # 待機せずそのまま一覧の選択処理へ渡す。
    mem = transition_memory()
    cur = mem['battle']
    screen = picker_panel(mem, 'ゼンマイン')
    assert _card_picker_rows(screen) is True
    assert p.battle_step(screen, mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']
    assert cur['card_flow']['stage'] == 'announce'
    assert cur['card_flow']['selection_planned'] is True
    assert mem['_records'][-1]['decision'] == 'battle_card_selected'
    assert mem['_records'][-1]['general'] == 'ココット'


def test_announce_damage_text_is_a_calibrated_use_receipt():
    # 切り札選択後の効果テキストには札行が残らず、従来は card flow 自体へ
    # ルーティングされなかった。選択入力を握ったままの効果ダメージ表示は
    # 白兵ダメージと区別できる使用 receipt として確定する。
    mem = transition_memory()
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    c = Canvas((20, 120, 20))
    c.text(40, 183, '59ポイントのダメージ!!')
    _, state = decide(c.frame(), {'policy': mem})
    cur = state['policy']['battle']
    assert cur['cards_used'] == ['ゼンマイン']
    assert cur['cards_unclassified'] == []
    assert cur['card_flow'] is None
    assert cur['card_consumption_complete'] is True
    record = next(r for r in state['_records']
                  if r['decision'] == 'battle_card_effect_confirmed')
    assert record['card'] == 'ゼンマイン'
    assert record['observed_metric']['evidence'] == 'damage_text'
    assert record['observed_metric']['damage_points'] == 59


def test_announce_damage_text_does_not_confirm_a_heal_only_card():
    mem = memory('エンジェリン', soldiers=(0, 0))
    cur = mem['battle']
    cur['card_flow'].update(stage='announce', selection_planned=True,
                            names_at_select=['エンジェリン'])
    cur['cards_selected'].append('エンジェリン')
    c = Canvas((20, 120, 20))
    c.text(40, 183, '59ポイントのダメージ!!')
    _, state = decide(c.frame(), {'policy': mem})
    cur = state['policy']['battle']
    assert cur['cards_used'] == []
    assert cur['cards_unclassified'] == []
    assert cur['card_flow'] is not None
    assert not any(r['decision'] == 'battle_card_effect_confirmed'
                   for r in state['_records'])


def test_menu_open_unknown_transition_frames_count_toward_the_spaced_retry():
    # docich#6679 (g1635 ch12 26-6): after the opening-card B, the battle/menu
    # draw stayed classified unknown until the general died. Those transition
    # observations are elapsed menu-open time too; without counting them the
    # bounded retry never fires in exactly the fast lethal battle it protects.
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    state = {'policy': mem}
    frame = Canvas((20, 120, 20)).frame()
    for _ in range(p.CARD_MENU_OPEN_DRAW_WAITS - 1):
        actions, state = decide(frame, state)
        assert actions == []
        assert cur['card_flow']['card'] == 'ゼンマイン'
    actions, state = decide(frame, state)
    assert actions == [p.pad('b')]
    retry = next(r for r in reversed(state['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['card'] == 'ゼンマイン'
    assert retry['observed_metric']['transition_screen'] == 'unknown'


def test_menu_open_text_transition_frames_count_toward_the_same_retry_clock():
    # docich#6786 (g1639 ch8 7-5): the successor battle crossed alternating
    # unknown and readable text/draw frames after the opening-card B.  Counting
    # only unknown frames left the retry below its threshold until HP0, even
    # though the whole elapsed foreground was the same menu-open transition.
    mem = transition_memory()
    # The castle-menu open that launched the attack is still inside its grace
    # when the battle interrupt starts. That field owner must not consume the
    # battle/menu transition's retry clock.
    mem['expect_menu'] = True
    mem['expect_menu_reads'] = 0
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    state = {'policy': mem}
    unknown = Canvas((20, 120, 20)).frame()
    text_canvas = Canvas((20, 120, 20))
    text_canvas.text(40, 183, 'しばらくおまちください')
    text = text_canvas.frame()
    frames = [unknown if n % 2 == 0 else text for n in range(p.CARD_MENU_OPEN_DRAW_WAITS - 1)]
    for frame in frames:
        actions, state = decide(frame, state)
        assert actions == []
        assert cur['card_flow']['card'] == 'ゼンマイン'
    actions, state = decide(unknown, state)
    assert actions == [p.pad('b')]
    retry = next(r for r in reversed(state['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['card'] == 'ゼンマイン'
    assert retry['observed_metric']['transition_screen'] in {'unknown', 'text'}


def test_measured_battle_panel_drops_the_interrupted_castle_menu_grace():
    # Once the battle foreground is measured, the castle-menu open interrupted
    # by that battle can no longer be drawing. Keeping its grace lets field
    # housekeeping claim the first transition frames of the fight (#6786).
    mem = transition_memory()
    mem['expect_menu'] = True
    mem['expect_menu_reads'] = 1
    mem['expect_menu_count_tick'] = 7
    p.battle_step(transition_panel(mem), mem)
    assert 'expect_menu' not in mem
    assert 'expect_menu_reads' not in mem
    assert 'expect_menu_count_tick' not in mem


def test_empty_card_list_text_is_a_menu_receipt_not_open_transition_dead_time():
    # If the menu does open to an explicit empty list while the flow is still
    # stage='menu', that text is the receipt card_list_step must close.  The
    # transition owner may count only frames without list evidence.
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    c = Canvas((20, 120, 20))
    c.text(40, 183, 'きりふだはありません')
    actions, state = decide(c.frame(), {'policy': mem})
    cur = state['policy']['battle']
    assert actions == []
    assert cur['card_flow'].get('battle_frames_without_receipt') is None
    assert not any(r.get('decision') == 'battle_card_menu_open_retry'
                   for r in state['_records'])


def test_read_only_kit_menu_open_counts_text_transition_frames_without_card_retry_receipt():
    # The defensive read-only kit inspection has no card-use receipt, but its
    # text/unknown draw frames still belong to the same bounded open clock.
    mem = transition_memory()
    mem['battle']['card_flow'] = {'card': None, 'stage': 'menu', 'read_kit': True}
    screen = Screen([], None, 'しばらくおまちください', kind='text')
    assert battle_menus.card_menu_open_transition_step(screen, mem) == []
    assert battle_menus.card_menu_open_transition_owned(screen, mem) is True
    assert mem['battle']['card_flow']['battle_frames_without_receipt'] == 1


def test_read_only_kit_menu_open_unknown_transition_frames_count_toward_retry():
    # docich#7321: the hero's defense darkened while this read-only menu was
    # opening. Because read_kit was excluded from the transition owner, the
    # frame clock never advanced and card_flow:menu stayed pending until the
    # game-over screen.
    mem = transition_memory()
    mem['battle']['card_flow'] = {'card': None, 'stage': 'menu', 'read_kit': True}
    state = {'policy': mem}
    frame = Canvas((20, 120, 20)).frame()
    for _ in range(p.CARD_MENU_OPEN_DRAW_WAITS - 1):
        actions, state = decide(frame, state)
        assert actions == []
        assert state['policy']['battle']['card_flow'] is not None
    actions, state = decide(frame, state)
    assert actions == [p.pad('b')]
    flow = state['policy']['battle']['card_flow']
    assert flow['menu_open_retries'] == 1


def test_read_only_kit_menu_open_transition_is_bounded_and_releases_fail_closed():
    mem = transition_memory()
    mem['battle']['card_flow'] = {'card': None, 'stage': 'menu', 'read_kit': True}
    state = {'policy': mem}
    frame = Canvas((20, 120, 20)).frame()
    presses = 0
    for _ in range((p.CARD_MENU_OPEN_RETRIES + 1) * p.CARD_MENU_OPEN_DRAW_WAITS):
        actions, state = decide(frame, state)
        presses += actions == [p.pad('b')]
    assert presses == p.CARD_MENU_OPEN_RETRIES + 1
    assert state['policy']['battle']['card_flow'] is None
    unread = [r for r in state['_records']
              if r['decision'] == 'battle_defense_kit_read_unread']
    assert unread and 'unknown' in unread[-1]['observed_metric']['reason']


def test_menu_open_unreadable_battle_frames_count_toward_spaced_retry():
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    unreadable = Screen([], None, '', kind='battle', battle=Battle(UNKNOWN, None, UNKNOWN, None))
    for _ in range(p.CARD_MENU_OPEN_DRAW_WAITS - 1):
        assert p.battle_step(unreadable, mem) == []
        assert cur['card_flow']['card'] == 'ゼンマイン'
    assert p.battle_step(unreadable, mem) == [p.pad('b')]
    retry = next(r for r in reversed(mem['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['card'] == 'ゼンマイン'
    assert retry['observed_metric']['transition_screen'] == 'battle_unreadable'


def test_menu_open_retry_budget_stays_bounded_across_unknown_frames():
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    state = {'policy': mem}
    frame = Canvas((20, 120, 20)).frame()
    presses = []
    for _ in range((p.CARD_MENU_OPEN_RETRIES + 1) * p.CARD_MENU_OPEN_DRAW_WAITS + 3):
        actions, state = decide(frame, state)
        if actions == [p.pad('b')]:
            presses.append(actions)
    assert len(presses) == p.CARD_MENU_OPEN_RETRIES
    assert cur['card_flow'] is not None


def test_open_unclassified_distinguishes_the_menu_and_list_stages():
    mem = transition_memory()
    cur = mem['battle']
    cur['card_flow']['stage'] = 'menu'
    # 間隔を置いた開放リトライ設計: 各Bの後に描画待ちを挟むため、
    # 打ち切りは (RETRIES + 1) * DRAW_WAITS フレームになる（旧: 連続Bで RETRIES + 1）。
    for _ in range((p.CARD_MENU_OPEN_RETRIES + 1) * p.CARD_MENU_OPEN_DRAW_WAITS):
        p.battle_step(transition_panel(mem), mem)
    record = mem['_records'][-1]
    assert record['decision'] == 'battle_card_open_unclassified'
    assert record['observed_metric']['stage'] == 'menu'
    assert '切り札一覧' not in record['observed_metric']['cause']


def test_announce_retry_unreadable_list_books_unconfirmed_and_downgrades_loss(tmp_path):
    # docich#5620: announce retry 後の unreadable list は開札前失敗ではなく、
    # 選択済み・消費未確認の中断として監査 evidence へ残す。クースカンは
    # egg_drop=0 の plain card なので、この evidence が無ければ high のまま。
    from docich.hanjuku import month_audit as audit
    from test_hanjuku_month_audit import state as audit_state

    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    cur = mem['battle']
    visible = ('クースカン', 'クースカン', 'ゼンマイン')
    assert p.card_list_step(cards(visible), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['クースカン']
    for _ in range(p.CARD_ANNOUNCE_LIMIT + 1):
        assert p.card_list_step(cards(visible), mem) == []
    flow = cur['card_flow']
    assert flow['stage'] == 'list' and flow['announce_retried'] is True
    assert flow['selection_planned'] is False
    assert any(r['decision'] == 'battle_card_announce_retry' for r in mem['_records'])

    for _ in range(3):
        assert p.card_list_step(cards(()), mem) == []
    assert p.card_list_step(cards(()), mem) == [p.pad('b'), p.pad('b')]
    assert cur['card_flow'] is None
    assert cur['cards_unclassified'] == ['クースカン']
    listed = next(r for r in reversed(mem['_records'])
                  if r['decision'] == 'battle_card_list_unclassified')
    assert listed['observed_metric']['selected_interrupted'] is True
    unclassified = next(r for r in reversed(mem['_records'])
                        if r['decision'] == 'battle_card_unclassified')
    assert unclassified['observed_metric']['selected_interrupted'] is True

    # 2枚目は実際の発着順序の代わりに選択済み台帳へ足す。ミックミーは
    # egg_drop=2 で構造的に消費確定不能なので、1枚目の evidence が残れば
    # 残存札すべてを unconfirmed evidence で説明できる。
    cur['cards_selected'].append('ミックミー')
    cur.update(ally_hp=0, enemy_hp=20)
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    result = next(r for r in reversed(mem['_records']) if r['decision'] == 'battle_result')
    assert result['outcome'] == 'loss'
    assert result['observed_metric']['cards_unclassified'] == ['クースカン']

    value = audit_state(5, '5-3', 0)
    audit.observe(tmp_path, audit.capture(value), value, [result], now=1000)
    incident = audit.load_incidents(tmp_path)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    battle = incident['battle_event']
    assert battle['cards_unconfirmed_only'] is True
    assert battle['cards_unclassified'] == ['クースカン']
    assert battle['cards_attempted'] == []
    assert '使用未分類（告知未校正）: [\'クースカン\']' in audit.render(incident)


def test_announce_retry_battle_panel_hp_drop_confirms_before_reselecting():
    # docich#6413: the first クースカン halved バゲット 37 -> 19 while its
    # announce text was unread.  The retry must not keep the consumed card's
    # list open/waiting while melee continues; the next readable battle panel
    # is the use receipt and control returns to the fight.
    mem = memory('クースカン', enemy='バゲット', enemy_hp=37,
                 ally='ブカティーニ', ally_hp=32)
    cur = mem['battle']
    cur['card_flow']['enemy_hp_at_open'] = 37
    cur['card_flow']['enemy_soldiers_at_open'] = 6
    visible = ('クースカン', 'ノリウツール')
    assert p.card_list_step(cards(visible), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['クースカン']
    for _ in range(p.CARD_ANNOUNCE_LIMIT + 1):
        assert p.card_list_step(cards(visible), mem) == []
    flow = cur['card_flow']
    assert flow['stage'] == 'list' and flow['announce_retried'] is True

    cur['enemy_hp'] = 19
    p.battle_step(transition_panel(mem), mem)
    assert cur['card_flow'] is None
    assert cur['cards_used'] == ['クースカン']
    assert cur['card_consumption_complete'] is True
    record = next(r for r in reversed(mem['_records'])
                  if r['decision'] == 'battle_card_effect_confirmed')
    assert record['card'] == 'クースカン'
    assert record['observed_metric'] == {'evidence': 'enemy_hp_drop',
                                          'enemy_hp_at_open': 37,
                                          'enemy_hp': 19}
    assert '戦闘判断へ戻る' in record['reason']


def test_picker_rows_still_delegate_when_the_hp_panel_is_unreadable():
    mem = transition_memory()
    cur = mem['battle']
    screen = picker_panel(mem, 'ゼンマイン')
    screen.battle = Battle(UNKNOWN, None, UNKNOWN, None)
    assert p.battle_step(screen, mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']
    assert cur['card_flow']['stage'] == 'announce'


def test_announce_retry_unreadable_battle_frames_count_toward_open_timeout():
    mem = memory('クースカン', enemy='シュゼット', enemy_hp=90, ally='エシャロット', ally_hp=90,
                 soldiers=(0, 0))
    cur = mem['battle']
    visible = ('クースカン', 'ノリウツール')
    assert p.card_list_step(cards(visible), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['クースカン']
    for _ in range(p.CARD_ANNOUNCE_LIMIT + 1):
        assert p.card_list_step(cards(visible), mem) == []
    flow = cur['card_flow']
    assert flow['stage'] == 'list' and flow['announce_retried'] is True

    unreadable = Screen([], None, '', kind='battle', battle=Battle(UNKNOWN, None, UNKNOWN, None))
    for _ in range(p.CARD_LIST_OPEN_WAITS - 1):
        assert p.battle_step(unreadable, mem) == []
        assert cur['card_flow'] is flow
    assert p.battle_step(unreadable, mem) == []
    assert cur['card_flow'] is None
    assert cur['cards_unclassified'] == ['クースカン']
    record = mem['_records'][-1]
    assert record['decision'] == 'battle_card_unclassified'
    assert record['card'] == 'クースカン'

    actions = p.battle_step(unreadable, mem)
    assert p.pad('a', 3) in actions
    assert cur['power_mash'] is True

    mem['egg_uses'] = {'エシャロット': 4}
    cur['ally_hp'] = 30
    assert p.battle_step(panel(mem, soldiers=(0, 0)), mem) == [p.pad('b')]
    assert cur['command_open_pending']['owner'] == 'survival'


def test_announce_unreadable_battle_frames_release_selection_to_power_mash():
    mem = memory('ノリウツール', enemy='シュゼット', enemy_hp=90, ally='エシャロット', ally_hp=90,
                 soldiers=(0, 0))
    cur = mem['battle']
    assert p.card_list_step(cards(('ノリウツール', 'クースカン')), mem) == [p.pad('a')]
    assert cur['card_flow']['stage'] == 'announce'
    unreadable = Screen([], None, '', kind='battle', battle=Battle(UNKNOWN, None, UNKNOWN, None))

    assert p.battle_step(unreadable, mem) == []
    assert cur['card_flow'] is not None
    assert p.battle_step(unreadable, mem) == []
    assert cur['card_flow'] is None
    assert cur['cards_unclassified'] == ['ノリウツール']
    actions = p.battle_step(unreadable, mem)
    assert p.pad('a', 3) in actions
    assert cur['power_mash'] is True


def test_pre_selection_unreadable_list_does_not_book_cards_unclassified():
    # 対照: 開札前/選択前の flow は従来どおり携行札を消費未確認扱いしない。
    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    cur = mem['battle']
    assert cur['cards_selected'] == []
    for _ in range(3):
        assert p.card_list_step(cards(()), mem) == []
    assert p.card_list_step(cards(()), mem) == [p.pad('b'), p.pad('b')]
    assert cur['card_flow'] is None
    assert cur['cards_selected'] == cur['cards_unclassified'] == []
    assert not mem.get('kit_spent')
    listed = next(r for r in reversed(mem['_records'])
                  if r['decision'] == 'battle_card_list_unclassified')
    assert listed['observed_metric']['selected_interrupted'] is False
    assert not any(r['decision'] == 'battle_card_unclassified' for r in mem['_records'])


def test_announce_retry_list_flow_at_battle_end_books_unconfirmed_and_downgrades_loss(tmp_path):
    # docich#5676: announce retry が stage='list' へ戻した選択済み flow は、
    # 戦闘終了で消えても消費未確認 evidence を残す。
    from docich.hanjuku import month_audit as audit
    from test_hanjuku_month_audit import state as audit_state

    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    cur = mem['battle']
    visible = ('クースカン', 'クースカン', 'ゼンマイン')
    assert p.card_list_step(cards(visible), mem) == [p.pad('a')]
    for _ in range(p.CARD_ANNOUNCE_LIMIT + 1):
        assert p.card_list_step(cards(visible), mem) == []
    flow = cur['card_flow']
    assert flow['stage'] == 'list' and flow['announce_retried'] is True
    assert cur['cards_selected'] == ['クースカン']

    cur.update(ally_hp=0, enemy_hp=20)
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    assert cur['card_flow'] is None
    assert cur['cards_unclassified'] == ['クースカン']
    unclassified = next(r for r in reversed(mem['_records'])
                        if r['decision'] == 'battle_card_unclassified')
    assert unclassified['observed_metric']['selected_interrupted'] is True
    result = next(r for r in reversed(mem['_records']) if r['decision'] == 'battle_result')
    assert result['outcome'] == 'loss'

    value = audit_state(7, '6-5', 0)
    audit.observe(tmp_path, audit.capture(value), value, [result], now=1000)
    incident = audit.load_incidents(tmp_path)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    assert incident['battle_event']['cards_unconfirmed_only'] is True
    assert incident['battle_event']['cards_unclassified'] == ['クースカン']


def test_pre_selection_list_flow_at_battle_end_does_not_book_cards_unclassified():
    # 対照: 開札前/選択前の flow は戦闘終了でも台帳を汚さない。
    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    cur = mem['battle']
    assert cur['card_flow']['stage'] == 'list'
    assert cur['cards_selected'] == []
    cur.update(ally_hp=0, enemy_hp=20)
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    result = next(r for r in reversed(mem['_records']) if r['decision'] == 'battle_result')
    assert result['observed_metric']['cards_selected'] == []
    assert result['observed_metric']['cards_unclassified'] == []
    assert not any(r['decision'] == 'battle_card_unclassified' for r in mem['_records'])


@pytest.mark.parametrize('fixture,target', [
    ('g749-roquefort-control-card-list.png', 'クースカン'),
    ('g684-castora-kooskan-list.png', 'クースカン'),
    ('g692-venus-artemis-kooskan-list.png', 'クースカン'),
])
def test_real_card_list_parses_as_text_with_readable_picker_rows(fixture, target):
    # The in-battle picker is a lower-right box classified as text; its card
    # rows and cursor must stay readable for card_list_step.
    screen = parse(read_png(FIXTURES / fixture))
    assert screen.kind == 'text'
    assert _card_picker_rows(screen) is True
    names = [w for _, _, w in _options(screen) if w in ALL_CARD_NAMES]
    assert target in names
    assert _battle_menu_to(screen, target) is not None


def test_clipped_menu_frames_use_the_card_open_critical_retry(monkeypatch):
    # docich#7237 (g1659 ch8 8-3): 連続攻城のコンポート戦で、キャンディー
    # 8 HP / コンポート 55 HP の開幕ミックミーBが battle_menu_pending の
    # 描画途中へ入り、カード開放の致死早期窓が一度も進まなかった。
    # クリップ表示も housekeeping より先の開放遷移として所有し、同じ
    # bounded retry clock を進める。
    from docich.hanjuku.judgment import battle as rules

    mem = memory('ミックミー', enemy='コンポート', enemy_hp=55,
                 ally='キャンディー', ally_hp=8, soldiers=(0, 6), side='attack')
    mem['chapter'] = 8
    cur = mem['battle']
    now = [100.0]
    monkeypatch.setattr(rules.time, 'monotonic', lambda: now[0])
    rules._begin_card_flow(mem, cur, {'card': 'ミックミー', 'stage': 'menu',
                                      'tactic_id': 'issue7237'},
                           source='test')

    pending = Screen([], None, '', kind='battle_menu_pending')
    assert battle_menus.card_menu_open_transition_owned(pending, mem) is True
    for elapsed in (101.0, 102.0, 102.9):
        now[0] = elapsed
        assert battle_menus.card_menu_open_transition_step(pending, mem) == []
    now[0] = 103.1
    assert battle_menus.card_menu_open_transition_step(pending, mem) == [p.pad('b')]
    retry = next(r for r in reversed(mem['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['card'] == 'ミックミー'
    assert retry['observed_metric']['retry'] == 1
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'
    assert retry['observed_metric']['transition_screen'] == 'battle_menu_pending'
    assert retry['observed_metric']['open_elapsed_s'] >= 3.0


def test_egg_race_open_retries_once_after_the_critical_early_window(monkeypatch):
    # docich#6806 (g1639 ch9 10-10): ポワソン 13 HP / アポロン 74 HP で
    # 開幕ノリウツールのBが開かず、full draw windowの8戦闘フレームを待つ間に
    # 致死圏へ入った。卵なし・敵卵あり/総合戦力劣勢の札開放は、通常の描画待ちより
    # 早い bounded retry を1回だけ許し、その後は従来の間隔へ戻す。
    from docich.hanjuku.judgment import battle as rules

    mem = memory('ノリウツール', enemy='アポロン', enemy_hp=74,
                 ally='ポワソン', ally_hp=13, soldiers=(1, 6), side='attack')
    mem['chapter'] = 9
    cur = mem['battle']
    cur['ally_soldiers'] = 1
    cur['enemy_soldiers'] = 6
    cur['card_soldiers_current'] = True
    now = [100.0]
    monkeypatch.setattr(rules.time, 'monotonic', lambda: now[0])
    rules._begin_card_flow(mem, cur, {'card': 'ノリウツール', 'stage': 'menu',
                                      'tactic_id': 'issue6806'},
                           source='test')
    assert rules._egg_race_pressure(mem, cur) is True
    assert rules._score_pressure(mem, cur) is True

    for elapsed in (101.0, 102.0, 102.9):
        now[0] = elapsed
        assert p.battle_step(panel(mem, soldiers=(1, 6)), mem) == []
    now[0] = 103.1
    assert p.battle_step(panel(mem, soldiers=(1, 6)), mem) == [p.pad('b')]
    retry = next(r for r in reversed(mem['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['card'] == 'ノリウツール'
    assert retry['observed_metric']['retry'] == 1
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'
    assert retry['observed_metric']['open_elapsed_s'] >= 3.0

    now[0] = 104.2
    assert p.battle_step(panel(mem, soldiers=(1, 6)), mem) == []
    assert cur['card_flow']['menu_open_retries'] == 1


def test_higher_hp_pressure_open_keeps_the_full_draw_window(monkeypatch):
    # The early retry is only for a losing low-HP/burst-danger fight.  An
    # egg/score-pressure opening with enough remaining HP still waits for the
    # measured menu draw window because B toggles the command menu.
    from docich.hanjuku.judgment import battle as rules

    mem = memory('ノリウツール', enemy='アポロン', enemy_hp=74,
                 ally='ポワソン', ally_hp=36, soldiers=(6, 6), side='attack')
    mem['chapter'] = 9
    cur = mem['battle']
    cur['ally_soldiers'] = 6
    cur['enemy_soldiers'] = 6
    cur['card_soldiers_current'] = True
    now = [100.0]
    monkeypatch.setattr(rules.time, 'monotonic', lambda: now[0])
    rules._begin_card_flow(mem, cur, {'card': 'ノリウツール', 'stage': 'menu',
                                      'tactic_id': 'issue6806-high-hp'},
                           source='test')
    assert rules._egg_race_pressure(mem, cur) is True
    assert rules._score_pressure(mem, cur) is True

    for elapsed in (101.0, 102.0, 103.1):
        now[0] = elapsed
        assert p.battle_step(panel(mem, soldiers=(6, 6)), mem) == []
    now[0] = 104.0
    for _ in range(4):
        assert p.battle_step(panel(mem, soldiers=(6, 6)), mem) == []
    assert p.battle_step(panel(mem, soldiers=(6, 6)), mem) == [p.pad('b')]
    retry = next(r for r in reversed(mem['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['observed_metric']['evidence'] == 'confirm_wait_expired'


def test_context_mismatch_battle_frames_still_age_the_critical_open(monkeypatch):
    # #6806 の開戦直後は、battle 分類のまま名前/HPの一時不一致や描画途中へ
    # 入ると、従来は combatant mismatch の early return で開放待ちが進まなかった。
    # 未確認の開幕札フローがある限り、その battle 画面も開放途中の所有フレームとして
    # 同じ bounded retry clock を進める。
    from docich.hanjuku_screen import Battle, Screen
    from docich.hanjuku.judgment import battle as rules

    mem = memory('ノリウツール', enemy='アポロン', enemy_hp=74,
                 ally='ポワソン', ally_hp=13, soldiers=(1, 6), side='attack')
    mem['chapter'] = 9
    cur = mem['battle']
    cur['ally_soldiers'] = 1
    cur['enemy_soldiers'] = 6
    cur['card_soldiers_current'] = True
    now = [100.0]
    monkeypatch.setattr(rules.time, 'monotonic', lambda: now[0])
    rules._begin_card_flow(mem, cur, {'card': 'ノリウツール', 'stage': 'menu',
                                      'tactic_id': 'issue6806-mismatch'},
                           source='test')

    def mismatched():
        return Screen([], None, '', kind='battle',
                      battle=Battle('アポロン', 74, 'ブラウニー', 13),
                      field_soldiers=(1, 6))

    for elapsed in (101.0, 102.0, 102.9):
        now[0] = elapsed
        assert p.battle_step(mismatched(), mem) == []
    now[0] = 103.1
    assert p.battle_step(mismatched(), mem) == [p.pad('b')]
    retry = next(r for r in reversed(mem['_records'])
                 if r['decision'] == 'battle_card_menu_open_retry')
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'
    assert retry['observed_metric']['transition_screen'] == 'battle_context_mismatch'


@pytest.mark.parametrize('retries', [1, 2])
def test_critical_early_window_applies_only_before_the_first_retry(monkeypatch, retries):
    # Devin Review on #6807: 3秒窓は最初の開放B専用。通常再送のあとに
    # 低HPへ落ちても、次の再送・最終確認を3秒へ短縮しない。再送後は
    # B toggle対策の8戦闘フレーム間隔を守る。
    from docich.hanjuku.judgment import battle as rules

    mem = memory('ノリウツール', enemy='アポロン', enemy_hp=74,
                 ally='ポワソン', ally_hp=19, soldiers=(1, 6), side='attack')
    mem['chapter'] = 9
    cur = mem['battle']
    cur['ally_soldiers'] = 1
    cur['enemy_soldiers'] = 6
    cur['card_soldiers_current'] = True
    now = [100.0]
    monkeypatch.setattr(rules.time, 'monotonic', lambda: now[0])
    rules._begin_card_flow(mem, cur, {'card': 'ノリウツール', 'stage': 'menu',
                                      'tactic_id': 'issue6807-review'},
                           source='test')
    flow = cur['card_flow']
    flow['menu_open_retries'] = retries
    flow['menu_open_last_b_frame'] = 8
    flow['battle_frames_without_receipt'] = 11

    now[0] = 103.1
    assert p.battle_step(panel(mem, soldiers=(1, 6)), mem) == []
    assert cur.get('card_flow') is flow
    assert flow['menu_open_retries'] == retries


def test_confirmed_duplicate_card_uses_keep_copy_multiplicity():
    # docich#6806 occurrence 85fa1f3e: one sortie can carry several identical
    # イッテツーン.  cards_used is the audit's consumption multiset, so two
    # independently confirmed uses of the same name are two copies, not one
    # deduplicated card name.
    from docich.hanjuku.judgment import battle as rules

    mem = memory('イッテツーン', soldiers=(0, 0))
    cur = mem['battle']
    for _ in range(2):
        flow = {'card': 'イッテツーン', 'stage': 'announce', 'selection_planned': True}
        cur['card_flow'] = flow
        assert rules._confirm_card_effect(
            mem, cur, flow, observed={'evidence': 'damage_text'},
            expected='切り札効果のダメージ表示', reason='test confirmation') is True
    assert cur['cards_used'] == ['イッテツーン', 'イッテツーン']


def test_empty_card_list_reconciles_duplicate_unconfirmed_uses(tmp_path):
    # 85fa1f3e reproduction: three carried copies, four selection actions with
    # one bounded retry, three unconfirmed episodes and one already-confirmed
    # copy.  The later explicit empty list proves every selected copy is gone;
    # it must reconcile the unresolved copies instead of reporting two left.
    from docich.hanjuku import month_audit as audit
    from test_hanjuku_month_audit import state as audit_state

    card = 'イッテツーン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur.update(cards_selected=[card] * 4,
               cards_retry_selected=[card],
               cards_spend_retry=[card],
               cards_spend_attempts={card: 1},
               cards_unclassified=[card] * 3,
               cards_used=[card])
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')

    assert cur['cards_used'] == [card] * 3
    assert cur['cards_unclassified'] == []
    assert cur['card_consumption_complete'] is True
    reconcile = next(r for r in mem['_records']
                     if r['decision'] == 'battle_card_empty_reconcile')
    assert reconcile['observed_metric']['confirmed_copies'] == {card: 3}

    cur.update(ally_hp=0, enemy_hp=14)
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    result = next(r for r in reversed(mem['_records']) if r['decision'] == 'battle_result')
    assert result['observed_metric']['cards_used'] == [card] * 3

    value = audit_state(9, '10-10', 0)
    audit.observe(tmp_path, audit.capture(value), value, [result], now=1000)
    assert audit.load_incidents(tmp_path) == []


def test_empty_reconcile_survives_the_interrupted_survival_flow_release():
    # The empty row is first seen by the survival-list owner.  Releasing that
    # owner must not recreate an unconfirmed copy it just reconciled merely
    # because the same card name had selected entries earlier in the battle.
    card = 'イッテツーン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur.update(cards_selected=[card] * 4,
               cards_retry_selected=[card],
               cards_spend_retry=[card],
               cards_spend_attempts={card: 1},
               cards_unclassified=[card] * 3,
               cards_used=[card],
               card_flow={'card': card, 'stage': 'list', 'survival': True})
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    battle_menus._release_interrupted_card_flow(mem, cur, 'test release')
    assert cur['cards_used'] == [card] * 3
    assert cur['cards_unclassified'] == []
    assert cur['card_flow'] is None
    assert not any(row.get('event') == 'use_unclassified'
                   for row in cur.get('card_flow_history') or [])


def test_pending_hp_confirmation_reclassifies_the_unconfirmed_copy():
    # card_pending_confirm is created by the exact unclassified episode it
    # later confirms.  Once the post-menu battle panel confirms that episode,
    # the copy is used rather than simultaneously used and unconfirmed.
    card = 'クースカン'
    mem = memory(card, enemy='バゲット', enemy_hp=19, ally='ブカティーニ', ally_hp=32)
    cur = mem['battle']
    cur.update(cards_selected=[card], cards_unclassified=[card],
               card_pending_confirm={'card': card, 'hp': 37, 'tick': 12},
               card_flow=None)
    mem['tick'] = 13
    p.battle_step(transition_panel(mem), mem)
    assert cur['cards_used'] == [card]
    assert cur['cards_unclassified'] == []
    assert cur['card_consumption_complete'] is True


def test_empty_reconcile_books_a_previously_unsettled_selected_copy():
    # Empty-list evidence can arrive while the selecting flow is still open.
    # That copy has no unclassified/confirmed booking yet; reconciling it as
    # used must still spend the sortie kit for any continuous next battle.
    card = 'イッテツーン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    cur.update(cards_selected=[card], cards_unclassified=[], cards_used=[],
               card_flow={'card': card, 'stage': 'list', 'survival': True})
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]


def test_empty_reconcile_does_not_collapse_copies_from_a_pending_legacy_retry():
    # cards_spend_attempts is incremented before the retry input.  Live
    # reconciliation may collapse only the exact re-selection receipt;
    # otherwise one still-unselected copy would be confirmed prematurely.
    card = 'イッテツーン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur.update(cards_selected=[card, card], cards_retry_selected=[],
               cards_spend_attempts={card: 1}, cards_unclassified=[], cards_used=[])
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card, card]


def test_empty_reconcile_books_an_unbooked_unconfirmed_copy():
    # The survival list can record an unchanged-count selection as
    # unclassified without spending the sortie kit.  If the later explicit
    # empty list proves that copy is gone, reconciliation must spend it then.
    card = 'イッテツーン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    cur.update(cards_selected=[card], cards_unclassified=[card],
               cards_unbooked_unclassified=[card], cards_used=[])
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]
    assert cur['cards_unbooked_unclassified'] == []


def test_empty_list_during_announce_closes_the_flow_without_double_counting():
    # PR6808 review: once the explicit empty list is the receipt, the same
    # announce wait must not stay alive to book the same copy again later.
    card = 'ゼンマイン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    assert p.card_list_step(cards([card]), mem) == [p.pad('a')]
    first = Screen([], None, 'なにももってない', kind='text')
    first.frame_sha256 = 'empty-1'
    assert p.card_list_step(first, mem) == [p.pad('b')]
    assert cur['card_flow'] is None
    assert cur['card_consumption_complete'] is True
    second = Screen([], None, 'なにももってない', kind='text')
    second.frame_sha256 = 'empty-2'
    p.card_list_step(second, mem)
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]


def test_retry_reselection_after_a_stable_count_drop_is_the_next_copy():
    # Two identical rows were visible at the first selection.  When the
    # reopened list stably has only one row, the first copy is already gone;
    # selecting that row is the next physical copy, not a same-copy retry.
    card = 'ゼンマイン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    cur.update(cards_selected=[card], cards_retry_selected=[],
               cards_spend_attempts={card: 1}, cards_used=[], cards_unclassified=[])
    cur['card_flow'] = {'card': card, 'stage': 'list', 'selection_planned': False,
                        'announce_retried': True, 'announce_retry_card': card,
                        'names_at_select': [card, card], 'tactic_id': 'test-card'}
    first = cards([card])
    first.frame_sha256 = 'retry-list-1'
    assert p.card_list_step(first, mem) == []
    second = cards([card])
    second.frame_sha256 = 'retry-list-2'
    assert p.card_list_step(second, mem) == [p.pad('a')]
    assert cur['cards_selected'] == [card, card]
    assert cur['cards_retry_selected'] == []
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]
    empty = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, empty, 'test_empty_reconcile')
    assert cur['cards_used'] == [card, card]
    assert mem['kit_spent']['A:1:M1'] == [card, card]


def test_missing_after_selection_is_reconciled_by_the_later_empty_list():
    # A row that disappeared only after its selection is consumption evidence,
    # not a never-carried card.  The terminal empty list must still reconcile it.
    card = 'ゼンマイン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    cur.update(cards_selected=[card], cards_missing=[card],
               cards_missing_after_selection=[card], cards_used=[],
               cards_unclassified=[])
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]


def test_empty_reconcile_cancels_the_pending_hp_confirmation_for_that_copy():
    card = 'クースカン'
    mem = memory(card, enemy='バゲット', enemy_hp=37, ally='ブカティーニ', ally_hp=32)
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    cur.update(cards_selected=[card], cards_unclassified=[card],
               card_pending_confirm={'card': card, 'hp': 37, 'tick': 12},
               card_flow=None)
    mem['kit_spent'] = {'A:1:M1': [card]}
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card]
    assert cur.get('card_pending_confirm') is None
    cur['enemy_hp'] = 19
    mem['tick'] = 13
    p.battle_step(transition_panel(mem), mem)
    assert cur['cards_used'] == [card]
    assert mem['kit_spent']['A:1:M1'] == [card]


def test_retry_reselection_without_a_count_drop_stays_a_same_copy_retry():
    card = 'ゼンマイン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur.update(cards_selected=[card], cards_retry_selected=[],
               cards_spend_attempts={card: 1}, cards_used=[], cards_unclassified=[])
    cur['card_flow'] = {'card': card, 'stage': 'list', 'selection_planned': False,
                        'announce_retried': True, 'announce_retry_card': card,
                        'names_at_select': [card, card], 'tactic_id': 'test-card'}
    assert p.card_list_step(cards([card, card]), mem) == [p.pad('a')]
    assert cur['cards_retry_selected'] == [card]


def test_missing_row_after_a_selection_is_marked_as_post_selection_evidence():
    mem = memory('ゼンマイン', soldiers=(0, 0))
    cur = mem['battle']
    cur.update(cards_selected=['ゼンマイン'])
    cur['card_flow'] = {'card': 'ゼンマイン', 'stage': 'list', 'selection_planned': False,
                        'announce_retried': True, 'announce_retry_card': 'ゼンマイン',
                        'names_at_select': ['ゼンマイン'], 'tactic_id': 'test-card',
                        'list_observations': 4, 'missing_list_names': ['イッテツーン']}
    assert p.card_list_step(cards(['イッテツーン']), mem) == [p.pad('b'), p.pad('b')]
    assert cur['cards_missing'] == ['ゼンマイン']
    assert cur['cards_missing_after_selection'] == ['ゼンマイン']


def test_empty_reconcile_clears_overlapping_unconfirmed_evidence_without_rebooking():
    card = 'ゼンマイン'
    mem = memory(card, soldiers=(0, 0))
    cur = mem['battle']
    cur['step'] = 'A:1:M1'
    mem['kit_spent'] = {'A:1:M1': [card]}
    cur.update(cards_selected=[card], cards_used=[card], cards_unclassified=[card])
    screen = Screen([], None, 'なにももってない', kind='text')
    battle_menus._mark_cards_empty(mem, cur, screen, 'test_empty_reconcile')
    assert cur['cards_used'] == [card]
    assert cur['cards_unclassified'] == []
    assert mem['kit_spent']['A:1:M1'] == [card]
