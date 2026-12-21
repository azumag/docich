#!/usr/bin/env python3
"""配信音声の経路にいるプロセスの優先度を、CPU飽和下でも一定に保つ(docich#1811)。

本番VMは4コアでCPU圧力(PSI)が約70%に達し、ゲーム音を出すRetroArchのメインスレッドが
実行時間の2倍以上CPU待ちになって、PulseAudioへ届く音が数十〜百数十ms欠けていた。
RetroArch、配信エンコーダ(ffmpeg)、PulseAudio、TwiCaフィーダの全スレッドを一定のnice値へ保つ。

* 対象は所有者(既定ubuntu)・comm・引数が一致するプロセスだけ。他のプロセスには触らない。
* 優先度を「上げる」方向(nice値を下げる)にだけ作用し、既に目標以下なら何もしない。
* コーナー切替でRetroArchが作り直されても、次の周期(既定5秒)で追随する。
* 終了済みのプロセス・スレッドは無視する。権限不足などは警告し、同種の警告は間引く。

cgroup v2 の cpu.weight について(2026-12-21 追加): nice は同じ leaf cgroup の内部でしか
効かず、scope/cgroup をまたぐCPUの取り合いには無力である(カーネルの task_wants_autogroup と
同様に、cgroup v2 では cpu.weight の階層積だけが取り分を決める)。実機で RetroArch の nice -10
にもかかわらず全飽和下で実行時間が半減し、autogroup nice -15 が全く効かないことを対照実験で
確認した。一方 runtime で tmux scope の cpu.weight を 1000 に上げると、全飽和下でも RetroArch
は自然需要と同量のCPUを確保できた(実行 976ms/20s → 2017ms/20s)。このため RetroArch が属する
tmux-spawn scope の cpu.weight も目標値へ引き上げる。scope 名は transient なので、nice と同じく
走査で発見して追随する。weight を「上げる」方向にだけ作用し、パスは所有者UIDに一致する
tmux-spawn scope だけに厳密検証で限定する。
"""
from __future__ import annotations

import argparse
import errno
import math
import os
import re
import sys
import time
from dataclasses import dataclass

TARGET_NICE = -10
INTERVAL_SEC = 5.0
SCOPE_WEIGHT_DEFAULT = 1000
CGROUP_V2_ROOT = '/sys/fs/cgroup'


@dataclass(frozen=True)
class Proc:
    pid: int
    uid: int
    comm: str
    argv: tuple[str, ...]
    starttime: int = 0


@dataclass(frozen=True)
class Thread:
    nice: int
    starttime: int


class Warnings:
    """権限不足を可視化しつつ、スレッド数・5秒周期によるログの連発を抑える。"""
    def __init__(self):
        self.errors = 0
        self._last = {}

    def report(self, operation: str, exc: OSError, pid: int, tid: int | None = None):
        if exc.errno in (errno.ESRCH, errno.ENOENT):
            return  # /proc走査中に終了するのは正常。
        self.errors += 1
        key = (operation, exc.errno)
        now = time.monotonic()
        if key in self._last and now - self._last[key] < 60:
            return
        self._last[key] = now
        code = errno.errorcode.get(exc.errno, 'UNKNOWN')
        # cmdline・例外本文は出さない（配信先などの機密情報を含み得る）。
        print(f'audio-priority: warning operation={operation} pid={pid} tid={tid} '
              f'errno={code} (same warning limited to once per 60s)', file=sys.stderr, flush=True)

    def report_note(self, operation: str, code: str, pid: int):
        # OSError を伴わない警告（readback 不一致など）に同じ 60 秒スロットルを適用する。
        self.errors += 1
        key = (operation, code)
        now = time.monotonic()
        if key in self._last and now - self._last[key] < 60:
            return
        self._last[key] = now
        print(f'audio-priority: warning operation={operation} pid={pid} '
              f'errno={code} (same warning limited to once per 60s)', file=sys.stderr, flush=True)


def _is_encoder_ffmpeg(p: Proc) -> bool:
    # 配信エンコーダ(FLV出力)だけ。PNGキャプチャ等の短命ffmpegは含めない。
    return (p.comm == 'ffmpeg' and 'x11grab' in p.argv
            and any(a == 'flv' for a in p.argv))


def _is_twica_feeder(p: Proc) -> bool:
    # 起動側が使う「python [-u/-I等] -m MODULE」のみ。-cやスクリプトの引数は読まない。
    if not p.comm.startswith('python'):
        return False
    for index in range(1, len(p.argv)):
        arg = p.argv[index]
        if arg == '-m':
            return index + 1 < len(p.argv) and p.argv[index + 1] in (
                'docich.twica_encoder', 'docich.twica_ffmpeg')
        if arg not in ('-u', '-B', '-E', '-I', '-s', '-S', '-P', '-q', '-O', '-OO'):
            return False  # 未対応の起動形式は安全側に倒す。
    return False


