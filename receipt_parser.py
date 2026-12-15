#!/usr/bin/env python3
"""
receipt_parser.py - Grocery receipt OCR agent

Standalone usage: python3 receipt_parser.py <image_path>
Called by sms-assistant via groceryagent_bridge.py

Output: JSON to stdout
  - Success: {"receipt": {...}, "budget": {...}, "reply": "..."}
  - Not a receipt: {"error": "not a receipt", "reply": "..."}
"""

import sys
import json
import base64
import math
import calendar
import os
import re
import tempfile
from datetime import date
from pathlib import Path

import anthropic

# --- Config ---
MODEL = "claude-sonnet-4-6"          # bump to claude-opus-4-7 if OCR accuracy needs improvement
BUDGET_FILE = Path("/Users/Shared/grocery/grocery_budget_status.json")
PRICE_HISTORY_FILE = Path("/Users/Shared/grocery/price_history.json")
INVENTORY_FILE = Path("/Users/Shared/cooking-state/inventory.json")
MONTHLY_BUDGET = 800

MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".heic": "image/jpeg",  # treat HEIC as JPEG for API
}


def _sniff_media_type(path: Path) -> str:
    """Determine image media type from magic bytes, falling back to the file
    extension only if content sniffing is inconclusive. Guards against a
    mislabeled/renamed file being sent to Claude Vision with the wrong media_type."""
    try:
        header = path.read_bytes()[:12]
    except OSError:
        header = b""

    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header[4:8] == b"ftyp" and header[8:12] in (b"heic", b"heix", b"mif1", b"heim", b"heis"):
        return "image/jpeg"  # HEIC container -- see note below, this label is a known lie

    # Content didn't match a known signature -- fall back to extension (today's behavior)
    return MEDIA_TYPES.get(path.suffix.lower(), "image/jpeg")

OCR_PROMPT = """You are parsing a grocery store receipt image. Return ONLY valid JSON — no explanation, no markdown.

If this is not a grocery receipt, return exactly: {"error": "not a receipt"}

Otherwise return:
{
  "store": "store name (e.g. Kroger, Costco, Trader Joe's)",
  "date": "YYYY-MM-DD or null if unclear",
  "total": 0.00,
  "items": [
    {
      "name": "normalized item name (expand abbreviations, lowercase, e.g. 'boneless chicken breast' not 'BNLS CHKN BRST')",
      "quantity": "amount and unit only (e.g. '3 lbs', '2 ct'), no unit price, or empty string if unclear",
      "price": 0.00,
      "category": "Proteins|Produce|Dairy|Dry Goods|Pantry|Other"
    }
  ]
}

Rules:
- Normalize item names: expand all abbreviations, use plain English
- Use the generic food name: drop store brands and marketing words (e.g. 'blueberries' not 'private selection blueberries', 'lemons' not 'organic lemons', 'cheddar cheese' not 'kroger brand cheddar cheese'). Keep words that change what the food is ('greek yogurt', 'italian parsley', 'baby corn')
- If an item's name cannot be read, omit the item; never write placeholders like 'kroger item' or 'grocery item'
- price = total line-item price paid (not unit price)
- For multi-buy deals (e.g. 2/$5.00): price = amount actually charged for that item
- Skip non-grocery items (paper towels, cleaning, pharmacy) — omit entirely
- If total is unclear, sum the item prices
- Produce PLU codes: use the item description printed near the code"""


def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            return default
    return default


