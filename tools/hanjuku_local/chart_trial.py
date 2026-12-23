#!/usr/bin/env python3
"""Repeat the speedrun bot on the real ROM and compare chart variants.

One seed proves nothing: the game is random, so a chart change is judged by
how a set of seeds finishes a chapter (median, worst case, clear rate).

    python3 tools/hanjuku_local/chart_trial.py --core C --rom R --out DIR \\
        --variant off --variant on:DOCICH_HANJUKU_SPEEDRUN_CHART=1 \\
        --seeds 4 --until-chapter 2 --jobs 3

Each trial runs in its own process with an emulated-minutes cap, a host-seconds
cap and a memory cap, and writes ``<variant>-<seed>.jsonl`` (milestones) plus a
copy of the decision log.

``--save-when order_launched#4`` stores a checkpoint (core state and the bot's
own memory) the fourth time that decision is recorded. ``--resume CHECKPOINT``
starts every trial there, so one stretch, such as the boss approach, can be
compared without replaying the chapter. The seed only shifts the start by some
frames.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import statistics
import subprocess
import sys
import time
import types

FPS = 60.0988
MAX_RSS_BYTES = 1_500_000_000
ROOT = Path(__file__).resolve().parents[2]


def parse_variant(text):
    """``name`` or ``name:KEY=VALUE,KEY=VALUE`` (optionally ``name@/repo``)."""
    head, _, tail = text.partition(':')
    name, _, repo = head.partition('@')
    env = {}
    for pair in filter(None, tail.split(',')):
        key, sep, value = pair.partition('=')
        if not sep or not key:
            raise ValueError(f'bad variant setting: {pair!r}')
        env[key] = value
    if not name.replace('-', '').replace('_', '').isalnum():
        raise ValueError(f'bad variant name: {name!r}')
    return {'name': name, 'repo': repo or str(ROOT), 'env': env}


def summarize(rows, until):
    """Per variant: how many seeds reached ``until`` and how long it took.

    A trial that never got there counts as a failure, never as a missing
    sample, so a variant cannot look fast by dropping its bad seeds.
    """
    out = {}
    for name in dict.fromkeys(row['variant'] for row in rows):
        mine = [row for row in rows if row['variant'] == name]
        done = sorted(row['reached'] for row in mine if row.get('reached') is not None)
        out[name] = {
            'trials': len(mine), 'reached': len(done), 'until_chapter': until,
            'median_s': statistics.median(done) if done else None,
            'best_s': done[0] if done else None,
            'worst_s': done[-1] if done and len(done) == len(mine) else None,
            'median_with_failures_s': _median_with_failures(done, len(mine)),
        }
    return out


def _median_with_failures(done, total):
    """Median where unfinished seeds rank last; None when it is unfinished."""
    if not total:
        return None
    ranked = [*done, *([None] * (total - len(done)))]
    middle = ranked[(total - 1) // 2:total // 2 + 1]
    return None if None in middle else sum(middle) / len(middle)


def _policy(runtime):
    try:
        return json.loads((runtime / 'hanjuku_bot.json').read_text()).get('policy') or {}
    except (OSError, ValueError):
        return {}


def _save_point(text):
    if not text:
        return None
    decision, _, number = text.partition('#')
    return decision, int(number or 1)


class _Tail:
    """Counts decisions as the log grows, without rereading it."""

    def __init__(self, path):
        self.path, self.offset, self.seen, self.lines = path, 0, {}, 0
        if path.exists():
            self.offset = path.stat().st_size

    def count(self, decision):
        if self.path.exists():
            with self.path.open('rb') as stream:
                stream.seek(self.offset)
                for line in stream:
                    if not line.endswith(b'\n'):
                        break
                    self.offset += len(line)
                    self.lines += 1
                    name = json.loads(line).get('decision')
                    self.seen[name] = self.seen.get(name, 0) + 1
        return self.seen.get(decision, 0)


def _checkpoint(directory, core, runtime, meta):
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    (directory / 'core.state').write_bytes(core.serialize())
    shutil.copytree(runtime, directory / 'runtime')
    (directory / 'checkpoint.json').write_text(json.dumps(
        {**meta, 'runtime_id': runtime.name}))


def _rebind(runtime, rid, generation):
    """Give the copied bot memory the new trial's identity."""
    def walk(value):
        if isinstance(value, dict):
            return {key: (rid if key == 'runtime_id' and isinstance(item, str)
                          else generation if key == 'generation' and type(item) is int
                          else walk(item)) for key, item in value.items()}
        return [walk(item) for item in value] if isinstance(value, list) else value
    for path in runtime.glob('*.json'):
        path.write_text(json.dumps(walk(json.loads(path.read_text())), ensure_ascii=False))
    (runtime / 'hanjuku_decisions.jsonl').unlink(missing_ok=True)


