"""A greyed egg row in a boss fight marks the general as unable to summon.

g1163 chapter 6 2026-11-09 13:36: ヘーゼル entered ハードロボ (152 HP), the egg
row read as unavailable, the fight dealt no damage, and the same general was
queued for the next wave.
"""
from types import SimpleNamespace

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import battle_menus as B
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import EggRow
from test_hanjuku_survival import menu

BOSS = chart.boss_castle(6)


def screen(text='たまごをつかうきりふだたいきゃく', kind='egg_battle_menu', egg_rows=None):
    value = Screen([], None, text, kind=kind)
    if egg_rows is not None:
        value.egg_rows = list(egg_rows)
    return value


def memory(castle=BOSS, general='ヘーゼル', uses=None, chapter=6):
    mem = {'chapter': chapter, 'tick': 100, '_records': [],
           'attack': {'general': general, 'castle': castle, 'side': 'attack', 'step': 'A:x:M1'},
           'battle': {'ally': general, 'enemy': 'ハードロボ', 'step': 'A:x:M1',
                      'castle': castle, 'side': 'attack'},
           'sorties': {'A:x:M1': {'general': general, 'target': castle,
                                  'status': 'arrived', 'tick': 90}}}
    if uses is not None:
        mem['egg_uses'] = {general: uses}
    return mem


def test_a_boss_entry_with_a_grey_egg_row_is_logged_but_not_benched():
    """g1163 2026-11-09 14:55: ペコリーノ's grey row still took 152 -> 70."""
    mem = memory()
    B.egg_battle_step(screen(text='こうげき'), mem)
    assert not (mem.get('egg_uses') or {})
    assert any(r['decision'] == 'egg_row_unavailable' for r in mem['_records'])
    assert not any(r['decision'] == 'egg_unusable_recorded' for r in mem['_records'])


def test_the_grey_egg_row_carries_the_battle_step():
    mem = memory()
    mem['battle']['step'] = 'A:x:M-battle'
    mem['plan'] = {'active': 'A:x:M-active'}
    B.egg_battle_step(screen(text='こうげき'), mem)
    rows = [r for r in mem['_records'] if r['decision'] == 'egg_row_unavailable']
    assert len(rows) == 1
    assert rows[0]['chart_step'] == 'A:x:M-battle'


def test_a_normal_castle_battle_never_logs_it():
    mem = memory(castle='セレーネ')
    B.egg_battle_step(screen(text='こうげき'), mem)
    assert not any(r['decision'] == 'egg_row_unavailable' for r in mem['_records'])

def test_a_carried_card_is_opened_before_attacking_a_summon(monkeypatch):
    # Owner 2026-11-22: enemy summon + our general used こうげき while a
    # carried card was still in planned_cards; the card menu was usable.
    mem = memory()
    mem['battle']['planned_cards'] = ['エンジェリン']
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 176))
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    acts = B.egg_battle_step(screen(text='こうげききりふだたいきゃく'), mem)
    assert acts == [B.pad('a')]
    assert mem['battle']['card_flow']['card'] == 'エンジェリン'
    assert any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])

