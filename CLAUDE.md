# GroceryAgent

## Purpose
Standalone agent for grocery receipt OCR, budget tracking, and price history. Called by sms-assistant via subprocess bridge. MenuBuilder is the primary consumer of its output data.

## Architecture

```
sms-assistant (Python 3.9)
  → detects receipt image (caption keyword or lightweight Vision check + confirmation)
  → calls groceryagent_bridge.py (subprocess — Python version boundary)
      → receipt_parser.py (Python 3.12)
          → Claude Vision OCR
          → updates grocery_budget_status.json
          → updates price_history.json
          → returns reply text for Keanu outbox
```

## Data Files
- **Budget**: `~/Dropbox/LLMContext/Personal/grocery_budget_status.json`
- **Price history**: `~/Dropbox/LLMContext/Personal/price_history.json`
- **Inventory**: `~/Dropbox/LLMContext/cooking/inventory.md` (future — v2)

## Scripts
- `receipt_parser.py` — main OCR agent. Standalone: `python3 receipt_parser.py <image_path>`
- `test_receipt_parser.py` — eval harness for prompt iteration. Usage: `python3 test_receipt_parser.py <image_path>`

## Python
- Requires Python 3.12
- venv at `.venv/` — `source .venv/bin/activate`
- Install: `pip install anthropic`

## SMS Bridge (sms-assistant — handoff)
- `groceryagent_bridge.py` lives in `/Users/Shared/sms-assistant/` — subprocess bridge mirroring `menubuilder_bridge.py`
- Image routing in Keanu:
  - Caption contains receipt keyword ("receipt", "kroger", "costco", "grocery") → call bridge directly, no confirmation
  - No caption → lightweight Vision check ("is this a grocery receipt? yes/no only") → if yes, ask user "Looks like a grocery receipt — want me to process it?" → pending state → yes/no reply
- See `sms_handoff.md` for full implementation notes

## Budget Logic
- Monthly budget: $800
- **Reset**: auto-detected in `receipt_parser.py` when `as_of.month != today.month` — resets `grocery_spent_to_date` before accumulating
- **Meal planning fallback**: MenuBuilder step 4 checks `as_of.month != today.month` — if stale, treats full $800 as available
- **Manual update**: tell Claude in a GroceryAgent or MenuBuilder session ("spent $X at Kroger") — Claude updates JSON directly

## Price History
- `price_history.json` accumulates price-per-item observations from every receipt
- Future: MenuBuilder uses this to estimate meal cost per serving from `ingredients` array in `recipe_metadata.json`
- Needs several months of data before averages are meaningful

## Inventory Updates (v2)
- Receipt parser will append new items to `inventory.md` after budget + price history are stable
- Requires parsing inventory.md sections (Produce, Dairy, Pantry Staples, Proteins)
