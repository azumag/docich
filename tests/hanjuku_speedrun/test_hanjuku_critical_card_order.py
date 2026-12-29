"""危険HPでの未検証開幕切り札順。

Synthetic panels only; no ROM, input delivery, card-use receipt, or victory is
claimed here.
"""
from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku_screen import Battle, Screen


def _open_card(monkeypatch, cards, ally_hp, *, enemy='キール', chapter=10, order_extra=None):
    cur = {'enemy': enemy, 'ally': 'ジェラート', 'enemy_hp': 65, 'ally_hp': ally_hp,
           'start_enemy_hp': 65, 'start_ally_hp': ally_hp, 'side': 'attack',
           'step': 'S1', 'castle': 'ケントルム', 'cards_used': [], 'cards_selected': [],
           'cards_unclassified': [], 'card_evidence_version': 1,
           'planned_cards': list(cards), 'tactics_done': [],
           'strategy_expected': None, 'context': 'message'}
    mem = {'chapter': chapter, 'tick': 5, 'battle': cur, '_records': []}
    order = {'step': 'S1', 'general': 'ジェラート', 'cards': list(cards)}
    order.update(order_extra or {})
    monkeypatch.setattr(flow, '_order_for_step', lambda _mem, step: dict(order, step=step))
    monkeypatch.setattr(flow, 'bound_fields',
                        lambda _order, _mem: {'general': 'ジェラート', 'cards': list(cards)})
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [
        {'enemy': None, 'card': card, 'open': True, 'step': 'S1',
         'tactic_id': f'd:S1:{card}:0',
         'note': '調整チャート既定: 検証済み戦術のない携行切り札を開幕使用'}
        for card in cards])
    monkeypatch.setattr(flow, '_carried_opening_tactics', lambda *args, **kwargs: [])
    monkeypatch.setattr(flow, '_strong_card_tactics', lambda *args, **kwargs: [])
    screen = Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))
    flow.battle_step(screen, mem)
    return (cur.get('card_flow') or {}).get('card')


def test_critical_hp_opens_the_lethal_carried_card_first(monkeypatch):
    assert _open_card(monkeypatch, ['ブラッキー', 'クースカン', 'ファバード'], 8) == 'ファバード'


def test_critical_hp_without_a_lethal_card_prefers_the_larger_damage(monkeypatch):
    # g1906 ch10 15:59 の札構成では、owner 2026-12-30 の非致死ダメージ順でも
    # クースカン(HP半減) がブラッキー(固定22)より先になる。
    assert _open_card(monkeypatch, ['ブラッキー', 'クースカン'], 8) == 'クースカン'


def test_ordinary_hp_uses_the_largest_unverified_opening_card(monkeypatch):
    # owner 2026-12-30: 卵落とし以外では、倒し切れない敵へは最大ダメージの札から使う。
    assert _open_card(monkeypatch, ['ブラッキー', 'クースカン', 'ファバード'], 40) == 'ファバード'


def test_boss_battle_uses_the_largest_unverified_opening_card(monkeypatch):
    assert _open_card(monkeypatch, ['ブラッキー', 'クースカン', 'ファバード'], 8,
                      enemy='せいめいたい', chapter=9,
                      order_extra={'target': 'ボス'}) == 'ファバード'


def test_critical_hp_lethal_unverified_outranks_nonlethal_carried(monkeypatch):
    """docich#8736 item3: 非 normal 戦でも致死の d: 札が非致死の carried: 札より先。

    従来は非 normal_sortie で d: が tier 3 のまま残り、tier 2 の carried:
    (ブラッキー) が致死の d: (ファバード) より先に選ばれた。
    """
    cards = ['ブラッキー', 'ファバード']
    cur = {'enemy': 'キール', 'ally': 'ジェラート', 'enemy_hp': 65, 'ally_hp': 8,
           'start_enemy_hp': 65, 'start_ally_hp': 8, 'side': 'attack',
           'step': 'S1', 'castle': 'ケントルム', 'cards_used': [], 'cards_selected': [],
           'cards_unclassified': [], 'card_evidence_version': 1,
           'planned_cards': list(cards), 'tactics_done': [],
           'strategy_expected': None, 'context': 'message'}
    mem = {'chapter': 10, 'tick': 5, 'battle': cur, '_records': []}
    order = {'step': 'S1', 'general': 'ジェラート', 'cards': list(cards)}
    monkeypatch.setattr(flow, '_order_for_step', lambda _mem, step: dict(order, step=step))
    monkeypatch.setattr(flow, 'bound_fields',
                        lambda _order, _mem: {'general': 'ジェラート', 'cards': list(cards)})
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [
        {'enemy': None, 'card': 'ファバード', 'open': True, 'step': 'S1',
         'tactic_id': 'd:S1:ファバード:0',
         'note': '調整チャート既定: 検証済み戦術のない携行切り札を開幕使用'}])
    monkeypatch.setattr(flow, '_carried_opening_tactics', lambda *args, **kwargs: [
        {'enemy': 'キール', 'card': 'ブラッキー', 'open': True, 'step': 'S1',
         'tactic_id': 'carried:S1:ブラッキー:1'}])
    monkeypatch.setattr(flow, '_strong_card_tactics', lambda *args, **kwargs: [])
    screen = Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))
    flow.battle_step(screen, mem)
    assert (cur.get('card_flow') or {}).get('card') == 'ファバード'
