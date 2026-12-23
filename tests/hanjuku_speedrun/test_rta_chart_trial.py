"""The trial runner's bookkeeping; the ROM itself is not available in CI."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.hanjuku_local import chart_trial as trial  # noqa: E402


def row(seed, reached, variant='a'):
    return {'variant': variant, 'seed': seed, 'end': 'x', 'reached': reached}


def test_an_unfinished_seed_counts_against_its_variant():
    got = trial.summarize([row(1, 100), row(2, 300), row(3, None)], 2)['a']
    assert (got['trials'], got['reached'], got['median_with_failures_s']) == (3, 2, 300)
    assert got['worst_s'] is None
    assert trial.summarize([row(1, 100), row(2, None)], 2)['a']['median_with_failures_s'] is None


def test_variant_settings_are_parsed_or_refused():
    assert trial.parse_variant('on:A=1,B=x')['env'] == {'A': '1', 'B': 'x'}
    for bad in ('on:A', '../x', ''):
        with pytest.raises(ValueError):
            trial.parse_variant(bad)


def test_the_tail_counts_only_finished_lines(tmp_path):
    log = tmp_path / 'log'
    tail = trial._Tail(log)
    line = json.dumps({'decision': 'order_launched'}) + '\n'
    log.write_text(line + line[:8])
    assert (tail.count('order_launched'), tail.lines) == (1, 1)
    log.write_text(line * 2)
    assert tail.count('order_launched') == 2


def test_a_resumed_runtime_takes_the_new_identity(tmp_path):
    (tmp_path / 'bot.json').write_text(json.dumps(
        {'policy': {'_run_identity': {'runtime_id': 'old', 'generation': 1}}}))
    trial._rebind(tmp_path, 'new', 9)
    assert json.loads((tmp_path / 'bot.json').read_text())['policy']['_run_identity'] == {
        'runtime_id': 'new', 'generation': 9}