def parse_receipt(image_path: str) -> dict:
    """Send image to Claude Vision, return parsed receipt dict."""
    path = Path(image_path)
    if not path.exists():
        return {"error": f"file not found: {image_path}"}

    media_type = _sniff_media_type(path)
    image_data = base64.standard_b64encode(path.read_bytes()).decode("utf-8")

    client = anthropic.Anthropic()
    response = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": image_data,
                    },
                },
                {"type": "text", "text": OCR_PROMPT},
            ],
        }],
    )

    raw = response.content[0].text.strip()
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]  # drop opening fence line
        raw = raw.rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Fallback: extract the outermost JSON object from the response
        m = re.search(r'\{.*\}', raw, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def update_budget(receipt: dict) -> dict:
    """Accumulate spend in grocery_budget_status.json. Reset on new month."""
    today = date.today()
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    weeks_in_month = math.ceil(days_in_month / 7)

    budget = load_json(BUDGET_FILE, {
        "grocery_budget_monthly": MONTHLY_BUDGET,
        "grocery_spent_to_date": 0.0,
        "grocery_remaining": float(MONTHLY_BUDGET),
        "week_number": math.ceil(today.day / 7),
        "weeks_in_month": weeks_in_month,
        "suggested_weekly_spend": round(MONTHLY_BUDGET / weeks_in_month, 2),
        "as_of": today.isoformat(),
    })

    # New month: reset spend
    try:
        as_of = date.fromisoformat(budget["as_of"])
        if as_of.month != today.month or as_of.year != today.year:
            budget["grocery_spent_to_date"] = 0.0
    except (KeyError, ValueError):
        budget["grocery_spent_to_date"] = 0.0

    total = float(receipt.get("total") or 0)
    spent = round(budget["grocery_spent_to_date"] + total, 2)
    monthly = float(budget.get("grocery_budget_monthly", MONTHLY_BUDGET))
    remaining = round(monthly - spent, 2)

    week_num = math.ceil(today.day / 7)
    weeks_left = max(weeks_in_month - week_num + 1, 1)

    budget.update({
        "grocery_spent_to_date": spent,
        "grocery_remaining": remaining,
        "week_number": week_num,
        "weeks_in_month": weeks_in_month,
        "suggested_weekly_spend": round(remaining / weeks_left, 2),
        "as_of": today.isoformat(),
    })

    BUDGET_FILE.parent.mkdir(parents=True, exist_ok=True)
    BUDGET_FILE.write_text(json.dumps(budget, indent=2))
    return budget


def update_price_history(items: list, store: str):
    """Append price observations to price_history.json."""
    history = load_json(PRICE_HISTORY_FILE, {})
    today = date.today().isoformat()

    for item in items:
        name = item.get("name", "").lower().strip()
        if not name:
            continue
        qty_val, qty_unit = _parse_quantity(item.get("quantity", ""))
        price = item.get("price", 0)
        price_per_unit = round(price / qty_val, 4) if qty_val else None
        if name not in history:
            history[name] = []
        history[name].append({
            "price": price,
            "quantity": item.get("quantity", ""),
            "quantity_value": qty_val,
            "quantity_unit": qty_unit,
            "price_per_unit": price_per_unit,
            "store": store,
            "date": today,
        })

    PRICE_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    PRICE_HISTORY_FILE.write_text(json.dumps(history, indent=2))


def _parse_quantity(raw: str) -> tuple[float, str]:
    """Extract (quantity, unit) from a receipt quantity string like '3.34 lbs' or '2 ct'.
    Only the first unit word is kept, so '0.18 lb @ $3.49/lb' -> (0.18, 'lb')."""
    if not raw:
        return 1, "ea"
    m = re.match(r"^([\d.]+)\s*(fl\.?\s*oz|[a-zA-Z]+)?", raw.strip())
    if m:
        try:
            qty = float(m.group(1))
        except ValueError:
            return 1, "ea"
        unit = (m.group(2) or "ea").lower()
        return qty, unit
    return 1, "ea"


# --- Inventory matching ---
# Multi-word store brands / marketing phrases, removed before word-level filtering.
BRAND_PHRASES = [
    "private selection", "simple truth organic", "simple truth", "kirkland signature",
    "fresh thyme farms", "fresh thyme farm", "fresh thyme", "fresh market",
    "kroger brand", "great value", "good & gather", "trader joes", "365 whole foods",
]
# Single words that never change what the food is.
QUALIFIER_WORDS = {"kroger", "costco", "kirkland", "organic", "fresh", "brand", "natures", "nature",
                   "package", "packages", "pack", "packs"}
# A name made only of these words is an unreadable receipt line, not a food.
GENERIC_WORDS = {"item", "items", "grocery", "groceries", "product", "misc", "miscellaneous", "unknown"}

UNIT_ALIASES = {
    "ea": "ea", "each": "ea", "ct": "ea", "count": "ea", "pc": "ea", "pcs": "ea",
    "piece": "ea", "pieces": "ea",
    "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb",
    "oz": "oz", "ounce": "oz", "ounces": "oz",
    "pk": "pkg", "pack": "pkg", "packs": "pkg", "pkg": "pkg", "pkgs": "pkg",
    "package": "pkg", "packages": "pkg",
}


def normalize_unit(unit: str) -> str:
    """Map unit spellings onto one form: ct/ea/pc -> 'ea', lb/lbs -> 'lb', etc.
    Unknown units are lowercased and de-pluralized ('bottles' -> 'bottle')."""
    u = (unit or "ea").strip().lower().rstrip(".")
    u = u.split("@")[0].strip() or "ea"
    u = u.split()[0] if " " in u and not u.startswith("fl") else u
    if u in UNIT_ALIASES:
        return UNIT_ALIASES[u]
    if len(u) > 3 and u.endswith("s") and not u.endswith("ss"):
        u = u[:-1]
    return u


def _singularize(word: str) -> str:
    if len(word) <= 3 or word.endswith(("ss", "us", "is")):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "oes")):
        return word[:-2]
    if word.endswith("s"):
        return word[:-1]
    return word


