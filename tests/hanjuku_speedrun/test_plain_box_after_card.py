"""A card that leaves only こうげき/たいきゃく is spent; do not look for its list (g1874 17:41:18, v2378)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from .test_boss_box_one_look import _policy
from .test_hanjuku_season_king_panel import FIXTURES


@pytest.mark.parametrize('switch, stage, spent', [('1', 'announce', True), ('0', 'announce', False),
                                                  ('1', 'list', False)])
def test_the_plain_box_proves_the_card(monkeypatch, switch, stage, spent):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', switch)
    policy = _policy('リースリング', enemy='スプリミョーネ', start_enemy_hp=544, enemy_hp=491, ally_hp=37,
                     castle='四季王城(北西)', cards_selected=['ダイチスイム'], planned_cards=['ダイチスイム'],
                     card_flow={'card': 'ダイチスイム', 'stage': stage, 'selection_planned': stage == 'announce'})
    actions, state = decide(read_png(FIXTURES / 'g1874-king-box-natural-high.png'),
                            {'policy': policy, 'phase': 'dialogue'})
    battle = state['policy']['battle']
    assert (battle['cards_used'] == ['ダイチスイム']) is spent
    if spent:
        assert [a['buttons'] for a in actions if a.get('type') == 'pad'][0] == ['a']
        assert battle.get('card_flow') is None and not battle['cards_unclassified']
