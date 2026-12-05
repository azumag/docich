"""docich#5987: 倒れかけの通常戦の将軍は、卵台帳が未読でも実メニューの
白い「たまごをつかう」があれば切り札確認より先に卵を選ぶ。

実例: ガルバンゾー (HP30/戦闘3) vs キール (HP65/戦闘12) の通常戦で、
egg_uses 台帳が未読 (None) のまま `_dying_with_egg` がボス戦限定で
False を返し、HP30 の将軍が戦闘力12の敵に 1〜2 撃で倒されて卵未使用で
敗北した。
"""
from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from test_hanjuku_survival import menu


def _mem(ally='ガルバンゾー', enemy='キール', ally_hp=30, enemy_hp=65,
         egg_uses=None, **cur_extra):
    cur = {'ally': ally, 'enemy': enemy,
           'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
           'start_ally_hp': ally_hp, 'start_enemy_hp': enemy_hp,
           'side': 'attack', 'castle': 'ミルフィーユ', 'step': '6-1',
           'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
           'planned_cards': [], 'card_evidence_version': 1,
           'egg_white_seen': True}
    cur.update(cur_extra)
    mem = {'chapter': 6, 'tick': 100, '_records': [], 'battle': cur}
    if egg_uses is not None:
        mem['egg_uses'] = egg_uses
    return mem


def _rescue(cur):
    cur['survival'] = {'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
                       'cards_attempted': [], 'egg_attempted': False}


def test_dying_general_with_unread_egg_ledger_picks_the_egg_over_cards():
    # 台帳未読・実メニューに白い卵行ときりふだ行の両方がある通常戦。
    mem = _mem()
    cur = mem['battle']
    _rescue(cur)
    actions = p._survival_menu(
        menu(('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0), mem, cur)
    assert actions == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True
    assert cur['survival']['cards_checked'] == 0


def test_dying_general_picks_the_egg_when_only_the_combat_gap_is_lethal():
    # HP比は敵の半分を超える (300 > 275) が、HP30・戦闘力負けで 1〜2 撃の
    # 即死マッチアップ。卵の変身が先。
    mem = _mem(enemy_hp=55)
    cur = mem['battle']
    _rescue(cur)
    actions = p._survival_menu(
        menu(('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0), mem, cur)
    assert actions == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True


def test_confirmed_empty_egg_still_checks_cards_first():
    # 卵残0が確定している将軍は、同じ劣勢・同じメニューでも卵を選ばない。
    mem = _mem(egg_uses={'ガルバンゾー': 0})
    cur = mem['battle']
    _rescue(cur)
    actions = p._survival_menu(
        menu(('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=1), mem, cur)
    assert actions == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is False
    assert cur['survival']['cards_checked'] == 1
    assert cur.get('card_flow', {}).get('stage') == 'list'


def test_dying_general_with_planned_cards_opens_the_egg_menu_before_cards():
    """docich#6212: 開幕札の予定があっても、倒れかけで確定卵が残るなら
    札フローを待たず実メニューの卵確認へ進む。"""
    mem = _mem(ally_hp=30, enemy_hp=65, egg_uses={'ガルバンゾー': 1},
               planned_cards=['クースカン'])
    cur = mem['battle']
    screen = Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))

    actions = p.battle_step(screen, mem)
    decisions = [rec.get('decision') for rec in mem['_records']]
    assert actions == [p.pad('b')]
    assert 'battle_egg_before_retreat' in decisions
    assert 'battle_card' not in decisions
    assert not cur.get('card_flow')
    assert cur['command_open_pending']['owner'] == 'survival'