def canonical_key(name: str) -> str:
    """Matching key for an inventory name: lowercase, no apostrophes, no store
    brands or qualifier words, singular, words sorted. Returns '' for names that
    carry no food information ('kroger item', 'grocery item')."""
    s = (name or "").lower().replace("'", "").replace("’", "")
    s = re.sub(r"\(?\bitem\s*\d+\)?", " ", s)          # "(item 1)" receipt placeholders
    s = re.sub(r"[^a-z0-9& ]+", " ", s)
    for phrase in BRAND_PHRASES:
        s = re.sub(rf"\b{re.escape(phrase)}\b", " ", s)
    words = [w for w in s.split() if w not in QUALIFIER_WORDS and w != "&"]
    if not words or all(w in GENERIC_WORDS for w in words):
        return ""
    return " ".join(sorted(_singularize(w) for w in words))


# Costco meat that is repackaged at home into meal portions. A receipt line on a
# Costco receipt whose canonical words include all of `require` (and none of
# `exclude`) restocks the curated MenuBuilder entry `target` in portions.
COSTCO_PORTION_RULES = [
    {
        "require": {"chicken", "breast"},
        "exclude": {"canned", "can", "chunk", "rotisserie", "thigh", "nugget", "strip", "tender", "tenderloin"},
        "target": "Costco chicken breast packages",
        "portions_per_package": 6,
    },
    {
        "require": {"chicken", "thigh", "boneless"},
        "exclude": {"canned", "can", "rotisserie", "breast"},
        "target": "Costco boneless skinless chicken thigh packages",
        "portions_per_package": 6,
    },
]


def _costco_portion_rule(key: str):
    words = set(key.split())
    for rule in COSTCO_PORTION_RULES:
        if rule["require"] <= words and not (rule["exclude"] & words):
            return rule
    return None


def _apply_restock(entry: dict, qty: float, unit: str, receipt_name: str, today: str, warnings: list):
    """Restock one existing entry; never renames it."""
    current_qty = entry.get("quantity") or 0
    if normalize_unit(entry.get("unit", "")) == normalize_unit(unit):
        entry["quantity"] = round(current_qty + qty, 3)
        entry["last_restocked"] = today
    elif current_qty == 0:
        # zeroed entry restocked in a different unit: take the receipt's
        entry["quantity"] = qty
        entry["unit"] = unit
        entry["last_restocked"] = today
    else:
        warnings.append(
            f"unit mismatch, not restocked: {entry['name']!r} has "
            f"{current_qty} {entry.get('unit', '')}, receipt {receipt_name!r} is {qty} {unit}"
        )