def run_child(args):
    import resource
    repo, out, seed = Path(args.repo).resolve(), Path(args.out).resolve(), args.seed
    generation, rid = 9000 + seed, f'g{9000 + seed}-{args.name}{seed}'
    # The bot only reads screenshots inside its own checkout.
    runtime = repo / 'run-local' / 'runtimes' / rid
    shutil.rmtree(runtime, ignore_errors=True)
    state, base_s = out / f'{rid}.state', 0
    if args.resume:
        saved = Path(args.resume)
        base_s = json.loads((saved / 'checkpoint.json').read_text())['t']
        shutil.copytree(saved / 'runtime', runtime)
        _rebind(runtime, rid, generation)
        shutil.copyfile(saved / 'core.state', state)
    os.environ.update(
        HANJUKU_GAME='hanjuku-speedrun', HANJUKU_CODE_ROOT=str(repo),
        HANJUKU_RUNTIME_ID=rid, HANJUKU_RUNTIME=str(runtime),
        HANJUKU_GENERATION=str(generation), HANJUKU_INPROC='1', HANJUKU_FAST='1',
        HANJUKU_CORE=args.core, HANJUKU_ROM=args.rom, HANJUKU_STATE=str(state),
        HANJUKU_NOLOAD='0' if args.resume else '1', HANJUKU_SAVE_EVERY='1000000',
        DOCICH_SPEEDRUN_DATA_DIR=str(out / f'{rid}-rta'), GH_TOKEN='')
    os.chdir(repo)
    sys.path[:0] = [str(repo / 'src'), str(repo / 'tools/hanjuku_local')]

    def deny(*_a, **_k):
        raise OSError('chart_trial: child processes are disabled')
    subprocess.Popen = subprocess.run = deny
    signal.alarm(int(args.host_seconds) + 60)
    import core_driver
    import libretro_core

    class Driver(core_driver.CoreDriver):
        def _decide(self, *a):
            result = super()._decide(*a)
            if trace:
                run = self._last_state
                tail.count(None)
                trace.write(json.dumps({
                    'obs': self.observations, 't': round(emu(), 1), 'phase': run.get('phase'),
                    'log': tail.lines,      # decision-log lines written so far
                    'act': self._action_label(result),
                    'text': self._screen_text(self._last_frame)}, ensure_ascii=False) + '\n')
            self.frames_per_observation = max(
                self.frames_per_observation, round(args.overhead_ms * FPS / 1000))
            return result

    config = core_driver.DriverConfig.from_environment(
        fast=True, noload=not args.resume, fresh=False)
    core = libretro_core.LibretroCore(config.core_path)
    driver = Driver(config, core, logger=lambda _m: None)
    real = time.monotonic
    trace = (out / f'{args.name}-{seed}.trace.jsonl').open('w') if args.trace else None
    core_driver.time = types.SimpleNamespace(
        time=time.time, monotonic=lambda: 1000 + driver.frame_count / FPS, sleep=time.sleep)
    # The bot reads monotonic ages, so a resumed run continues its old clock.
    core_driver.time.monotonic = lambda: 1000 + base_s + driver.frame_count / FPS
    started, last, emu = real(), None, lambda: base_s + driver.frame_count / FPS
    limit, wanted, tail = emu() + args.minutes * 60, _save_point(args.save_when), _Tail(
        runtime / 'hanjuku_decisions.jsonl')
    with (out / f'{args.name}-{seed}.jsonl').open('w') as log:
        def write(**row):
            log.write(json.dumps(row, ensure_ascii=False) + '\n')
            log.flush()
        reason, reached = 'time', None
        try:
            driver.prepare()
            from docich.hanjuku_speedrun import hanjuku_run
            hanjuku_run.MAX_LOG_BYTES = 1 << 28      # keep the whole trial's log
            driver._run_frames(seed * 37)
            while emu() < limit and real() - started < args.host_seconds:
                outcome = driver.observe_once()
                if wanted and tail.count(wanted[0]) >= wanted[1]:
                    _checkpoint(out / f'checkpoint-{args.name}-{seed}', core, runtime,
                                {'t': round(emu(), 3), 'when': args.save_when})
                    reason = 'checkpoint'
                    break
                if driver.observations % 10 == 0 or outcome == 'terminal':
                    policy, run = _policy(runtime), driver._last_state or {}
                    key = (policy.get('chapter'), policy.get('month'),
                           tuple(policy.get('captured') or ()), tuple(policy.get('lost') or ()),
                           run.get('battles_finished'))
                    if key != last:
                        last = key
                        write(t=round(emu()), obs=driver.observations, chapter=key[0],
                              month=key[1], captured=key[2], lost=key[3], battles=key[4],
                              gold=policy.get('gold'))
                    if (key[0] or 0) >= args.until_chapter:
                        reason, reached = 'reached', round(emu())
                        break
                    if (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                            * (1 if sys.platform == 'darwin' else 1024) > MAX_RSS_BYTES):
                        reason = 'memory'
                        break
                if outcome == 'terminal':
                    reason = str((driver._last_state or {}).get('terminal_reason') or 'terminal')
                    break
        finally:
            write(end=reason, reached=reached, t=round(emu()), obs=driver.observations,
                  host_s=round(real() - started), variant=args.name, seed=seed,
                  issues=tail.count('issue_filer_failed'))
            if trace:
                trace.close()
            if reason != 'reached' and driver._last_frame is not None:
                (out / f'{args.name}-{seed}.png').write_bytes(driver._last_frame.png_bytes())
            decisions = runtime / 'hanjuku_decisions.jsonl'
            if decisions.exists():
                shutil.copyfile(decisions, out / f'{args.name}-{seed}.decisions.jsonl')
            shutil.rmtree(runtime, ignore_errors=True)
            shutil.rmtree(out / f'{rid}-rta', ignore_errors=True)
            state.unlink(missing_ok=True)