def test_the_summon_card_row_is_revealed_by_scrolling_down():
    # Owner 2026-11-22: in a summon fight きりふだ sits below たまごをつかう;
    # the command box must scroll down before the card can be opened.
    mem = memory(uses=0)
    mem['battle']['planned_cards'] = ['エンジェリン']
    acts = B.egg_battle_step(screen(text='たまごをつかうおくのて'), mem)
    assert acts == [B.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    assert any(r['decision'] == 'battle_summon_card_scroll' for r in mem['_records'])


def test_a_missing_egg_row_reveals_then_opens_the_carried_card(monkeypatch):
    # Owner 2026-11-25: ボス戦や敵召喚獣戦で卵が使えず切り札を持っている場合、
    # 切り札を使う。A greyed/spent egg row drops out of the white OCR, so the
    # egg row is absent while the count is unknown (no measured zero). The old
    # gate needed the row or a measured zero and attacked with the card in
    # hand (card_miss #5259/#5322/#5331/#5352/#5362/#5373/#5381/#5398).
    mem = memory()  # no egg_uses: the count is unknown, not zero
    mem['battle']['planned_cards'] = ['エンジェリン']
    assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    assert any(r['decision'] == 'battle_summon_card_scroll' for r in mem['_records'])

    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == [B.pad('a')]
    assert mem['battle']['card_flow']['card'] == 'エンジェリン'
    # The next card in the same fight gets its own bounded look at the box.
    assert mem['battle']['summon_card_scroll'] == 0
    assert any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_a_message_panel_does_not_spend_the_card_scroll_budget():
    # A message inside the summon keeps the egg-battle latch and can mention
    # こうげき; it must not burn the bounded scroll before the real box draws.
    mem = memory()
    mem['battle']['planned_cards'] = ['エンジェリン']
    B.egg_battle_step(Screen([], None, 'てきのこうげき', kind='text'), mem)
    assert not mem['battle'].get('summon_card_scroll')
    assert not any(r['decision'] == 'battle_summon_card_scroll' for r in mem['_records'])


def test_an_exhausted_card_scroll_re_arms_after_a_gap():
    # card_miss #5600: the bounded reveal ran its three downs and the row
    # never read -- one eaten press or a half-drawn frame is not proof the
    # row is absent, so a carried card earns another bounded look.
    mem = memory()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_scroll=3,
                         summon_card_exhausted_tick=0)
    acts = B.egg_battle_step(screen(text='こうげきもうこうげき'), mem)
    assert acts == [B.pad('up')]
    assert mem['battle']['summon_card_scroll'] == 0
    assert mem['battle']['summon_card_recenter'] == B.SUMMON_CARD_SCROLL_LIMIT - 1
    assert mem['battle']['summon_card_rearms'] == 1
    assert any(r['decision'] == 'battle_summon_card_rearm' for r in mem['_records'])
    assert any(r['decision'] == 'battle_summon_card_recenter' for r in mem['_records'])


def test_a_fresh_scroll_exhaustion_holds_the_attack_for_the_rearm_grace(monkeypatch):
    # docich#5632: the first exhaustion only arms the re-arm gap, and the egg
    # battle menu is a command wait -- so こうげき must not be confirmed while
    # a re-arm can still recover the row.  Holding also keeps the same
    # observation from filing card_miss (the old spec did both at once).
    mem = memory()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_scroll=3)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    acts = B.egg_battle_step(screen(text='こうげきもうこうげき'), mem)
    assert acts == []
    assert mem['battle']['summon_card_exhausted_tick'] == 100
    assert not mem['battle'].get('summon_card_rearms')
    assert mem['battle']['summon_card_scroll_out'] is True
    exhausted = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_exhausted']
    assert len(exhausted) == 1
    assert exhausted[0]['observed_metric']['rearm_pending'] is True
    assert not any(r['decision'] == 'battle_egg_general_attack' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_summon_card_reveal_failed' for r in mem['_records'])

    # The grace is a wait, not a spent budget: once the gap elapses the re-arm
    # re-opens the bounded scroll instead of attacking.
    mem['tick'] = 100 + B.SUMMON_CARD_REARM_TICKS
    assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad('up')]
    assert mem['battle']['summon_card_scroll'] == 0
    assert mem['battle']['summon_card_recenter'] == B.SUMMON_CARD_SCROLL_LIMIT - 1
    assert mem['battle']['summon_card_rearms'] == 1
    assert not mem['battle'].get('summon_card_scroll_out')
    assert any(r['decision'] == 'battle_summon_card_rearm' for r in mem['_records'])
    assert any(r['decision'] == 'battle_summon_card_recenter' for r in mem['_records'])
    for key in ('up', 'up', 'down'):
        assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad(key)]
    assert mem['battle']['summon_card_scroll'] == 1
    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])