def _pick_entry(candidates: list) -> dict:
    """Among existing entries sharing a key, restock the first nonzero one."""
    for entry in candidates:
        if entry.get("quantity"):
            return entry
    return candidates[0]


def merge_into_inventory(inventory: dict, items: list, today: str, store: str = "") -> list:
    """Add or restock receipt items in an inventory dict (mutated in place).
    Existing entry names are never changed. Returns a list of warning strings."""
    warnings = []
    is_costco = "costco" in (store or "").lower()
    by_name = {e.get("name", ""): e for e in inventory["items"]}
    existing: dict[str, list] = {}
    for entry in inventory["items"]:
        key = canonical_key(entry.get("name", ""))
        if key:
            existing.setdefault(key, []).append(entry)

    for item in items:
        name = item.get("name", "").strip()
        key = canonical_key(name)
        if not key:
            if name:
                warnings.append(f"skipped unreadable receipt line: {name!r}")
            continue
        qty, raw_unit = _parse_quantity(item.get("quantity", ""))
        unit = normalize_unit(raw_unit)

        rule = _costco_portion_rule(key) if is_costco else None
        if rule:
            # count units = number of packages; a weight means one package
            packages = qty if unit in ("ea", "pkg") else 1
            portions = round(packages * rule["portions_per_package"], 3)
            target = by_name.get(rule["target"])
            if target is None:
                target = {
                    "name": rule["target"],
                    "quantity": 0,
                    "unit": "portions",
                    "category": "Proteins",
                    "subcategory": "Frozen",
                    "date_added": today,
                }
                inventory["items"].append(target)
                by_name[target["name"]] = target
            _apply_restock(target, portions, "portions", name, today, warnings)
            continue

        if key in existing:
            _apply_restock(_pick_entry(existing[key]), qty, unit, name, today, warnings)
        else:
            new_entry = {
                "name": name,
                "quantity": qty,
                "unit": unit,
                "category": item.get("category", "Other"),
                "subcategory": "",
                "date_added": today,
            }
            inventory["items"].append(new_entry)
            existing[key] = [new_entry]

    inventory["last_updated"] = today
    return warnings


def update_inventory(items: list, store: str = "") -> list:
    """Add or restock items in the shared inventory file. Returns warnings."""
    inventory = load_json(INVENTORY_FILE, {"last_updated": "", "items": []})
    warnings = merge_into_inventory(inventory, items, date.today().isoformat(), store)
    for w in warnings:
        print(f"inventory: {w}", file=sys.stderr)

    INVENTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = INVENTORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(inventory, indent=2))
    os.replace(tmp, INVENTORY_FILE)
    return warnings


def format_reply(receipt: dict, budget: dict) -> str:
    store = receipt.get("store", "Unknown store")
    total = receipt.get("total") or 0
    item_count = len(receipt.get("items", []))
    remaining = budget["grocery_remaining"]
    weekly = budget["suggested_weekly_spend"]
    return (
        f"{store} receipt logged: ${total:.2f} ({item_count} items). "
        f"{date.today().strftime('%B')} budget: ${remaining:.2f} remaining (~${weekly:.2f}/week)."
    )


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"error": "usage: receipt_parser.py <image_path>"}))
        sys.exit(1)

    image_path = sys.argv[1]

    try:
        receipt = parse_receipt(image_path)
    except json.JSONDecodeError as e:
        print(json.dumps({"error": f"Claude returned non-JSON: {e}"}))
        sys.exit(1)
    except Exception as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)

    if "error" in receipt:
        print(json.dumps({
            "error": receipt["error"],
            "reply": "That doesn't look like a grocery receipt — try again.",
        }))
        sys.exit(0)

    store = receipt.get("store", "")
    budget = update_budget(receipt)
    update_price_history(receipt.get("items", []), store)
    inventory_warnings = update_inventory(receipt.get("items", []), store)

    print(json.dumps({
        "receipt": receipt,
        "budget": budget,
        "inventory_warnings": inventory_warnings,
        "reply": format_reply(receipt, budget),
    }))


if __name__ == "__main__":
    main()
