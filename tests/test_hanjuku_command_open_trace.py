"""docich#7316/#7332: 救済メニュー開放待ちの窓の frame kind trace を検証する。

致死窓で記録が途絶えたとき、致死演出（battle/unknown/transition の連続）と
別 owner の前景消費（map/month_menu 等）を決定ログだけで区別できるように、
pending の生存中に見えた kind 列を終端記録へ載せる計測のテスト。
"""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku.judgment import battle as battle_judgment
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.orchestrator import _trace_command_open_frame


def _mem_with_pending(**pending_extra):
    pending = {'owner': 'survival', 'issued_at': time.monotonic(),
               'waits': 1, 'open_retries': 0}
    pending.update(pending_extra)
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'battle': {'ally': 'キャンディー', 'enemy': 'ヘスティア',
                      'ally_hp': 4, 'enemy_hp': 23, 'side': 'attack',
                      'command_open_pending': pending}}
    return mem


def test_trace_accumulates_run_length_encoded_kinds():
    mem = _mem_with_pending()
    for kind, phase in [('unknown', 'battle'), ('unknown', 'battle'),
                        ('text', 'battle'), ('transition', 'transition'),
                        ('battle', 'battle'), ('battle', 'battle'), ('battle', 'battle')]:
        _trace_command_open_frame(mem, kind, phase)
    trace = mem['battle']['command_open_pending']['kind_trace']
    assert trace == [['battle/unknown', 2], ['battle/text', 1],
                     ['transition/transition', 1], ['battle/battle', 3]]


def test_trace_is_bounded_and_keeps_the_lethal_tail():
    mem = _mem_with_pending()
    for i in range(40):
        _trace_command_open_frame(mem, 'unknown' if i % 2 else 'text', 'battle')
    trace = mem['battle']['command_open_pending']['kind_trace']
    assert len(trace) <= 24
    # 窓の終端が証拠なので、最後のエントリは最新の kind であること。
    assert trace[-1][0] == 'battle/unknown'  # i=39 は奇数なので unknown
    assert trace[-1][1] >= 1


def test_no_pending_no_trace():
    mem = {'battle': {}, '_records': []}
    _trace_command_open_frame(mem, 'unknown', 'battle')
    assert 'kind_trace' not in mem['battle']
    mem2 = {'_records': []}
    _trace_command_open_frame(mem2, 'unknown', 'battle')  # battle 自体が無くても落ちない


def test_terminal_cancel_carries_the_kind_trace():
    mem = _mem_with_pending(kind_trace=[['battle/unknown', 5], ['battle/battle', 2]])
    mem['battle']['ally_hp'] = 0
    cur = mem['battle']
    result = battle_judgment._command_open_wait(mem, cur, 'unknown')
    assert result is None
    assert 'command_open_pending' not in cur
    records = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_terminal_cancelled']
    assert len(records) == 1
    assert records[0]['observed_metric']['kind_trace'] == [['battle/unknown', 5], ['battle/battle', 2]]


def test_foreign_kind_pop_records_the_drop_with_trace():
    mem = _mem_with_pending(kind_trace=[['battle/unknown', 3], ['field/map', 1]])
    screen = SimpleNamespace(kind='map')
    assert battle_menus.command_open_pending_step(screen, mem) is None
    assert 'command_open_pending' not in mem['battle']
    records = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_dropped']
    assert len(records) == 1
    metric = records[0]['observed_metric']
    assert metric['screen_kind'] == 'map'
    assert metric['owner'] == 'survival'
    assert metric['kind_trace'][-1] == ['field/map', 1]


def test_retry_exhaustion_records_abandoned_with_trace():
    # 再送上限 (COMMAND_OPEN_RETRIES) まで使い切った pending は静かに捨てず記録する。
    mem = _mem_with_pending(kind_trace=[['battle/unknown', 7]],
                            open_retries=battle_judgment.COMMAND_OPEN_RETRIES,
                            issued_at=time.monotonic() - 30)
    cur = mem['battle']
    result = battle_judgment._command_open_wait(mem, cur, 'unknown')
    assert result is None
    assert 'command_open_pending' not in cur
    records = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_abandoned']
    assert len(records) == 1
    metric = records[0]['observed_metric']
    assert metric['open_retries'] == battle_judgment.COMMAND_OPEN_RETRIES
    assert metric['kind_trace'] == [['battle/unknown', 7]]
