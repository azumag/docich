"""Regression coverage for docich#6213.

kind='battle' のまま HP パネルが未読可だと、battle_step の早期 return が
``_command_open_wait`` より前にあるため ``command_open_pending`` が清算不能に
なり、終盤が無入力のまま止まった (ch8 27-6: 退却メニュー確認の B 送信後
約12秒、入力ゼロ・battle_melee ゼロ・決定レコードゼロ)。
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku_font import UNKNOWN
from test_hanjuku_survival import memory as survival_memory


def unreadable_battle(mem):
    """kind='battle' だが将軍名が未読可のフレーム (HP は最後の明読値のまま)。"""
    return Screen([], None, '', kind='battle',
                  battle=Battle(UNKNOWN, None, UNKNOWN, None))


def _pending(mem, owner='retreat'):
    cur = mem['battle']
    cur['command_open_pending'] = {'owner': owner, 'waits': 0,
                                   'ally_hp': cur['ally_hp'],
                                   'enemy_hp': cur['enemy_hp']}
    return cur


def _aged_battle_step(frame, mem):
    pending = mem['battle'].get('command_open_pending')
    if pending and type(pending.get('issued_at')) in (int, float):
        pending['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    return p.battle_step(frame, mem)


def test_unreadable_panel_retries_command_open_before_settling_owner():
    mem = survival_memory(12, 50)
    cur = _pending(mem, 'retreat')
    cur['hero_retreat'] = {'opens': 1}
    frame = unreadable_battle(mem)

    for retry in range(1, p.COMMAND_OPEN_RETRIES + 1):
        for _ in range(p.COMMAND_OPEN_UNREADABLE_WAITS):
            assert _aged_battle_step(frame, mem) == []
            assert cur.get('command_open_pending')
            assert cur['command_open_pending']['unreadable_waits'] <= p.COMMAND_OPEN_UNREADABLE_WAITS
        assert _aged_battle_step(frame, mem) == [p.pad('b')]
        assert cur['command_open_pending']['open_retries'] == retry

    for _ in range(p.COMMAND_OPEN_UNREADABLE_WAITS):
        assert _aged_battle_step(frame, mem) == []
    # 有界な再送後も未読可なら pending を清算し、記録が残る。
    assert _aged_battle_step(frame, mem) == []
    assert 'command_open_pending' not in cur
    assert cur['command_open_unreadable_expired'] is True
    assert cur['hero_retreat']['unavailable'] is True
    assert any(rec.get('decision') == 'battle_command_open_unreadable_expired'
               for rec in mem['_records'])
    retries = [rec for rec in mem['_records'] if rec.get('decision') == 'battle_command_open_retry']
    assert len(retries) == p.COMMAND_OPEN_RETRIES
    assert retries[0]['observed_metric']['evidence'] == 'unreadable_panel_wait_exceeded'


def test_unreadable_panel_falls_back_to_power_mash_after_pending_expiry():
    """ch8 27-6 の再現: 退却開放の pending が未読可で清算され、確立済み白兵の
    A 連打へフォールバックする。"""
    mem = survival_memory(12, 50)
    cur = _pending(mem, 'retreat')
    cur['hero_retreat'] = {'opens': 1}
    cur['power_mash'] = True          # 白兵は既に押し込み済み
    frame = unreadable_battle(mem)

    settle_frames = ((p.COMMAND_OPEN_UNREADABLE_WAITS + 1) * (p.COMMAND_OPEN_RETRIES + 1))
    for _ in range(settle_frames):
        actions = _aged_battle_step(frame, mem)
    assert 'command_open_pending' not in cur
    # 清算後の次の未読可フレームで v1719 と同じ確立済み白兵の A 連打へフォールバックする。
    actions = _aged_battle_step(frame, mem)
    assert p.pad('a', 3) in actions
    assert 'command_open_pending' not in cur
    assert cur['hero_retreat']['unavailable'] is True
    assert any(rec.get('decision') == 'battle_melee'
               and (rec.get('melee_control_mode') == 'unreadable_power_mash')
               for rec in mem['_records'])


def test_unreadable_panel_without_pending_still_holds():
    """docich#6213 の対象外: pending の無い未読可パネルは従来どおり保持する。"""
    mem = survival_memory(12, 50)
    cur = mem['battle']
    cur['power_mash'] = True
    frame = unreadable_battle(mem)
    for _ in range(p.COMMAND_OPEN_UNREADABLE_WAITS + 2):
        assert p.battle_step(frame, mem) == []
    assert 'command_open_unreadable_expired' not in cur