def test_the_cursor_on_a_summon_card_row_opens_before_the_ch12_attack_scroll():
    # docich#6649 measured geometry: after the third down the middle page has
    # もうこうげき at y176, a grey egg row at y192, and きりふだ at y208 with
    # the cursor already on y208.  The generic ch12 attack-scroll used to own
    # this frame first and moved up onto the grey row instead of opening it.
    rows = [TextLine(176, ((176, 'もうこうげき'),)),
            TextLine(208, ((176, 'きりふだ'),))]
    sc = Screen(rows, None, 'もうこうげききりふだ', kind='egg_battle_menu',
                menu_rows=rows, menu_cursor=208,
                egg_rows=[EggRow('ヘーゼル', 50, 'ally', 80),
                          EggRow('とうめいにんげん', 100, 'enemy', 80)])
    mem = memory()
    mem['chapter'] = 12
    battle = mem['battle']
    battle.update(side='attack', planned_cards=['フットバース'],
                  cards_selected=[], cards_used=[], cards_unclassified=[],
                  enemy_summon_observed=True, summon_egg_unavailable=True)

    assert B.egg_battle_step(sc, mem) == [B.pad('a')]
    assert battle['card_flow']['card'] == 'フットバース'
    assert not battle.get('human_command_scroll')
    opened = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_open']
    assert len(opened) == 1
    assert opened[0]['card'] == 'フットバース'
    assert not any(r['decision'] == 'battle_menu_scroll_up' for r in mem['_records'])


def test_a_card_rearm_grants_a_fresh_bounded_row_read(monkeypatch):
    # docich#6649: the first row-unread verdict happened before the bounded
    # reveal was re-armed.  That old verdict must not make the newly revealed
    # row fall straight through to こうげき; it gets one fresh bounded read.
    mem = memory()
    battle = mem['battle']
    battle.update(planned_cards=['エンジェリン'], summon_card_scroll=3,
                  summon_card_exhausted_tick=0, summon_card_row_unread=True)

    assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad('up')]
    assert battle['summon_card_rearms'] == 1
    assert 'summon_card_row_unread' not in battle
    assert 'summon_card_row_unread_stall' not in battle

    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: None)
    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == []
    assert battle['summon_card_row_unread_stall']['observations'] == 1
    assert not battle.get('summon_card_row_unread')
    assert not any(r['decision'] == 'battle_egg_general_attack' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_egg_attack_unread_cursor' for r in mem['_records'])


def test_the_card_rearm_stops_at_its_limit(monkeypatch):
    # docich#5632: once every re-arm is spent the attack fallback is a reveal
    # failure, not a skipped card -- the durable evidence is
    # battle_summon_card_reveal_failed and no card_miss is filed.
    mem = memory()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_scroll=3,
                         summon_card_rearms=B.SUMMON_CARD_REARM_LIMIT,
                         summon_card_exhausted_tick=0)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    acts = B.egg_battle_step(screen(text='こうげきもうこうげき'), mem)
    assert acts == [B.pad('a')]
    assert not any(r['decision'] == 'battle_summon_card_rearm' for r in mem['_records'])
    assert mem['battle']['summon_card_reveal_failed'] is True
    failed = [r for r in mem['_records']
              if r['decision'] == 'battle_summon_card_reveal_failed']
    assert len(failed) == 1
    assert failed[0]['card'] == 'エンジェリン'
    assert failed[0]['observed_metric']['rearms'] == B.SUMMON_CARD_REARM_LIMIT
    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])


def test_an_opened_card_resets_the_scroll_and_rearm_budget(monkeypatch):
    mem = memory()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_scroll=2,
                         summon_card_rearms=2, summon_card_exhausted_tick=50)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == [B.pad('a')]
    battle = mem['battle']
    assert battle['summon_card_scroll'] == 0
    assert battle['summon_card_rearms'] == 0
    assert 'summon_card_exhausted_tick' not in battle
    assert any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_an_unread_visible_card_row_holds_then_releases_without_card_miss(monkeypatch):
    mem = memory()
    battle = mem['battle']
    battle.update(planned_cards=['エンジェリン'])
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch',
                        lambda s, label, target: None if label == 'きりふだ' else 'here')

    for expected in range(1, B.SUMMON_CARD_ROW_UNREAD_LIMIT):
        assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == []
        assert battle['summon_card_row_unread_stall']['observations'] == expected
        assert not any(r['decision'] == 'battle_egg_general_attack' for r in mem['_records'])
        assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])

    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == [B.pad('a')]
    assert battle['summon_card_row_unread'] is True
    assert 'summon_card_row_unread_stall' not in battle
    assert battle['card_flow'] is None
    assert (battle.get('cards_unclassified') or []) == []
    assert not mem.get('kit_spent')
    unread = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_row_unread']
    assert len(unread) == 1
    assert unread[0]['card'] == 'エンジェリン'
    assert unread[0]['observed_metric']['observations'] == B.SUMMON_CARD_ROW_UNREAD_LIMIT
    opened = [r for r in mem['_records'] if r['decision'] == 'battle_card_open_unclassified']
    assert len(opened) == 1
    assert opened[0]['card'] == 'エンジェリン'
    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])
    assert not battle.get('boss_card_missed_noted')

    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == [B.pad('a')]
    assert len([r for r in mem['_records']
                if r['decision'] == 'battle_summon_card_row_unread']) == 1
    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])


