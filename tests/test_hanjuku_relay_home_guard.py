"""第3話の中継が前線将軍を本城へ引き戻さないこと（v2046）。

Live g1659 2026-12-16 (chapter 3): ゼウス captured コラダイン, then the
interim relay ordered him コラダイン -> アルマムーン as staging for the next
target, コラダイン fell undefended, and the retake cycle repeated (month
4-9: 27 losses). コラダイン has a direct measured leg to イーピヨル, so its
spares belong in waves against イーピヨル, not walking home. Chapter 12's
relay already had this home-hop guard; the general legs_constrained relay
now mirrors it. A donor with no direct attack (パタゴーヌ) still relays
through アルマムーン, which is the only leg to グリン/コラダイン.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy


@pytest.fixture(autouse=True)
def mechanical(monkeypatch):
    # Production default: the legacy speedrun chart is abolished and orders
    # are taken mechanically (conftest turns it on for the legacy suite).
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def ch3_memory(koladaine):
    return {'chapter': 3, 'month': '4-9', 'tick': 1000, '_records': [], 'lost': [],
            'captured': ['パタゴーヌ', 'メガパタ', 'コラダイン'],
            'garrison': {'アルマムーン': ['どうし'],
                         'パタゴーヌ': ['ココット', 'ソーピニヨン'],
                         'メガパタ': ['キャンディー'],
                         'コラダイン': list(koladaine)},
            'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}, 'card_stock': {}}


def candidates(mem):
    return list(policy.interim_candidates(mem).values())


def test_a_front_spare_that_can_attack_directly_is_not_relayed_home():
    orders = candidates(ch3_memory(['ゼウス', 'ミュスカデ', 'ピオーネ']))
    # コラダインの余剰は本城へ戻らず、イーピヨルへの波状攻撃に残る。
    assert not [o for o in orders if o.get('interim_relay') is True
                and o.get('source') == 'コラダイン'
                and o.get('target') == 'アルマムーン']
    assert any(o.get('purpose') == 'attack' and o.get('source') == 'コラダイン'
               and o.get('target') == 'イーピヨル'
               and o.get('general') in {'ゼウス', 'ミュスカデ', 'ピオーネ'}
               for o in orders)


def test_a_rear_spare_with_no_direct_attack_still_relays_through_home():
    orders = candidates(ch3_memory(['ゼウス', 'ミュスカデ']))
    # パタゴーヌからはどの敵城へも直接行けないため、アルマムーン経由の
    # 中継（グリンへの攻撃段取り）は従来どおり出る。
    assert any(o.get('interim_relay') is True and o.get('source') == 'パタゴーヌ'
               and o.get('target') == 'アルマムーン' for o in orders)
