"""docich#5754: auxiliary sections are stubbed only inside the headroom band."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    'collect_diagnostics', ROOT / 'ops/vm_actions/collect_diagnostics.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def _payload(extra_bytes):
    return {
        'meta': {'schema': 1},
        'corners': {'retro_corner': {}},
        'soren91_drop_profile': {'profileStatus': 'ok', 'pad': 'x' * extra_bytes},
        'stream_title_attempts': {'attempts': [{'title': 'y' * extra_bytes}]},
        'opencode_session_attribution': {'rows': ['z' * extra_bytes]},
        'opencode_retention': {'entries': ['w' * extra_bytes]},
    }


def _run(payload):
    text = module.json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return module._headroom_compact_budget(payload, text, trim_arrays=True), payload


def test_aux_sections_are_stubbed_when_the_envelope_is_in_the_band():
    _, payload = _run(_payload(12000))
    for key in module.HEADROOM_AUX_SECTIONS:
        assert payload[key] == {'status': 'output_omitted',
                                'reason': 'headroom_compact'}


def test_aux_sections_survive_a_small_envelope():
    _, payload = _run(_payload(10))
    assert payload['soren91_drop_profile']['profileStatus'] == 'ok'
    assert payload['stream_title_attempts']['attempts']