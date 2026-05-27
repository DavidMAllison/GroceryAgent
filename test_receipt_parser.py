#!/usr/bin/env python3
"""
test_receipt_parser.py - Eval harness for receipt_parser.py

Usage: python3 test_receipt_parser.py <image_path>

Runs the parser and prints a readable breakdown of the output.
Use this to iterate on the OCR prompt against real receipts.
Budget and price_history files ARE updated on each run.
"""

import sys
import json
import subprocess
from pathlib import Path


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 test_receipt_parser.py <image_path>")
        sys.exit(1)

    image_path = sys.argv[1]

    if not Path(image_path).exists():
        print(f"Error: file not found: {image_path}")
        sys.exit(1)

    print(f"Parsing: {image_path}")
    print("-" * 60)

    result = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "receipt_parser.py"), image_path],
        capture_output=True,
        text=True,
    )

    if result.stderr:
        print(f"STDERR:\n{result.stderr}")

    if not result.stdout.strip():
        print("No output from parser.")
        sys.exit(1)

    try:
        output = json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"Parser returned non-JSON:\n{result.stdout}")
        sys.exit(1)

    if "error" in output:
        print(f"Parser error: {output['error']}")
        if "reply" in output:
            print(f"Keanu reply: {output['reply']}")
        sys.exit(0)

    receipt = output.get("receipt", {})
    budget = output.get("budget", {})

    # Receipt summary
    print(f"Store  : {receipt.get('store', 'Unknown')}")
    print(f"Date   : {receipt.get('date', 'Unknown')}")
    print(f"Total  : ${receipt.get('total', 0):.2f}")
    print(f"Items  : {len(receipt.get('items', []))}")
    print()

    # Item breakdown
    print("ITEMS:")
    by_category = {}
    for item in receipt.get("items", []):
        cat = item.get("category", "Other")
        by_category.setdefault(cat, []).append(item)

    for cat, items in sorted(by_category.items()):
        print(f"  {cat}:")
        for item in items:
            qty = f" ({item['quantity']})" if item.get("quantity") else ""
            print(f"    {item['name']}{qty} — ${item.get('price', 0):.2f}")

    print()

    # Budget update
    print("BUDGET:")
    print(f"  Spent this month : ${budget.get('grocery_spent_to_date', 0):.2f}")
    print(f"  Remaining        : ${budget.get('grocery_remaining', 0):.2f}")
    print(f"  Suggested/week   : ${budget.get('suggested_weekly_spend', 0):.2f}")
    print(f"  Week             : {budget.get('week_number')}/{budget.get('weeks_in_month')}")
    print()

    # Keanu reply
    print("KEANU REPLY:")
    print(f"  {output.get('reply', '')}")
    print()

    # Raw JSON (for debugging prompt issues)
    if "--raw" in sys.argv:
        print("RAW JSON:")
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