def wanted(p: Proc, uid: int) -> str | None:
    """対象なら理由(分類名)を返す。対象外はNone。"""
    if p.uid != uid:
        return None
    if p.comm == 'retroarch':
        return 'retroarch'
    if p.comm == 'pulseaudio':
        return 'pulseaudio'
    if _is_encoder_ffmpeg(p):
        return 'encoder-ffmpeg'
    if _is_twica_feeder(p):
        return 'twica-feeder'
    return None


def plan(processes, nices, uid: int, target: int = TARGET_NICE):
    """(pid, tid, 分類, 現在nice)のうち、目標より低優先(nice値が大きい)なものを返す。"""
    out = []
    for p in processes:
        kind = wanted(p, uid)
        if kind is None:
            continue
        for tid, thread in nices.get(p.pid, {}).items():
            if thread.nice > target:
                out.append((p.pid, tid, kind, thread.nice))
    return out


def _read(path: str) -> str:
    with open(path, 'rb') as handle:
        return handle.read().decode('utf-8', 'replace')


def _thread(path: str) -> Thread:
    # statのcomm欄は空白や')'を含みうるので、最後の')'以降で分割する。
    rest = _read(path).rsplit(')', 1)[1].split()
    return Thread(nice=int(rest[16]), starttime=int(rest[19]))  # 全体の19/22番目


def _process(pid: int) -> Proc:
    root = f'/proc/{pid}'
    uid = os.stat(root).st_uid
    starttime = _thread(f'{root}/stat').starttime
    comm = _read(f'{root}/comm').strip()
    argv = tuple(a for a in _read(f'{root}/cmdline').split('\0') if a)
    return Proc(pid, uid, comm, argv, starttime)


