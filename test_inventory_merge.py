#!/usr/bin/env python3
"""
Unit tests for inventory matching in receipt_parser.py (no API calls, no file I/O).

Usage: python3 -m unittest test_inventory_merge -v
"""

import unittest

from receipt_parser import _parse_quantity, canonical_key, merge_into_inventory, normalize_unit

TODAY = "2026-12-15"


def inv(*entries):
    return {"last_updated": "", "items": [dict(e) for e in entries]}


def entry(name, qty, unit, **extra):
    return {"name": name, "quantity": qty, "unit": unit, "category": "Produce", "subcategory": "", **extra}


def receipt_item(name, quantity):
    return {"name": name, "quantity": quantity, "price": 1.0, "category": "Produce"}


class TestCanonicalKey(unittest.TestCase):
    def test_word_order(self):
        self.assertEqual(canonical_key("corn baby"), canonical_key("baby corn"))
        self.assertEqual(canonical_key("parsley italian"), canonical_key("italian parsley"))
        self.assertEqual(canonical_key("pear bartlett"), canonical_key("bartlett pears"))

    def test_apostrophes(self):
        self.assertEqual(canonical_key("murray's cheese"), canonical_key("murrays cheese"))

    def test_brands_and_qualifiers(self):
        base = canonical_key("blueberries")
        for name in ["private selection blueberries", "fresh blueberries", "fresh nature blueberries",
                     "nature's blueberries", "fresh thyme farm blueberries", "fresh market blueberries"]:
            self.assertEqual(canonical_key(name), base, name)
        self.assertEqual(canonical_key("organic lemons"), canonical_key("lemon"))

    def test_plurals(self):
        self.assertEqual(canonical_key("tortillas"), canonical_key("tortilla"))
        self.assertEqual(canonical_key("tomatoes"), canonical_key("tomato"))
        self.assertEqual(canonical_key("peaches"), canonical_key("peach"))
        self.assertEqual(canonical_key("strawberries"), canonical_key("strawberry"))
        self.assertEqual(canonical_key("asparagus"), "asparagus")
        self.assertEqual(canonical_key("hummus"), "hummus")

    def test_generic_names_are_empty(self):
        for name in ["kroger item", "kroger brand item", "grocery item", "item", "", "(item 3)"]:
            self.assertEqual(canonical_key(name), "", name)

    def test_placeholder_suffix_removed(self):
        self.assertEqual(canonical_key("kroger chicken (item 1)"), "chicken")


class TestUnits(unittest.TestCase):
    def test_parse_strips_price_annotation(self):
        self.assertEqual(_parse_quantity("0.18 lb @ $3.49/lb"), (0.18, "lb"))
        self.assertEqual(_parse_quantity("2 ct"), (2.0, "ct"))
        self.assertEqual(_parse_quantity(""), (1, "ea"))

    def test_normalize(self):
        for u in ["ct", "ea", "each", "pc", "pcs", "pieces"]:
            self.assertEqual(normalize_unit(u), "ea", u)
        self.assertEqual(normalize_unit("lbs"), "lb")
        self.assertEqual(normalize_unit("lb @ $3.49/lb"), "lb")
        self.assertEqual(normalize_unit("oz"), "oz")
        self.assertEqual(normalize_unit("bottles"), "bottle")


class TestMerge(unittest.TestCase):
    def test_restock_across_name_and_unit_variants(self):
        inventory = inv(entry("lemons", 7, "ea"))
        merge_into_inventory(inventory, [receipt_item("organic lemons", "6 ct")], TODAY)
        self.assertEqual(len(inventory["items"]), 1)
        e = inventory["items"][0]
        self.assertEqual((e["name"], e["quantity"], e["unit"]), ("lemons", 13, "ea"))
        self.assertEqual(e["last_restocked"], TODAY)

    def test_zeroed_entry_takes_receipt_unit(self):
        inventory = inv(entry("avocados", 0, "lb"))
        merge_into_inventory(inventory, [receipt_item("avocados", "10 ct")], TODAY)
        self.assertEqual(len(inventory["items"]), 1)
        e = inventory["items"][0]
        self.assertEqual((e["quantity"], e["unit"]), (10, "ea"))

    def test_nonzero_unit_mismatch_warns_and_does_not_stamp(self):
        inventory = inv(entry("ground beef", 2, "lb"))
        warnings = merge_into_inventory(inventory, [receipt_item("ground beef", "1 pkg")], TODAY)
        e = inventory["items"][0]
        self.assertEqual((e["quantity"], e["unit"]), (2, "lb"))
        self.assertNotIn("last_restocked", e)
        self.assertEqual(len(warnings), 1)

    def test_generic_line_skipped(self):
        inventory = inv()
        warnings = merge_into_inventory(inventory, [receipt_item("kroger item", "1")], TODAY)
        self.assertEqual(inventory["items"], [])
        self.assertEqual(len(warnings), 1)

    def test_curated_name_never_renamed(self):
        inventory = inv(entry("Costco chicken breast packages", 2, "packages"))
        merge_into_inventory(inventory, [receipt_item("kirkland signature chicken breast package", "1 pk")], TODAY)
        self.assertEqual(len(inventory["items"]), 1)
        e = inventory["items"][0]
        self.assertEqual(e["name"], "Costco chicken breast packages")
        self.assertEqual(e["quantity"], 3)
        self.assertEqual(e["unit"], "packages")

    def test_restock_prefers_nonzero_duplicate(self):
        inventory = inv(entry("blueberries", 0, "ea"), entry("fresh blueberries", 2, "ea"))
        merge_into_inventory(inventory, [receipt_item("blueberries", "1 ct")], TODAY)
        self.assertEqual([e["quantity"] for e in inventory["items"]], [0, 3])

    def test_new_item_appended_with_normalized_unit(self):
        inventory = inv(entry("lemons", 0, "ea"))
        merge_into_inventory(inventory, [receipt_item("broccoli crowns", "0.18 lb @ $3.49/lb")], TODAY)
        self.assertEqual(len(inventory["items"]), 2)
        e = inventory["items"][1]
        self.assertEqual((e["name"], e["quantity"], e["unit"]), ("broccoli crowns", 0.18, "lb"))
        self.assertEqual(e["date_added"], TODAY)

    def test_two_lines_same_receipt_merge(self):
        inventory = inv()
        merge_into_inventory(inventory, [receipt_item("limes", "3 ct"), receipt_item("lime", "2 ea")], TODAY)
        self.assertEqual(len(inventory["items"]), 1)
        self.assertEqual(inventory["items"][0]["quantity"], 5)


if __name__ == "__main__":
    unittest.main()
