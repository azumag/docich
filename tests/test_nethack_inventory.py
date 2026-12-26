from __future__ import annotations

import unittest

from docich.nethack_inventory import (
    parse_visible_inventory,
    production_healing_potion,
    production_throwable_item,
)


class TestVisibleInventory(unittest.TestCase):
    def test_parses_visible_letters_without_resolving_hidden_identity(self) -> None:
        text = """
Weapons
 a - a blessed +1 long sword (weapon in hand)
Comestibles
 b - 2 uncursed food rations
Potions
 c - a potion called cloudy
Scrolls
 d - an unpaid scroll labeled ELBIB YLOH
HP:10(10) Dlvl:2
"""
        items = parse_visible_inventory(text)
        self.assertEqual([item.letter for item in items], ["a", "b", "c", "d"])

        sword, food, potion, scroll = items
        self.assertEqual(sword.buc, "blessed")
        self.assertTrue(sword.equipped)
        self.assertEqual(sword.quantity, 1)
        self.assertEqual(sword.category_hint, "weapon")

        self.assertEqual(food.quantity, 2)
        self.assertEqual(food.buc, "uncursed")
        self.assertEqual(food.category_hint, "food")

        self.assertEqual(potion.description, "a potion called cloudy")
        self.assertEqual(potion.buc, "unknown")
        self.assertEqual(potion.category_hint, "potion")
        # No hidden true identity field exists by contract.
        self.assertNotIn("true_identity", potion.public_dict())

        self.assertTrue(scroll.unpaid)
        self.assertEqual(scroll.category_hint, "scroll")

    def test_ignores_headers_prompts_and_duplicate_letters(self) -> None:
        text = """
Inventory:
 a - a dagger
What do you want to use? [a-z ?*]
 a - a second impossible duplicate
 --More--
"""
        items = parse_visible_inventory(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].description, "a dagger")

    def test_healing_potion_requires_visible_true_name(self) -> None:
        items = parse_visible_inventory(
            "a - a potion called cloudy\n"
            "b - an uncursed potion of healing\n"
            "c - a cursed potion of extra healing\n"
        )
        chosen = production_healing_potion(items)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen.letter, "b")
        self.assertIsNone(production_healing_potion(items[:1]))

    def test_throwable_requires_projectile_and_rejects_melee_weapon_in_hand(self) -> None:
        items = parse_visible_inventory(
            "a - a +1 long sword (weapon in hand)\n"
            "b - 30 +2 darts (at the ready)\n"
            "c - 10 +0 arrows (in quiver)\n"
        )
        chosen = production_throwable_item(items)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen.letter, "b")
        self.assertIsNone(production_throwable_item(items[:1]))

    def test_unknown_visible_description_stays_unknown(self) -> None:
        items = parse_visible_inventory(" z - a mysterious object\n")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].category_hint, "unknown")
        self.assertEqual(items[0].buc, "unknown")


    def test_parses_right_hand_inventory_overlay_beside_the_map(self) -> None:
        text = (
            "                               Coins\n"
            "                               $ - 2 gold pieces\n"
            "              -------          Weapons\n"
            "              |.....|          a - a +1 long sword (weapon in hand)\n"
            "              |.....-    ..... b - a +0 dagger (alternate weapon; not wielded)\n"
            "              |.....|          Armor\n"
            "              |.....|          c - an uncursed +3 small shield (being worn)\n"
            "              |....$|          Comestibles\n"
            " -------     #...@d.|          d - an uncursed food ration\n"
            " |.....$######-----.-          (end)\n"
        )
        items = parse_visible_inventory(text)
        self.assertEqual([item.letter for item in items], ["$", "a", "b", "c", "d"])
        self.assertEqual(items[-1].description, "an uncursed food ration")
        self.assertEqual(items[-1].category_hint, "food")

    def test_overlay_column_may_touch_the_map_without_a_blank_separator(self) -> None:
        prefix = "---------------#---------------"
        self.assertEqual(len(prefix), 31)
        text = (
            prefix + "Weapons\n"
            + prefix + "a - a food ration\n"
            + prefix + "(end)\n"
        )
        items = parse_visible_inventory(text)
        self.assertEqual([item.letter for item in items], ["a"])
        self.assertEqual(items[0].category_hint, "food")

    def test_unaligned_map_text_is_not_invented_as_inventory(self) -> None:
        text = (
            "---------     x - not a menu entry\n"
            "|.....|       y - also not a menu entry\n"
        )
        self.assertEqual(parse_visible_inventory(text), ())


if __name__ == "__main__":
    unittest.main()