def test_a_resolved_card_row_walk_clears_the_unread_latch(monkeypatch):
    mem = memory()
    battle = mem['battle']
    battle.update(planned_cards=['エンジェリン'], summon_card_row_unread=True)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    assert B.egg_battle_step(screen(text='こうげききりふだ'), mem) == [B.pad('a')]
    assert battle['card_flow']['card'] == 'エンジェリン'
    assert 'summon_card_row_unread' not in battle
    assert 'summon_card_row_unread_stall' not in battle
    assert any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_the_missed_card_record_carries_the_battle_identity(monkeypatch):
    # #5398 was filed as 戦闘: 不明 / 城: 不明 / 画面: None because the emit
    # omitted the battle identity the month audit projects.  An unrecognized
    # parked flow keeps the reopen gate closed here, so the emitter can still
    # be checked without exercising the bounded row-unread hold.
    mem = memory()
    mem['battle'].update(planned_cards=['ノリウツール'],
                         card_flow={'card': None, 'stage': 'unknown'})
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 176))
    monkeypatch.setattr(B, '_menu_move_batch',
                        lambda s, label, target: 'here' if label == 'こうげき' else None)
    B.egg_battle_step(screen(text='こうげききりふだ'), mem)
    row = [r for r in mem['_records'] if r['decision'] == 'battle_boss_card_missed'][-1]
    assert row['ally'] == 'ヘーゼル' and row['enemy'] == 'ハードロボ'
    assert row['castle'] == BOSS and row['side'] == 'attack'
    assert row['screen_kind'] == 'egg_battle_menu'
    metric = row['observed_metric']
    assert metric['rearms'] == 0
    assert metric['summon_card_scroll_out'] is False
    assert metric['summon_card_exhausted_tick'] is None


def test_a_post_exhaustion_attack_with_a_visible_row_still_files_card_miss(monkeypatch):
    # docich#5632: a first reveal exhaustion leaves summon_card_scroll_out.
    # If an unrecognized flow keeps the reopen path closed and the turn still
    # confirms こうげき, card_miss stays; the metric lets the audit tell it
    # from a mid-re-arm wait and a final reveal failure.
    mem = memory()
    mem['battle'].update(planned_cards=['ノリウツール'], summon_card_scroll=3,
                         summon_card_scroll_out=True,
                         summon_card_exhausted_tick=0,
                         card_flow={'card': None, 'stage': 'unknown'})
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 176))
    monkeypatch.setattr(B, '_menu_move_batch',
                        lambda s, label, target: 'here' if label == 'こうげき' else None)
    B.egg_battle_step(screen(text='こうげききりふだ'), mem)
    row = [r for r in mem['_records'] if r['decision'] == 'battle_boss_card_missed'][-1]
    assert row['card'] == 'ノリウツール'
    metric = row['observed_metric']
    assert metric['scrolls'] == 3
    assert metric['rearms'] == 0
    assert metric['summon_card_scroll_out'] is True
    assert metric['summon_card_exhausted_tick'] == 0
    assert not any(r['decision'] == 'battle_summon_card_reveal_failed'
                   for r in mem['_records'])

