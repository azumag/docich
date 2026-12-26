"""Conservative food selection for the production NetHack hunger policy.

Issue #2806 needs a production path from a *visible* inventory snapshot to an
edible item.  Keep that choice separate from inventory probing/action dispatch
so hidden identity is never inferred and the caller can remain fail-closed.
"""
from __future__ import annotations

from .nethack_inventory import VisibleInventoryItem

# Only descriptions whose visible identity is safe without freshness/species
# knowledge.  Eggs, tins, and ordinary aging corpses deliberately stay out:
# those need additional context before production may consume them.  Lichen
# and lizard corpses are the documented non-rotting exceptions.
# (visible identity, nutrition) in NetHack 3.6.7 objects.c/monst.c terms.
# The numeric value is only a preference rank; safety still comes solely from
# the visible identity, never from guessed object type or freshness.
_SAFE_VISIBLE_FOODS = (
    ("food ration", 800),
    ("lembas wafer", 800),
    ("cram ration", 600),
    ("k-ration", 400),
    ("c-ration", 300),
    ("slime mold", 250),
    ("pancake", 200),
    ("lump of royal jelly", 200),
    ("lumps of royal jelly", 200),
    ("lichen corpse", 200),
    ("melon", 100),
    ("cream pie", 100),
    ("candy bar", 100),
    ("orange", 80),
    ("banana", 80),
    ("apple", 50),
    ("pear", 50),
    ("carrot", 50),
    ("sprig of wolfsbane", 40),
    ("sprigs of wolfsbane", 40),
    ("clove of garlic", 40),
    ("cloves of garlic", 40),
    ("fortune cookie", 40),
    ("lizard corpse", 40),
    ("kelp frond", 30),
    ("eucalyptus leaf", 30),
    ("eucalyptus leaves", 30),
)


def production_food_item(
    inventory: tuple[VisibleInventoryItem, ...],
) -> VisibleInventoryItem | None:
    """Choose only a visibly identified, unpaid, conservative food item.

    Inventory letters and identities come exclusively from the rendered
    inventory.  Unknown food, corpses, eggs, tins, and unpaid goods are not
    guessed through; returning ``None`` is the intended fail-closed result.
    """
    best = None
    best_nutrition = -1
    for item in inventory:
        if item.unpaid or item.category_hint != "food":
            continue
        description = item.description.lower()
        for word, nutrition in _SAFE_VISIBLE_FOODS:
            if word in description and nutrition > best_nutrition:
                best = item
                best_nutrition = nutrition
                break
    return best
