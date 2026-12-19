"""docich#7432: total_cap 救済再召喚のゲート内訳ラッチの回帰テスト。

卵を残して敗北する incident が total_cap 例外の導入後も再発している。
block の記録だけでは「危険HP未計測 / 白行非可視 / 戦闘1回枠の消費済み」の
どのゲートで再召喚が止まったか監査から読めないため、評価のたびに最新の
内訳を battle record へ載せる。記録のみで判定は変えない。
"""
from types import SimpleNamespace

from docich.hanjuku.flows import battle_menus as menus
from test_hanjuku_boss_egg_use import _boss_mem, _egg_menu
from test_hanjuku_survival import menu as battle_menu


def total_cap_screen():
    ally = SimpleNamespace(name='バルーンフィンチ', hp=1000, side='ally')
    enemy = SimpleNamespace(name='ヒュドラ', hp=1000, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + i * 16)
                   for i, s in enumerate(['ふくらむ', 'シャウト', 'たまごに もどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160)


def test_gates_latch_records_dying_false_when_hp_is_healthy(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_mem()
    mem['battle']['monster_menu_choices'] = menus.MONSTER_MENU_TOTAL_CHOICES + 1
    menus.monster_menu_step(total_cap_screen(), mem)
    assert mem['battle']['egg_resummon_blocked'] == 'total_cap'

    # egg 戦の画面評価でゲート内訳がラッチされる。HP が健在なら dying=False。
    menus.egg_battle_step(_egg_menu(cursor=176), mem)
    gates = mem['battle'].get('egg_last_resort_gates')
    assert isinstance(gates, dict)
    assert gates['block'] == 'total_cap'
    assert gates['total_cap'] is True
    assert gates['dying'] is False          # HP 1000 同士では危険計測にならない
    assert gates['last_resort_used'] is False
    assert 'visible_row' in gates


def test_gates_latch_marks_used_after_last_resort_consumed(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = {'chapter': 1, 'egg_uses': {'どうし': 2},
           'battle': {'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60,
                      'start_ally_hp': 90, 'enemy_hp': 50, 'ally_hp': 80, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1,
                      'egg_resummon_blocked': 'total_cap',
                      'egg_resummon_last_resort_used': True}}
    menus.battle_menu_step(battle_menu(('たまごをつかう', 'たいきゃく')), mem)
    gates = mem['battle'].get('egg_last_resort_gates')
    assert gates is not None
    assert gates['last_resort_used'] is True


def test_gates_latch_tracks_dying_transition(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    # 危険HP（ally*10 <= enemy*5）の戦闘では dying=True がラッチされる。
    mem = {'chapter': 1, 'egg_uses': {'どうし': 2},
           'battle': {'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60,
                      'start_ally_hp': 90, 'enemy_hp': 50, 'ally_hp': 10, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1,
                      'egg_resummon_blocked': 'total_cap',
                      'egg_resummon_last_resort_used': True}}
    menus.battle_menu_step(battle_menu(('たまごをつかう', 'たいきゃく')), mem)
    gates = mem['battle'].get('egg_last_resort_gates')
    assert gates['dying'] is True


def test_no_latch_without_block(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = {'chapter': 1, 'egg_uses': {'どうし': 2},
           'battle': {'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60,
                      'start_ally_hp': 90, 'enemy_hp': 50, 'ally_hp': 80, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1}}
    menus.battle_menu_step(battle_menu(('たまごをつかう', 'たいきゃく')), mem)
    assert 'egg_last_resort_gates' not in mem['battle']


def test_month_audit_event_carries_the_gates():
    from docich.hanjuku import month_audit
    metric = {'outcome': 'loss', 'decision': 'battle_result',
              'egg_uses': 1, 'egg_uses_ledger': 4, 'egg_selected': 1,
              'egg_last_resort_gates': {'block': 'total_cap', 'total_cap': True,
                                        'visible_row': False, 'dying': True,
                                        'last_resort_used': False},
              'cards_selected': [], 'cards_used': [], 'cards_left_unused': [],
              'cards_missing': [], 'cards_attempted': [], 'cards_spend_retry': [],
              'cards_retry_selected': [], 'cards_unclassified': []}
    record = {'observed_metric': metric, 'decision': 'battle_result',
              'outcome': 'loss', 'general': 'ヘパイストス'}
    event = month_audit._battle_resource_event(record)
    assert event is not None
    assert event['egg_last_resort_gates']['visible_row'] is False
    assert event['egg_last_resort_gates']['dying'] is True


def test_month_audit_event_tolerates_missing_gates():
    from docich.hanjuku import month_audit
    metric = {'outcome': 'loss', 'decision': 'battle_result',
              'egg_uses': 1, 'egg_uses_ledger': 4, 'egg_selected': 1,
              'cards_selected': [], 'cards_used': [], 'cards_left_unused': [],
              'cards_missing': [], 'cards_attempted': [], 'cards_spend_retry': [],
              'cards_retry_selected': [], 'cards_unclassified': []}
    record = {'observed_metric': metric, 'decision': 'battle_result',
              'outcome': 'loss', 'general': 'ヘパイストス'}
    event = month_audit._battle_resource_event(record)
    assert event is not None
    assert event['egg_last_resort_gates'] is None