def test_interrupted_opening_card_flow_resumes_the_exact_carried_card(monkeypatch):
    # A chart card was planned in the normal battle menu, but the enemy's
    # summon dialogue replaced that menu before the card list opened.
    mem = memory(uses=0)
    battle = mem['battle']
    battle.update({
        'planned_cards': ['ミックミー', 'ノリウツール'],
        'cards_selected': ['ミックミー'],
        'cards_used': ['ミックミー'],
        'card_flow': {'card': 'ノリウツール', 'stage': 'menu',
                      'tactic_id': 'opening:2'},
    })

    # The spent egg row is grey and omitted from OCR.  The carried card row
    # remains below the visible box, so the summon handler must scroll.
    assert B.egg_battle_step(screen(text='こうげき'), mem) == [B.pad('down')]
    assert battle.get('card_flow') is None
    assert battle['summon_card_resume']['card'] == 'ノリウツール'
    assert not any(r['decision'] == 'battle_egg_general_attack' for r in mem['_records'])

    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 207))
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')
    assert B.egg_battle_step(screen(text='こうげききりふだたいきゃく'), mem) == [B.pad('a')]

    flow = battle['card_flow']
    assert flow['card'] == 'ノリウツール'
    assert flow['stage'] == 'list'
    assert 'force_boss_card' not in flow  # the ordinary damage gate still applies
    opened = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_open'][-1]
    assert opened['observed_metric']['resumed_pending_flow'] is True
    assert opened['observed_metric']['resumed_tactic_id'] == 'opening:2'


def test_selected_interrupted_card_flow_is_booked_instead_of_reopened():
    # docich#5676: announce retry で selection_planned=False に戻った flow は、
    # 召喚画面への置換で未選択の意図へ巻き戻さず、消費未確認として解放する。
    mem = memory(uses=0)
    battle = mem['battle']
    battle.update({
        'planned_cards': ['ノリウツール'],
        'cards_selected': ['ノリウツール'],
        'cards_used': [],
        'cards_unclassified': [],
        'card_flow': {'card': 'ノリウツール', 'stage': 'list',
                      'selection_planned': False, 'announce_retried': True,
                      'tactic_id': 'opening:1'},
    })

    B.egg_battle_step(screen(text='こうげき'), mem)

    assert battle['card_flow'] is None
    assert battle['cards_unclassified'] == ['ノリウツール']
    assert 'summon_card_resume' not in battle
    unclassified = [r for r in mem['_records']
                    if r['decision'] == 'battle_card_unclassified'][-1]
    assert unclassified['card'] == 'ノリウツール'
    assert unclassified['observed_metric']['selected_interrupted'] is True
    assert not any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_selected_or_announcement_card_flow_is_not_reopened():
    mem = memory(uses=0)
    battle = mem['battle']
    battle.update({
        'planned_cards': ['ノリウツール'],
        'cards_selected': ['ノリウツール'],
        'card_flow': {'card': 'ノリウツール', 'stage': 'announce',
                      'selection_planned': True},
    })
    B.egg_battle_step(screen(text='こうげききりふだたいきゃく'), mem)
    assert battle['card_flow']['stage'] == 'announce'
    assert not any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_an_interrupted_defense_kit_read_is_closed_before_reveal():
    # A read-only kit probe cannot advance on the summon menu either.  Its
    # pre-summon purpose is already gone, so close it fail-closed and let the
    # real carried card reveal instead of attacking past it.
    mem = memory()
    battle = mem['battle']
    battle.update(planned_cards=['エンジェリン'],
                  card_flow={'card': None, 'stage': 'menu', 'read_kit': True})
    assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad('down')]
    assert battle['card_flow'] is None
    assert battle['defense_egg_kit_read']['read_done'] is True
    assert any(r['decision'] == 'battle_defense_kit_read_unread' for r in mem['_records'])
    assert any(r['decision'] == 'battle_summon_card_scroll' for r in mem['_records'])


