"""owner 2026-11-29 (#5869): 設計上の dispatch 上限で保持した終端は confidence を下げる。"""
from pathlib import Path

from docich.hanjuku import month_audit as audit


class _State:
    def __init__(self):
        self.identity = {}
        self.observed = None

    def get(self, key, default=None):
        return {'identity': {}, 'observed': None}.get(key, default)


def _event(**over):
    base = {
        'kind': 'camp_recall_unconfirmed',
        'decision': 'retreat_recheck_unconfirmed',
        'reason_code': 'camp_recall_unconfirmed',
        'outcome': 'unconfirmed',
        'input_receipt_confirmed': True,
        'picker_closed': False,
        'steps': 6,
    }
    base.update(over)
    return base


def _confidence(tmp_path, event):
    Path(tmp_path, 'hanjuku_decisions.jsonl').write_text('', encoding='utf-8')
    record = audit._build_camp_incident(str(tmp_path), _State(), {}, event, 0.0)
    return record['confidence'], record['confidence_reasons']


def test_the_design_bound_terminal_is_medium_confidence(tmp_path):
    confidence, reasons = _confidence(tmp_path, _event())
    assert confidence == 'medium'
    assert reasons == ['dispatch_bound_reached']


def test_a_closed_picker_keeps_high_confidence(tmp_path):
    confidence, _ = _confidence(tmp_path, _event(picker_closed=True))
    assert confidence == 'high'


def test_an_unconfirmed_receipt_keeps_high_confidence(tmp_path):
    confidence, _ = _confidence(tmp_path, _event(input_receipt_confirmed=False))
    assert confidence == 'high'
