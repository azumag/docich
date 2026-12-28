"""Parse inventory-like text that is visibly shown by NetHack.

The parser never resolves an unidentified object to its hidden true identity.
It stores the description exactly as displayed and derives only presentation
hints (quantity, visible B/U/C word, equipped annotation, and a coarse category
hint from visible words).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


_ENTRY_RE = re.compile(r"^\s*([a-zA-Z$])\s*(?:-|\))\s+(.+?)\s*$")
_ENTRY_TAIL_RE = re.compile(r"^([a-zA-Z$])\s*(?:-|\))\s+(.+?)\s*$")
_OVERLAY_MARKERS = frozenset({
    "(end)", "Amulets", "Armor", "Coins", "Comestibles", "Gems", "Potions",
    "Rings", "Scrolls", "Spellbooks", "Tools", "Wands", "Weapons",
})
_QUANTITY_RE = re.compile(r"^(\d+)\s+(.+)$")

_EQUIPPED_MARKERS = (
    "weapon in hand",
    "being worn",
    "on left hand",
    "on right hand",
    "in quiver",
    "alternate weapon",
    "being used",
)

_CATEGORY_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("potion", ("potion",)),
    ("scroll", ("scroll",)),
    ("wand", ("wand",)),
    ("ring", ("ring",)),
    ("amulet", ("amulet",)),
    ("armor", ("armor", "mail", "cloak", "helmet", "helm", "boots", "gloves", "shield")),
    (
        "weapon",
        (
            "sword", "dagger", "axe", "spear", "bow", "arrow", "mace",
            "club", "whip", "blade", "dart", "crossbow bolt", "bolt",
            "javelin", "shuriken", "ya", "flint stone", "rock",
        ),
    ),
    (
        "food",
        (
            "ration", "food", "corpse", "tin", "apple", "orange", "melon",
            "carrot", "egg", "cream pie", "candy bar", "slime mold", "pancake",
            "fortune cookie", "lembas wafer", "banana", "kelp frond", "pear",
            "lump of royal jelly", "lumps of royal jelly",
            "eucalyptus leaf", "eucalyptus leaves",
            "clove of garlic", "cloves of garlic",
            "sprig of wolfsbane", "sprigs of wolfsbane", "potato",
        ),
    ),
    ("tool", ("lamp", "key", "pick-axe", "pickaxe", "mirror", "whistle", "bag", "box", "chest", "towel")),
    ("gem", ("gem", "stone")),
)


@dataclass(frozen=True)
class VisibleInventoryItem:
    letter: str
    description: str
    quantity: int | None
    buc: str
    equipped: bool
    unpaid: bool
    category_hint: str

    def public_dict(self) -> dict[str, object]:
        return {
            "letter": self.letter,
            "description": self.description,
            "quantity": self.quantity,
            "buc": self.buc,
            "equipped": self.equipped,
            "unpaid": self.unpaid,
            "category_hint": self.category_hint,
        }


def _visible_buc(description: str) -> str:
    lower = description.lower()
    for value in ("blessed", "uncursed", "cursed"):
        if re.search(rf"\b{value}\b", lower):
            return value
    return "unknown"


def _category_hint(description: str) -> str:
    lower = description.lower()
    for category, words in _CATEGORY_WORDS:
        if any(re.search(rf"\b{re.escape(word)}s?\b", lower) for word in words):
            return category
    return "unknown"


def _quantity(description: str) -> int | None:
    match = _QUANTITY_RE.match(description)
    if match:
        return int(match.group(1))
    # Singular articles are visibly a quantity of one, but avoid treating
    # proper names/descriptions without an article as known quantity.
    if re.match(r"^(?:an?|the)\s+", description, re.IGNORECASE):
        return 1
    return None


def _overlay_menu_column(lines: list[str]) -> int | None:
    """Find the fixed column of a right-hand tty inventory menu, if shown.

    NetHack's tty port keeps the map visible on the left when the inventory
    menu fits on the right.  Entries on those rows are therefore not anchored
    at the start of the captured line.  A column is trusted only when both
    entry-shaped rows and inventory furniture (a category header or ``(end)``)
    align there; aligned random map/prose text is not enough evidence.
    """
    entry_counts: dict[int, int] = {}
    marker_counts: dict[int, int] = {}
    for line in lines:
        for column in range(1, len(line)):
            if _ENTRY_TAIL_RE.match(line[column:]) is not None:
                entry_counts[column] = entry_counts.get(column, 0) + 1
            if line[column:].rstrip() in _OVERLAY_MARKERS:
                marker_counts[column] = marker_counts.get(column, 0) + 1
    columns = set(entry_counts) & set(marker_counts)
    if not columns:
        return None
    return min(
        columns,
        key=lambda column: (-entry_counts[column], -marker_counts[column], column),
    )


def _visible_item(letter: str, description: str) -> VisibleInventoryItem | None:
    if not description:
        return None
    lower = description.lower()
    return VisibleInventoryItem(
        letter=letter,
        description=description,
        quantity=_quantity(description),
        buc=_visible_buc(description),
        equipped=any(marker in lower for marker in _EQUIPPED_MARKERS),
        unpaid="unpaid" in lower,
        category_hint=_category_hint(description),
    )


def has_visible_inventory_overlay(text: str) -> bool:
    """True when tty inventory furniture is visibly overlaid beside the map."""
    return _overlay_menu_column(text.splitlines()) is not None


def parse_visible_inventory(text: str) -> tuple[VisibleInventoryItem, ...]:
    """Return only entries which visibly carry an inventory letter.

    Headers, prompts, status lines, and prose are ignored. Duplicate letters in
    one captured screen are ambiguous, so the first visible entry wins and the
    parser does not merge potentially different menu pages.
    """
    items: list[VisibleInventoryItem] = []
    seen: set[str] = set()
    lines = text.splitlines()
    overlay_column = _overlay_menu_column(lines)
    for raw_line in lines:
        match = _ENTRY_RE.match(raw_line)
        if match is None and overlay_column is not None and len(raw_line) > overlay_column:
            match = _ENTRY_TAIL_RE.match(raw_line[overlay_column:])
        if not match:
            continue
        letter, description = match.group(1), match.group(2).strip()
        if letter in seen:
            continue
        item = _visible_item(letter, description)
        if item is None:
            continue
        seen.add(letter)
        items.append(item)
    return tuple(items)


_HEALING_POTION_NAMES = (
    "potion of extra healing",
    "potion of full healing",
    "potion of healing",
)

_THROWABLE_RE = re.compile(
    r"\b(?:darts?|arrows?|ya|crossbow bolts?|bolts?|spears?|javelins?|shuriken|flint stones?|rocks?)\b",
    re.IGNORECASE,
)


def production_healing_potion(
    inventory: tuple[VisibleInventoryItem, ...],
) -> VisibleInventoryItem | None:
    for item in inventory:
        lower = item.description.lower()
        if (
            item.category_hint == "potion"
            and any(name in lower for name in _HEALING_POTION_NAMES)
            and item.buc != "cursed"
            and not item.unpaid
        ):
            return item
    return None


def production_throwable_item(
    inventory: tuple[VisibleInventoryItem, ...],
) -> VisibleInventoryItem | None:
    for item in inventory:
        lower = item.description.lower()
        if (
            item.category_hint == "weapon"
            and _THROWABLE_RE.search(lower)
            and "weapon in hand" not in lower
            and "alternate weapon" not in lower
            and item.buc != "cursed"
            and not item.unpaid
        ):
            return item
    return None


def inventory_public_summary(items: tuple[VisibleInventoryItem, ...]) -> list[dict[str, object]]:
    return [item.public_dict() for item in items]