def test_a_frozen_announce_flow_holds_attack_then_reconciles_the_same_card(monkeypatch):
    # docich#5612/#6602: after one summon-menu card open, a selected-but-
    # unconfirmed card flow can be left frozen when the card list is replaced.
    # The first frozen selection is not terminal evidence either way: reopen
    # the same card once and let the real list settle consumed-vs-still-held.
    mem = memory()
    battle = mem['battle']
    battle.update({
        'planned_cards': ['ミックミー', 'ノリウツール'],
        'cards_selected': ['ミックミー'],
        'summon_card_scroll': 0,
        'summon_card_opens': 1,
        'card_flow': {'card': 'ミックミー', 'stage': 'announce',
                      'selection_planned': True},
    })
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    for _ in range(B.SUMMON_CARD_FLOW_STALL_LIMIT - 1):
        assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == []
        assert battle['card_flow']['stage'] == 'announce'
        assert not any(r['decision'] == 'battle_egg_general_attack'
                       for r in mem['_records'])
        assert not any(r['decision'] == 'battle_boss_card_missed'
                       for r in mem['_records'])

    assert B.egg_battle_step(screen(text='こうげきもうこうげき'), mem) == [B.pad('down')]
    assert battle['card_flow'] is None
    assert battle.get('cards_unclassified', []) == []
    assert battle['summon_card_resume']['card'] == 'ミックミー'
    assert battle['summon_card_resume']['selected_interrupted'] is True
    assert battle['cards_spend_attempts'] == {'ミックミー': 1}
    assert not battle.get('summon_card_flow_stall')
    assert any(r['decision'] == 'battle_summon_card_reconcile'
               and r.get('card') == 'ミックミー' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_card_unclassified'
                   and r.get('card') == 'ミックミー' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_boss_card_missed'
                   for r in mem['_records'])

    assert B.egg_battle_step(screen(text='こうげききりふだたいきゃく'), mem) == [B.pad('a')]
    assert battle['card_flow']['card'] == 'ミックミー'
    assert battle['card_flow']['summon_reconcile'] is True
    assert battle['card_flow']['announce_retried'] is True
    assert battle['summon_card_opens'] == 1
    assert any(r['decision'] == 'battle_summon_card_open' for r in mem['_records'])


def test_summon_reconcile_uses_the_original_count_drop_before_the_next_copy(monkeypatch):
    # docich#6994: ジェラート carried three ファバード.  The first summon-menu
    # selection was interrupted, and the reopened list had only two rows.  The
    # reconcile flow must keep the original list snapshot: the count drop proves
    # the first physical copy was spent, so the reopened row is the next copy.
    card = 'ファバード'
    mem = memory(general='ジェラート')
    battle = mem['battle']
    battle.update({
        'planned_cards': [card, card, card],
        'cards_selected': [card],
        'cards_used': [],
        'cards_retry_selected': [],
        'cards_unclassified': [],
        'card_evidence_version': 1,
        'summon_card_scroll': 0,
        'summon_card_opens': 1,
        'card_flow': {'card': card, 'stage': 'announce',
                      'selection_planned': True,
                      'names_at_select': [card, card, card]},
    })
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    for _ in range(B.SUMMON_CARD_FLOW_STALL_LIMIT):
        B.egg_battle_step(screen(text='こうげきもうこうげき'), mem)
    assert battle['summon_card_resume']['card'] == card
    assert battle['summon_card_resume']['names_at_select'] == [card, card, card]
    assert battle['summon_card_resume']['announce_retry_card'] == card

    assert B.egg_battle_step(screen(text='こうげききりふだたいきゃく'), mem) == [B.pad('a')]
    flow = battle['card_flow']
    assert flow['summon_reconcile'] is True
    assert flow['names_at_select'] == [card, card, card]
    assert flow['announce_retry_card'] == card

    first = menu((card, card), selected=0, kind='text')
    first.frame_sha256 = 'reopened-list-1'
    assert B.card_list_step(first, mem) == []
    assert battle['cards_used'] == []

    second = menu((card, card), selected=0, kind='text')
    second.frame_sha256 = 'reopened-list-2'
    assert B.card_list_step(second, mem) == [B.pad('a')]
    assert battle['cards_used'] == [card]
    assert battle['cards_selected'] == [card, card]
    assert not battle.get('cards_retry_selected')
    assert mem['kit_spent']['A:x:M1'] == [card]
    confirmed = [r for r in mem['_records']
                 if r['decision'] == 'battle_card_effect_confirmed'][-1]
    assert confirmed['observed_metric']['evidence'] == 'card_count_drop_before_retry'
    assert confirmed['observed_metric']['count_at_select'] == 3
    assert confirmed['observed_metric']['count'] == 2


def test_boss_only_card_is_not_reported_as_missed_before_boss_entry(monkeypatch):
    # VERIFY-5458 path 2: a carried Balmung is intentionally unavailable
    # during an ordinary battle launched from a boss sortie.
    mem = memory(castle='セレーネ')
    mem['battle'].update(enemy='ニンフ', planned_cards=['バルムンク'],
                         summon_card_scroll=B.SUMMON_CARD_SCROLL_LIMIT)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    B.egg_battle_step(screen(text='こうげき'), mem)

    assert not any(r['decision'] == 'battle_boss_card_missed' for r in mem['_records'])
    assert not mem['battle'].get('boss_card_missed_noted')


