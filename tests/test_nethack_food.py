from docich.nethack_food import production_food_item
from docich.nethack_inventory import parse_visible_inventory


def items(*lines: str):
    return parse_visible_inventory("\n".join(lines) + "\n")


def test_prefers_first_visibly_safe_paid_food():
    inventory = items(
        "a - a newt corpse",
        "b - an uncursed food ration",
        "c - an apple",
    )
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "b"


def test_rejects_unpaid_food():
    inventory = items("f - an uncursed food ration (unpaid, 45 zorkmids)")
    assert production_food_item(inventory) is None


def test_rejects_food_needing_extra_safety_context():
    inventory = items(
        "a - a newt corpse",
        "b - an egg",
        "c - a tin",
    )
    assert production_food_item(inventory) is None


def test_does_not_guess_unknown_item_identity():
    inventory = items("x - a gray stone")
    assert production_food_item(inventory) is None


def test_accepts_simple_visible_fruit():
    inventory = items("q - a carrot")
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "q"


def test_accepts_starting_foods_that_were_not_categorized_as_food():
    inventory = items(
        "b - an uncursed candy bar",
        "c - an uncursed cream pie",
        "d - 2 uncursed slime molds",
        "e - a clove of garlic",
        "f - a sprig of wolfsbane",
    )
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "d"


def test_accepts_plural_starting_foods_and_other_allowlisted_visible_foods():
    inventory = items(
        "b - 2 uncursed sprigs of wolfsbane",
        "c - 3 uncursed cloves of garlic",
        "d - an uncursed pear",
        "e - 2 lumps of royal jelly",
        "f - 2 eucalyptus leaves",
    )
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "e"
    assert production_food_item(inventory[:3]) is not None
    assert production_food_item(inventory[:3]).letter == "d"


def test_accepts_visible_lichen_corpse_but_not_other_corpses():
    inventory = items(
        "a - a newt corpse",
        "b - a lichen corpse",
        "c - a lizard corpse",
    )
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "b"
    assert production_food_item(items("a - a newt corpse")) is None



def test_prefers_more_nutritious_safe_food_regardless_of_inventory_order():
    inventory = items(
        "a - an apple",
        "b - an uncursed food ration",
    )
    chosen = production_food_item(inventory)
    assert chosen is not None
    assert chosen.letter == "b"
