"""Owner 2026-12-24: a held A hurries the effect of a card."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.month_audit import BLIND_A_REVIEWED_DECISIONS

from .test_hanjuku_card_damage_gate import cards, memory


@pytest.mark.parametrize('chart, expected', [('1', [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]), ('0', [])])
def test_the_effect_of_a_selected_card_is_fast_forwarded(monkeypatch, chart, expected):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', chart)
    mem = memory(enemy_hp=32, soldiers=(0, 0))
    mem['battle']['card_flow'].update(stage='announce', selection_planned=True)
    assert p.card_list_step(cards(['ゼンマイン']), mem) == expected
    recorded = [r['decision'] for r in mem['_records'] if r['decision'] in BLIND_A_REVIEWED_DECISIONS]
    assert ('battle_card_fast_forward' in recorded) is bool(expected)
