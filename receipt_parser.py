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
      "quantity": "amount and unit as printed (e.g. '3 lbs', '2 ct') or empty string if unclear",
      "price": 0.00,
      "category": "Proteins|Produce|Dairy|Dry Goods|Pantry|Other"
    }
  ]
}

Rules:
- Normalize item names: expand all abbreviations, use plain English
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
    """Extract (quantity, unit) from a receipt quantity string like '3.34 lbs' or '2 ct'."""
    if not raw:
        return 1, "ea"
    m = re.match(r"^([\d.]+)\s*([a-zA-Z].*)?", raw.strip())
    if m:
        qty = float(m.group(1))
        unit = (m.group(2) or "ea").strip().rstrip(".")
        return qty, unit
    return 1, "ea"


def update_inventory(items: list):
    """Add or restock items in the shared inventory file."""
    inventory = load_json(INVENTORY_FILE, {"last_updated": "", "items": []})
    existing = {entry["name"].lower(): entry for entry in inventory["items"]}

    for item in items:
        name = item.get("name", "").strip()
        if not name:
            continue
        qty, unit = _parse_quantity(item.get("quantity", ""))
        key = name.lower()
        if key in existing:
            entry = existing[key]
            # only add quantity if units match; otherwise leave as-is
            if entry.get("unit", "").lower() == unit.lower():
                entry["quantity"] = round(entry["quantity"] + qty, 3)
            entry["last_restocked"] = date.today().isoformat()
        else:
            new_entry = {
                "name": name,
                "quantity": qty,
                "unit": unit,
                "category": item.get("category", "Other"),
                "subcategory": "",
                "date_added": date.today().isoformat(),
            }
            inventory["items"].append(new_entry)
            existing[key] = new_entry

    inventory["last_updated"] = date.today().isoformat()

    INVENTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = INVENTORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(inventory, indent=2))
    os.replace(tmp, INVENTORY_FILE)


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
    update_inventory(receipt.get("items", []))

    print(json.dumps({
        "receipt": receipt,
        "budget": budget,
        "reply": format_reply(receipt, budget),
    }))


if __name__ == "__main__":
    main()
