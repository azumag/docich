"""docich#8641: 敵召喚後に価値を失う札 (ミックミー等) を召喚獣メニューで開かない。

敵将軍は卵を1つしか持てず召喚で消費済み、将軍は退場する。卵落とし用途や
対将軍ダメージ用途の札を開き直すメニュー操作は空転だった (g1904 セミヨン戦で
召喚後 23 秒以上ミックミーの操作が続いた)。
"""
from types import SimpleNamespace

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus


def test_summon_void_card_classification():
    assert menus._summon_void_card('ミックミー') is True      # monster 7, 効果なし
    assert menus._summon_void_card('ノリウツール') is False   # monster 8 だが混乱効果つき
    assert menus._summon_void_card('ころぼぐんだん') is True   # monster 1, 効果なし卵落とし札
    assert menus._summon_void_card('バグストーム') is False   # monster 100
    assert menus._summon_void_card('ファイアーボイス') is False  # monster 16 は残す
    assert menus._summon_void_card('エンジェリン') is False   # 回復効果は温存
    assert menus._summon_void_card('存在しない札') is True    # 不明札は開く価値なし


def _patch_common(monkeypatch, events):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: events.append((event, kw)))
    monkeypatch.setattr(menus, '_migrate_card_evidence', lambda mem: None)
    monkeypatch.setattr(menus, '_options', lambda screen: [])
    monkeypatch.setattr(menus, '_human_scroll_owns', lambda *a, **kw: False)
    monkeypatch.setattr(menus, '_screen_egg_empty', lambda *a, **kw: False)
    monkeypatch.setattr(menus, '_card_battle_reading', lambda *a, **kw: None)
    monkeypatch.setattr(menus, '_white_egg_available', lambda screen: False)
    monkeypatch.setattr(menus, '_available_rare_tactic', lambda mem, cur: None)
    monkeypatch.setattr(menus, '_battle_menu_move', lambda screen, mem, label, **kw: 'here')
    monkeypatch.setattr(menus, '_survival_needed', lambda cur: False)


def _screen():
    return SimpleNamespace(kind='battle_menu', text='たまごをつかう きりふだ たいきゃく',
                           menu_rows=[], menu_cursor=176, egg_rows=[],
                           disabled_item_box=False, hidden_battle_commands=[],
                           frame_sha256=None,
                           has=lambda word: word in ('たまごをつかう', 'きりふだ', 'たいきゃく'))


def test_mikkumii_is_not_opened_in_enemy_summon_battle(monkeypatch):
    events = []
    _patch_common(monkeypatch, events)
    monkeypatch.setattr(menus, '_carried_card_left', lambda mem, cur: 'ミックミー')
    mem = {'chapter': 2, 'battle': {'ally': 'ヘルメス', 'enemy': 'セミヨン',
                                    'egg_battle': True, 'planned_cards': ['ミックミー'],
                                    'enemy_summon_observed': True}}
    menus.battle_menu_step(_screen(), mem)

    flow = mem['battle'].get('card_flow')
    assert not (isinstance(flow, dict) and flow.get('card') == 'ミックミー'), (
        '召喚後にミックミーを開いてはいけない')
    assert not any(name == 'battle_card' and kw.get('card') == 'ミックミー'
                   for name, kw in events)


def test_strong_card_still_opens_in_enemy_summon_battle(monkeypatch):
    events = []
    _patch_common(monkeypatch, events)
    monkeypatch.setattr(menus, '_carried_card_left', lambda mem, cur: 'バグストーム')
    mem = {'chapter': 2, 'battle': {'ally': 'ヘルメス', 'enemy': 'セミヨン',
                                    'egg_battle': True, 'planned_cards': ['バグストーム'],
                                    'enemy_summon_observed': True}}
    menus.battle_menu_step(_screen(), mem)

    flow = mem['battle'].get('card_flow')
    assert isinstance(flow, dict) and flow.get('card') == 'バグストーム', (
        '高ダメージ札は従来通り開く (退行防止)')