def test_ordinary_carried_card_is_still_reported_when_boss_only_card_is_filtered(monkeypatch):
    # docich#5632: scroll exhaustion now holds instead of emitting.  This
    # emitter check uses an unrecognized parked flow so it does not exercise
    # the bounded visible-row hold.
    mem = memory(castle='セレーネ')
    mem['battle'].update(enemy='ニンフ', planned_cards=['バルムンク', 'エンジェリン'],
                         card_flow={'card': None, 'stage': 'unknown'})
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 176))
    monkeypatch.setattr(B, '_menu_move_batch',
                        lambda s, label, target: 'here' if label == 'こうげき' else None)

    B.egg_battle_step(screen(text='こうげききりふだ'), mem)

    rows = [r for r in mem['_records'] if r['decision'] == 'battle_boss_card_missed']
    assert len(rows) == 1
    assert rows[0]['card'] == 'エンジェリン'


def test_boss_only_card_remains_eligible_after_measured_boss_entry(monkeypatch):
    mem = memory()
    mem['battle'].update(planned_cards=['バルムンク'], entry_evidence='measured_boss_entry',
                         card_flow={'card': None, 'stage': 'unknown'})
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: (160, 176))
    monkeypatch.setattr(B, '_menu_move_batch',
                        lambda s, label, target: 'here' if label == 'こうげき' else None)

    B.egg_battle_step(screen(text='こうげききりふだ'), mem)

    rows = [r for r in mem['_records'] if r['decision'] == 'battle_boss_card_missed']
    assert len(rows) == 1
    assert rows[0]['card'] == 'バルムンク'