def run_all(args):
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    variants = [parse_variant(text) for text in args.variant or ['base']]
    queue = [(variant, seed) for seed in range(args.first_seed, args.first_seed + args.seeds)
             for variant in variants]
    running, failed = [], []
    try:
        while queue or running:
            while queue and len(running) < args.jobs:
                variant, seed = queue.pop(0)
                command = [sys.executable, str(Path(__file__).resolve()), '--child',
                           '--name', variant['name'], '--repo', variant['repo'],
                           '--seed', str(seed), '--out', str(out)]
                for key in ('core', 'rom', 'resume', 'save_when', 'minutes', 'host_seconds',
                            'overhead_ms', 'until_chapter'):
                    value = getattr(args, key)
                    if value is not None:
                        command += ['--' + key.replace('_', '-'), str(value)]
                errors = (out / f"{variant['name']}-{seed}.err").open('w')
                if args.trace:
                    command.append('--trace')
                running.append((subprocess.Popen(
                    command, env={**os.environ, **variant['env']}, start_new_session=True,
                    stdout=subprocess.DEVNULL, stderr=errors), time.monotonic(), variant, seed))
                errors.close()
            time.sleep(1)
            for item in list(running):
                child, since, variant, seed = item
                if child.poll() is None and time.monotonic() - since > args.host_seconds + 90:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
                if child.poll() is not None:
                    running.remove(item)
                    if child.returncode:
                        failed.append(f"{variant['name']}-{seed}: exit {child.returncode}")
    finally:
        for child, *_rest in running:
            os.killpg(child.pid, signal.SIGKILL)
    rows = []
    for variant in variants:
        for seed in range(args.first_seed, args.first_seed + args.seeds):
            path = out / f"{variant['name']}-{seed}.jsonl"
            lines = path.read_text().splitlines() if path.exists() else []
            last = json.loads(lines[-1]) if lines else {}
            rows.append(last if 'end' in last else
                        {'variant': variant['name'], 'seed': seed, 'end': 'crashed'})
    report = {'summary': summarize(rows, args.until_chapter), 'trials': rows, 'failed': failed}
    (out / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--core', required=True)
    parser.add_argument('--rom', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--resume', help='checkpoint directory to start every trial from')
    parser.add_argument('--save-when', help='DECISION[#n]: store a checkpoint there and stop')
    parser.add_argument('--variant', action='append')
    parser.add_argument('--seeds', type=int, default=4)
    parser.add_argument('--first-seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--until-chapter', type=int, default=2)
    parser.add_argument('--minutes', type=float, default=90, help='emulated minutes per trial')
    parser.add_argument('--host-seconds', type=float, default=600)
    parser.add_argument('--overhead-ms', type=float, default=600,
                        help='emulated time each observation costs in production')
    parser.add_argument('--trace', action='store_true',
                        help='also log phase, text and input of every observation')
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--name', help=argparse.SUPPRESS)
    parser.add_argument('--repo', help=argparse.SUPPRESS)
    parser.add_argument('--seed', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        run_child(args)
        return 0
    return run_all(args)


if __name__ == '__main__':
    raise SystemExit(main())