def scan(uid: int, warnings: Warnings | None = None):
    """/procを走査して(Procの一覧, {pid: {tid: Thread}})を返す。"""
    if warnings is None:
        warnings = Warnings()
    interesting = ('retroarch', 'pulseaudio', 'ffmpeg')
    processes, nices = [], {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            if os.stat(f'/proc/{pid}').st_uid != uid:
                continue
            comm = _read(f'/proc/{pid}/comm').strip()
            if not (comm in interesting or comm.startswith('python')):
                continue
            proc = _process(pid)
            if wanted(proc, uid) is None:
                continue
            per_tid = {}
            for tid in os.listdir(f'/proc/{pid}/task'):
                try:
                    per_tid[int(tid)] = _thread(f'/proc/{pid}/task/{tid}/stat')
                except OSError as exc:
                    warnings.report('scan-thread', exc, pid, int(tid))
                except (IndexError, ValueError):
                    continue
            processes.append(proc)
            nices[pid] = per_tid
        except OSError as exc:
            warnings.report('scan-process', exc, pid)
        except (IndexError, ValueError):
            continue
    return processes, nices


# --- RetroArch が属する tmux-spawn scope の cpu.weight 管理 ---

def proc_cgroup_v2(pid: int) -> str | None:
    """プロセスの unified cgroup パス('/'始まり)を返す。v2行がなければNone。"""
    try:
        for line in _read(f'/proc/{pid}/cgroup').splitlines():
            if line.startswith('0::'):
                path = line[3:]
                return path if path.startswith('/') else None
    except OSError:
        return None
    return None


def valid_scope_path(path: str | None, uid: int) -> bool:
    """cpu.weight を触ってよい scope パスか厳密検証する。

    対象は所有者UIDのユーザーマネージャ配下の tmux-spawn scope だけ。
    それ以外の階層(system.slice・他ユーザー・session scope等)は一律に拒否する。
    """
    if not isinstance(path, str):
        return False
    pattern = (rf'\A/user\.slice/user-{uid}\.slice/user@{uid}\.service/app\.slice/'
               r'tmux-spawn-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.scope\Z')
    return re.match(pattern, path) is not None


def scope_weight_file(path: str) -> str:
    return f'{CGROUP_V2_ROOT}{path}/cpu.weight'


def apply_scope_weight(proc: Proc, uid: int, weight: int, dry_run: bool,
                       warnings: Warnings, verify: Proc | None = None) -> bool:
    """1つの retroarch プロセスが属する scope の cpu.weight を引き上げる。

    上げる方向にだけ作用し、既に目標以上なら何もしない。書き込み前に
    プロセスの同一性・パスの厳密検証・cpu.weightファイルの所有者を確認し、
    書き込み後はreadbackで検証する。変更(または変更予定)があればTrueを返す。
    """
    if verify is not None and verify != proc:
        return False  # 走査後にexec・所有者変更・再利用されたプロセスは触らない。
    path = proc_cgroup_v2(proc.pid)
    if not valid_scope_path(path, uid):
        return False  # 想定外の配置は安全側に倒して触らない(警告も出さない:配置違いは正常)。
    weight_file = scope_weight_file(path)
    try:
        if os.stat(weight_file).st_uid != uid:
            return False  # 所有者が違うcgroupは委譲範囲外なので触らない。
        current = int(_read(weight_file).strip())
    except OSError as exc:
        warnings.report('scope-weight-read', exc, proc.pid)
        return False
    except ValueError:
        return False
    if current >= weight:
        return False  # 既に目標以上(他の管理者が高くした場合も維持)。
    if dry_run:
        print(f'audio-priority: would weight scope={os.path.basename(path)} pid={proc.pid} '
              f'weight={weight} (was {current})', flush=True)
        return True
    try:
        # 書き込み直前にプロセスとcgroupの対応を取り直す(終了・再利用に追随しない)。
        if proc_cgroup_v2(proc.pid) != path:
            return False
        with open(weight_file, 'w', encoding='utf-8') as handle:
            handle.write(f'{weight}\n')
        readback = int(_read(weight_file).strip())
        if readback != weight:
            warnings.report_note('scope-weight-readback', 'MISMATCH', proc.pid)
            return False
    except OSError as exc:
        warnings.report('scope-weight-write', exc, proc.pid)
        return False
    except ValueError:
        return False
    print(f'audio-priority: weighted scope={os.path.basename(path)} pid={proc.pid} '
          f'weight={weight} (was {current})', flush=True)
    return True


def apply_once(uid: int, target: int, dry_run: bool, warnings: Warnings | None = None,
               scope_weight: int = SCOPE_WEIGHT_DEFAULT) -> int:
    if warnings is None:
        warnings = Warnings()
    processes, nices = scan(uid, warnings)
    by_pid = {p.pid: p for p in processes}
    todo = plan(processes, nices, uid, target)
    changed = {}
    for pid, tid, kind, _nice in todo:
        if dry_run:
            changed.setdefault((pid, kind), 0)
            changed[(pid, kind)] += 1
            continue
        try:
            # 古い走査結果のPID/TIDをそのまま使わない。exec・所有者変更・再利用を検出する。
            if _process(pid) != by_pid[pid]:
                continue
            task = f'/proc/{pid}/task/{tid}'
            if os.stat(task).st_uid != uid:
                continue
            if _thread(f'{task}/stat').starttime != nices[pid][tid].starttime:
                continue
            # 他の管理者が既に優先度を上げていれば、その値を維持する。
            if os.getpriority(os.PRIO_PROCESS, tid) <= target:
                continue
            os.setpriority(os.PRIO_PROCESS, tid, target)
            changed.setdefault((pid, kind), 0)
            changed[(pid, kind)] += 1
        except OSError as exc:
            warnings.report('apply', exc, pid, tid)
        except (IndexError, ValueError):
            continue
    for (pid, kind), count in sorted(changed.items()):
        verb = 'would renice' if dry_run else 'reniced'
        print(f'audio-priority: {verb} pid={pid} kind={kind} threads={count} nice={target}', flush=True)
    if scope_weight > 0:
        for proc in processes:
            if wanted(proc, uid) != 'retroarch':
                continue
            try:
                verify = _process(proc.pid)
            except OSError:
                continue  # 走査後に終了したプロセスは無視する。
            apply_scope_weight(proc, uid, scope_weight, dry_run, warnings, verify)
    return sum(changed.values())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--uid', type=int, default=None, help='対象プロセスの所有者UID(既定: ubuntu)')
    parser.add_argument('--nice', type=int, default=TARGET_NICE)
    parser.add_argument('--interval', type=float, default=INTERVAL_SEC)
    parser.add_argument('--scope-weight', type=int, default=SCOPE_WEIGHT_DEFAULT,
                        help='RetroArch の tmux-spawn scope に設定する cpu.weight (0で無効)')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    if not -20 <= args.nice <= 0:
        parser.error('--nice must be between -20 and 0 (this tool only raises priority)')
    if not 0 <= args.scope_weight <= 10000:
        parser.error('--scope-weight must be between 0 (disabled) and 10000 (cgroup v2 maximum)')
    if not math.isfinite(args.interval) or args.interval < 1:
        parser.error('--interval must be at least 1 second')
    uid = args.uid
    if uid is None:
        import pwd
        try:
            uid = pwd.getpwnam('ubuntu').pw_uid
        except KeyError:
            parser.error('ubuntu user not found; supply --uid explicitly')
    if uid < 0:
        parser.error('--uid must not be negative')
    warnings = Warnings()
    if args.once:
        apply_once(uid, args.nice, args.dry_run, warnings, args.scope_weight)
        return int(warnings.errors != 0)
    print(f'audio-priority: started uid={uid} nice={args.nice} interval={args.interval} '
          f'dry_run={args.dry_run}', flush=True)
    while True:
        try:
            apply_once(uid, args.nice, args.dry_run, warnings, args.scope_weight)
        except Exception as exc:  # ループは落とさない(原因は次周期で再試行)
            print(f'audio-priority: scan failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        time.sleep(args.interval)


if __name__ == '__main__':
    raise SystemExit(main())
