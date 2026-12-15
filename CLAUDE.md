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
          → updates /Users/Shared/cooking-state/inventory.json
          → returns reply text for Keanu outbox
```

## Data Files
- **Budget**: `/Users/Shared/grocery/grocery_budget_status.json`
- **Price history**: `/Users/Shared/grocery/price_history.json`
- **Inventory**: `/Users/Shared/cooking-state/inventory.json` (MenuBuilder's canonical inventory path, per its `config.json`)

`/Users/Shared/grocery` is a symlink to `Dropbox/LLMContext/Personal/grocery` (in the primary user's home), which is `chmod 775` so the bot service account (Keanu) can write to it — same pattern as `/Users/Shared/cooking`. `Path.home()` does not work here: the parser runs as the bot account via the sms-assistant bridge, so `Path.home()` resolves to the bot's home directory, not the primary user's.

## Scripts
- `receipt_parser.py` — main OCR agent. Standalone: `python3 receipt_parser.py <image_path>`
- `test_receipt_parser.py` — eval harness for prompt iteration. Usage: `python3 test_receipt_parser.py <image_path>`
- `test_inventory_merge.py` — unit tests for inventory matching (no API calls). Usage: `python3 -m unittest test_inventory_merge -v`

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

## Inventory Updates
- Receipt parser writes to `/Users/Shared/cooking-state/inventory.json` after every receipt (this is the same file MenuBuilder reads for meal suggestions and writes to when deducting proteins on cooked meals — see `mcp/menu_server.py:_deduct_inventory_protein` in MenuBuilder)
- Schema: `{"name", "quantity", "unit", "category", "subcategory"}` per item; `date_added` is optional (not all `cooking-state` entries carry it)
- Categories: Proteins, Produce, Dairy, Pantry, Dry Goods, Spices/Herbs, Frozen Meals, Other
- Restock logic (`merge_into_inventory`):
  - Names match on `canonical_key()`: lowercase, apostrophes dropped, store brands and qualifiers (kroger, private selection, organic, fresh...) removed, singularized, words sorted. "organic lemons" == "lemon", "corn baby" == "baby corn"
  - Units compare after `normalize_unit()`: ct/ea/pc -> ea, lb/lbs -> lb, pk/package -> pkg. `_parse_quantity` keeps only the first unit word ("lb @ $3.49/lb" -> "lb")
  - Match + same unit: quantity added. Match + existing quantity 0: takes the receipt's quantity and unit. Match + nonzero + different unit: not restocked, reported in `inventory_warnings` in the output JSON
  - Existing entry names are never renamed (MenuBuilder hand-curates some, e.g. "Costco chicken breast packages")
  - Lines with no food information ("kroger item", "grocery item") are skipped
  - When duplicates share a key, the first nonzero entry is restocked
  - Packaging words (package, pack) are ignored in matching, so curated names like "Costco bone-in chicken thigh packages" still match receipt lines
- Costco portion rule (`COSTCO_PORTION_RULES`): 1 Costco package of chicken breasts or boneless skinless chicken thighs is split at home into 6 meal portions. On a Costco receipt only, those lines restock "Costco chicken breast packages" / "Costco boneless skinless chicken thigh packages" with 6 portions per package (count units = packages; a weight line = 1 package). Bone-in thighs are not portioned. Kroger chicken uses normal matching
- `OCR_PROMPT` asks for generic names without brands, so most matching happens at the source; `canonical_key` catches the rest
- `/Users/Shared/cooking/inventory.json` (the old, pre-2026-08-21 write target) and `inventory.md` are both archived — do not write to either

## Testing & Iteration Workflow

### First run
```bash
source .venv/bin/activate
python3 test_receipt_parser.py /path/to/receipt.jpg
# Add --raw flag for full JSON output useful for debugging
python3 test_receipt_parser.py /path/to/receipt.jpg --raw
```

### What to evaluate
- **Item names**: are abbreviations expanded correctly? (e.g. "BNLS CHKN BRST" → "boneless chicken breast")
- **Prices**: does each line item price match what's on the receipt?
- **Multi-buy deals**: "2/$5.00" should show $2.50 per item, or the actual charged amount
- **Categories**: are items landing in the right bucket (Proteins, Produce, Dairy, etc.)?
- **Total**: does the parsed total match the receipt total?
- **Non-grocery items**: paper towels, cleaning supplies should be omitted

### Known OCR friction areas
- **Kroger abbreviations**: item names are heavily abbreviated — the prompt instructs expansion but may need tuning
- **Costco**: bulk quantities, different format from Kroger, item descriptions are longer
- **Produce PLU codes**: 4-5 digit codes with a description nearby — use the description, not the code
- **Multi-buy pricing**: "2 for $5", "Buy 2 Get 1" — calculate actual per-item charge
- **Fuel points / rewards**: ignore these lines, they're not purchases

### Iterating on the OCR prompt
The prompt lives in `receipt_parser.py` as the `OCR_PROMPT` constant. Edit it there and re-run the eval harness. Keep a note of what changed and why.

### Model
Default is `claude-sonnet-4-6` (constant `MODEL` at top of `receipt_parser.py`). If accuracy is poor after prompt tuning, bump to `claude-opus-4-7`.

### Saving test receipts
Keep receipt images in `test_receipts/` (gitignored — add to .gitignore if not already). Name them descriptively: `kroger_01.jpg`, `costco_01.jpg`.
