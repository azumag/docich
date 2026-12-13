"""A bot version change drops persisted transient battle-menu holds.

g1190 chapter 9 2026-11-15: a legacy ``orphan_battle_menu`` from an older
version kept holding a battle fade after resume and the run hit input_stalled.
"""
from pathlib import Path

from docich.hanjuku_bot import decide
from docich.hanjuku_pixels import read_png

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'tests' / 'fixtures' / 'hanjuku' / 'g1190-ch9-nebaneba-battle-menu.png'

LEGACY = {'identity': None, 'attempts': 3, 'unconfirmed': True}


def state(version):
    return {'bot_version': version,
            'policy': {'chapter': 9, 'month': '55-3', 'name': {'done': True},
                       'orphan_battle_menu': dict(LEGACY)}}


def test_an_older_versions_orphan_flow_is_dropped_and_the_attack_is_sent():
    actions, result = decide(read_png(MENU), state('hanjuku-chart-v858-old'))
    assert actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]
    assert result['_records'][-1]['decision'] == 'battle_menu_plain_command'
    assert result['policy']['orphan_battle_menu'].get('plain_command') is True


GRAY = ROOT / 'tests' / 'fixtures' / 'hanjuku' / 'g741-orphan-menu-8819.png'


def gray_state(version):
    return {'bot_version': version,
            'policy': {'chapter': 9, 'month': '55-3', 'name': {'done': True},
                       'orphan_battle_menu': dict(LEGACY)}}


def test_the_same_version_keeps_its_persisted_hold():
    from docich.hanjuku_bot import BOT_VERSION
    actions, _ = decide(read_png(GRAY).resized(), gray_state(BOT_VERSION))
    assert actions == []          # the exhausted gray-menu hold is kept


def test_an_older_version_reopens_the_gray_menu_budget_once():
    actions, _ = decide(read_png(GRAY).resized(), gray_state('hanjuku-chart-v858-old'))
    assert actions and actions[0]['buttons'] == ['b']   # a fresh bounded close


def override_state(version):
    return {'bot_version': version,
            'policy': {'chapter': 9, 'month': '55-3', 'name': {'done': True},
                       'plan': {'card_override': {'A:aaaa:empty': [],
                                                  'A:aaaa:kept': ['イッテツーン']}}}}


def _overrides(result):
    return (result['policy'].get('plan') or {}).get('card_override') or {}


def test_an_older_versions_empty_card_override_is_dropped():
    """docich#6789: a stale empty override from the deleted cardless
    escalation would read as "no cards wanted" and defeat the empty-kit
    cancel, so a version change drops it while keeping real overrides."""
    _, result = decide(read_png(MENU), override_state('hanjuku-chart-v1928-old'))
    overrides = _overrides(result)
    assert 'A:aaaa:empty' not in overrides
    assert overrides.get('A:aaaa:kept') == ['イッテツーン']


def test_the_same_version_keeps_an_empty_override_untouched():
    from docich.hanjuku_bot import BOT_VERSION
    _, result = decide(read_png(MENU), override_state(BOT_VERSION))
    assert 'A:aaaa:empty' in _overrides(result)
