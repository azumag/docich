"""Boss-entry resource accounting treats measured egg rows by their real state."""
from docich.hanjuku import month_audit as audit
from docich.hanjuku.state import egg_memory


def _metric(**extra):
    metric = {"ally_hp": 0, "enemy_hp": 10, "egg_uses": 3,
              "egg_uses_ledger": 3, "egg_uses_source": "ledger"}
    metric.update(extra)
    return metric


def test_a_known_absent_egg_is_not_counted_as_remaining():
    resources = audit._battle_resources({"observed_metric": _metric(egg_absent_known=True)})
    assert resources["egg_uses"] == 0
    assert "egg" not in resources["resources"]


def test_a_ledger_only_egg_still_counts_as_remaining():
    resources = audit._battle_resources({"observed_metric": _metric()})
    assert resources["egg_uses"] == 1
    assert "egg" in resources["resources"]


def test_the_rotten_egg_row_is_a_usable_zombie_egg():
    mem = {'egg_uses': {'ブラウニー': 4}}
    egg_memory.observe(mem, 'ブラウニー', egg=egg_memory.ROTTEN, uses=4,
                       present=True, source=egg_memory.STATUS)

    assert egg_memory.ROTTEN == 'くさってる'
    assert audit._boss_entry_eggs(mem, 'ブラウニー') == (4, 'egg_uses_ledger')
