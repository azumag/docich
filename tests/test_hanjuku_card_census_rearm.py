"""#5904/#5907: 出撃確定の切り札が読めない経路で、章の全所持読みを再武装する。"""
from pathlib import Path

from docich.hanjuku.strategy import card_census


def test_demand_rearms_a_disabled_chapter_once_per_month():
    mem = {"chapter": 7, "month": "16-10",
           "card_census_disabled": {"chapter": 7, "reason": "observation_limit"}}
    card_census.demand(mem, "unreadable_card_loop")
    assert "card_census_disabled" not in mem
    assert mem.get("card_census_rearm") == "16-10"
    # The same month never re-arms twice (the same-month abort marker stands).
    mem["card_census_disabled"] = {"chapter": 7, "reason": "observation_limit"}
    card_census.demand(mem, "unreadable_card_loop")
    assert "card_census_disabled" in mem


def test_the_unreadable_card_loop_asks_for_the_rearm():
    source = Path("src/docich/hanjuku/flows/deploy.py").read_text(encoding="utf-8")
    assert "card_census_booking.demand(mem, 'unreadable_card_loop')" in source