def test_a_carried_card_scrolls_when_the_grey_egg_row_is_omitted():
    # #5259 / #5331: the grey egg row can disappear from OCR while the
    # lower carried-card row remains in the command box.
    mem = memory()
    mem['battle']['enemy'] = 'とうめいにんげん'
    mem['battle']['planned_cards'] = ['イッテツーン']
    rows = [
        SimpleNamespace(name='ヘーゼル', hp=30, side='ally', y=176),
        SimpleNamespace(name='とうめいにんげん', hp=30, side='enemy', y=192),
    ]

    actions = B.egg_battle_step(
        screen(text='こうげきたいきゃく', egg_rows=rows), mem)

    assert actions == [B.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    scroll = [r for r in mem['_records']
              if r['decision'] == 'battle_summon_card_scroll'][-1]
    assert scroll['observed_metric']['egg_row_visible'] is False
    assert scroll['observed_metric']['own_attack_menu'] is True
    assert scroll['observed_metric']['cards_left'] == ['イッテツーン']


def test_issue_5331_uses_the_confirmed_carried_kit_when_battle_plan_is_empty(monkeypatch):
    mem = memory()
    mem['battle']['enemy'] = 'とうめいにんげん'
    monkeypatch.setattr(B, '_confirmed_carried_kit', lambda *_: ['イッテツーン'])
    rows = [
        SimpleNamespace(name='ヘーゼル', hp=30, side='ally', y=176),
        SimpleNamespace(name='とうめいにんげん', hp=30, side='enemy', y=192),
    ]

    actions = B.egg_battle_step(
        screen(text='こうげきたいきゃく', egg_rows=rows), mem)

    assert actions == [B.pad('down')]
    scroll = [r for r in mem['_records']
              if r['decision'] == 'battle_summon_card_scroll'][-1]
    assert scroll['observed_metric']['cards_left'] == ['イッテツーン']
    assert scroll['observed_metric']['own_attack_menu'] is True


def test_unconfirmed_card_opens_do_not_cap_the_remaining_kit(monkeypatch):
    # docich#6668 (g1635 ch12 24-8): フットバース/ノリウツール selections
    # stayed unconfirmed and consumed the global two-open budget.  The live
    # きりふだ row was then walked back up to こうげき while ビッグウェイブ
    # was still carried.  A settled unconfirmed episode is already removed
    # from the kit ledger; it must not cap a different remaining card.
    rows = [TextLine(176, ((176, 'もうこうげき'),)),
            TextLine(208, ((176, 'きりふだ'),))]
    sc = Screen(rows, None, 'もうこうげききりふだ', kind='egg_battle_menu',
                menu_rows=rows, menu_cursor=208,
                egg_rows=[EggRow('ジン', 50, 'ally', 80),
                          EggRow('とうめいにんげん', 100, 'enemy', 80)])
    mem = memory()
    mem['chapter'] = 12
    battle = mem['battle']
    battle.update(side='attack',
                  planned_cards=['フットバース', 'ノリウツール', 'ビッグウェイブ'],
                  cards_selected=['フットバース', 'ノリウツール', 'ノリウツール'],
                  cards_used=[], cards_unclassified=['フットバース', 'ノリウツール'],
                  summon_card_opens=B.SUMMON_CARD_OPEN_LIMIT,
                  enemy_summon_observed=True, egg_battle=True,
                  summon_egg_unavailable=True)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    assert B.egg_battle_step(sc, mem) == [B.pad('a')]
    assert battle['card_flow']['card'] == 'ビッグウェイブ'
    opened = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_open']
    assert len(opened) == 1
    assert opened[0]['card'] == 'ビッグウェイブ'
    assert not any(r['decision'] in ('battle_menu_scroll_up', 'battle_menu_scroll_attack')
                   for r in mem['_records'])


def test_unresolved_open_cap_is_per_card_and_does_not_block_another_card(monkeypatch):
    # The remaining safety valve is scoped to the card whose opens never
    # reached a selection.  It may skip that unresolved card, but it must not
    # strand a different carried card behind the same visible きりふだ row.
    rows = [TextLine(176, ((176, 'もうこうげき'),)),
            TextLine(208, ((176, 'きりふだ'),))]
    sc = Screen(rows, None, 'もうこうげききりふだ', kind='egg_battle_menu',
                menu_rows=rows, menu_cursor=208,
                egg_rows=[EggRow('ジン', 50, 'ally', 80),
                          EggRow('とうめいにんげん', 100, 'enemy', 80)])
    mem = memory()
    mem['chapter'] = 12
    battle = mem['battle']
    battle.update(side='attack', planned_cards=['エンジェリン', 'ノリウツール'],
                  summon_card_open_counts={'エンジェリン': B.SUMMON_CARD_OPEN_LIMIT},
                  enemy_summon_observed=True, egg_battle=True,
                  summon_egg_unavailable=True)
    monkeypatch.setattr(B, '_battle_menu_to', lambda *a, **k: 'here')
    monkeypatch.setattr(B, '_menu_move_batch', lambda *a, **k: 'here')

    assert B.egg_battle_step(sc, mem) == [B.pad('a')]
    assert battle['card_flow']['card'] == 'ノリウツール'
    opened = [r for r in mem['_records'] if r['decision'] == 'battle_summon_card_open']
    assert len(opened) == 1
    assert opened[0]['card'] == 'ノリウツール'


def test_a_selection_clears_the_unresolved_open_count():
    mem = memory()
    battle = mem['battle']
    battle['summon_card_open_counts'] = {'ノリウツール': 1}

    B._clear_summon_card_open_count(battle, 'ノリウツール')

    assert 'summon_card_open_counts' not in battle


def test_parallel_attack_context_does_not_hide_the_boss_battle_grey_row():
    # docich#6703: ch12's parallel boss entries left ``attack`` pointing at a
    # non-boss/another wave while the visible battle itself was a boss entry.
    # The diagnostic must use the battle context, or audit evidence loses the
    # grey-row observation for exactly the fights that need it.
    mem = memory()
    mem['attack'].update(general='リーキ', castle='セレーネ', step='A:x:M2')
    mem['battle'].update(step='A:x:M1')
    B.egg_battle_step(screen(text='こうげき'), mem)
    rows = [r for r in mem['_records'] if r['decision'] == 'egg_row_unavailable']
    assert len(rows) == 1
    assert rows[0]['general'] == 'ヘーゼル'
    assert rows[0]['observed_metric']['castle'] == BOSS


def test_grey_row_is_logged_once_per_battle_step_not_once_per_chapter():
    mem = memory()
    B.egg_battle_step(screen(text='こうげき'), mem)
    mem['battle']['step'] = 'A:x:M2'
    B.egg_battle_step(screen(text='こうげき'), mem)
    rows = [r for r in mem['_records'] if r['decision'] == 'egg_row_unavailable']
    assert len(rows) == 2
