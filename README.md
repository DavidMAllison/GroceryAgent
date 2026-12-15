# GroceryAgent

Grocery receipt OCR agent. Reads a photo of a receipt with Claude Vision, then updates the monthly grocery budget, price history, and the shared kitchen inventory used by MenuBuilder for meal planning.

It is called by the sms-assistant (iMessage) bot through a subprocess bridge, and can also be run standalone.

## Usage

```bash
source .venv/bin/activate
python3 receipt_parser.py /path/to/receipt.jpg
```

Output is JSON on stdout:

- Success: `{"receipt": {...}, "budget": {...}, "inventory_warnings": [...], "reply": "..."}`
- Not a receipt: `{"error": "not a receipt", "reply": "..."}`

Requires Python 3.12, the `anthropic` package, and `ANTHROPIC_API_KEY` in the environment.

## What a receipt updates

| File | What changes |
|---|---|
| `/Users/Shared/grocery/grocery_budget_status.json` | Monthly spend and remaining budget (resets on a new month) |
| `/Users/Shared/grocery/price_history.json` | One price observation per line item |
| `/Users/Shared/cooking-state/inventory.json` | Items restocked or added (shared with MenuBuilder) |

## Inventory matching

Receipt lines are matched to existing inventory entries so restocks don't create duplicates:

- **Names** match on a canonical key: lowercase, no apostrophes, store brands and qualifiers (Kroger, Private Selection, organic, fresh, package) removed, singular, words sorted. "organic lemons" matches "lemons"; "corn baby" matches "baby corn".
- **Units** are normalized before comparing (ct/ea/pc -> ea, lb/lbs -> lb). Price annotations like "@ $3.49/lb" are dropped.
- **Existing names are never renamed.** An entry at 0 takes the receipt's unit; a nonzero entry in a different unit is left alone and reported in `inventory_warnings`.
- **Placeholder lines** ("kroger item", "grocery item") are skipped.
- **Costco chicken:** on Costco receipts, a package of chicken breasts or boneless skinless thighs adds 6 meal portions to the matching curated entry.

## Files

- `receipt_parser.py` — the agent: OCR prompt, budget, price history, inventory merge
- `test_inventory_merge.py` — unit tests for inventory matching (no API calls): `python3 -m unittest test_inventory_merge -v`
- `test_receipt_parser.py` — eval harness for OCR prompt iteration against a real receipt image: `python3 test_receipt_parser.py <image> [--raw]`
- `sms_handoff.md` — implementation notes for the sms-assistant bridge
- `CLAUDE.md` — detailed project notes and testing workflow

Test receipt images go in `test_receipts/` (gitignored).
