"""Speedrun-only passive narration cadence."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

spec = importlib.util.spec_from_file_location(
    'hanjuku_speedrun_cadence_entry', ROOT / 'brains' / 'hanjuku_speedrun' / 'bot.py')
entry = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = entry
spec.loader.exec_module(entry)


def passive_text(phase):
    return {'phase': phase, 'screen_kind': 'text',
            'policy': {'event_text_watch': {'key': 'text:がめん', 'count': 1}}}


def test_counted_passive_event_text_reobserves_at_500_ms():
    for phase in ('concert', 'event', 'dialogue'):
        assert entry.observation_interval_ms(passive_text(phase), []) == 500


def test_unguarded_watch_is_required_and_non_text_keeps_default_cadence():
    assert entry.observation_interval_ms(
        {'phase': 'event', 'screen_kind': 'text', 'policy': {}}, []) == 1500
    assert entry.observation_interval_ms(
        {**passive_text('event'), 'screen_kind': 'unknown'}, []) == 1500
    assert entry.observation_interval_ms(passive_text('field'), []) == 1500
