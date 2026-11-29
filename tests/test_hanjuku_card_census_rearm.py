"""#5904/#5907: 章で無効化された全所持読みを、予約が期限超過なら月1回だけ再武装する。"""
from pathlib import Path

from docich.hanjuku.flows import card_census as flow
from docich.hanjuku.strategy import card_census


def _mem(month="16-10", chapter=7, **extra):
    mem = {"chapter": chapter, "month": month,
           "card_census_disabled": {"chapter": chapter, "reason": "observation_limit",
                                    "streak": 2},
           "card_census_due": {"month": "16-3", "overdue": True,
                               "reason": "unreadable_card_loop"}}
    mem.update(extra)
    return mem


def test_demand_rearms_a_disabled_chapter_once_per_month():
    mem = _mem()
    card_census.demand(mem, "unreadable_card_loop")
    assert 'card_census_disabled' not in _flow(mem)
    assert _flow(mem).get("card_census_rearm") == "16-10"
    _flow(mem)["card_census_disabled"] = {"chapter": 7, "reason": "observation_limit"}
    card_census.demand(mem, "unreadable_card_loop")
    assert 'card_census_disabled' in _flow(mem)


def test_an_overdue_reservation_rearms_but_holds_the_start():
    mem = _mem()
    due = dict(_flow(mem)["card_census_due"])
    assert flow._rearm_overdue(mem, due) is True
    assert 'card_census_disabled' not in _flow(mem)
    assert _flow(mem).get("card_census_rearm_hold") == "16-10"


def test_a_reservation_that_is_not_overdue_keeps_the_chapter_disabled():
    mem = _mem()
    due = {"month": "16-10", "overdue": False, "reason": "unreadable_card_loop"}
    assert flow._rearm_overdue(mem, due) is False
    assert _flow(mem).get("card_census_disabled")
    assert 'card_census_rearm_hold' not in _flow(mem)


def test_an_active_chapter_is_not_touched():
    mem = _mem()
    _flow(mem).pop("card_census_disabled")
    assert flow._rearm_overdue(mem, dict(_flow(mem)["card_census_due"])) is False


def test_the_unreadable_card_loop_also_asks_for_the_rearm():
    source = Path("src/docich/hanjuku/flows/deploy.py").read_text(encoding="utf-8")
    assert "card_census_booking.demand(mem, 'unreadable_card_loop')" in source

from docich.hanjuku.state.regions import flow as _flow
