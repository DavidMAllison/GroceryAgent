# sms-assistant Handoff — GroceryAgent Bridge

Work to be done in `/Users/Shared/sms-assistant/` (separate Claude session).

## What to build

### 1. `groceryagent_bridge.py`
Mirror of `menubuilder_bridge.py` — subprocess bridge that crosses the Python 3.9 → 3.12 boundary.

- Receives: `image_path` (temp file written by Keanu from the attachment)
- Calls: `python3.12 <GroceryAgent checkout>/receipt_parser.py <image_path>` (absolute path; the bridge runs as the bot service account, so `~` won't resolve to the owner's home)
- Returns: parsed JSON output from the parser
- On success: put `output["reply"]` in Keanu outbox
- On error: put error message in Keanu outbox

### 2. Image routing in Keanu

Two paths when an image attachment is received:

**Path A — Caption shortcut (no API call):**
- Check if message text contains any of: "receipt", "grocery", "kroger", "costco", "trader joe", "aldi", "whole foods"
- If yes → call `groceryagent_bridge.py` immediately, no confirmation needed

**Path B — No/unrelated caption:**
- Call Claude Vision with a minimal prompt: `"Is this image a grocery receipt? Reply with only 'yes' or 'no'."`
- Use cheapest/fastest model for this check
- If yes → reply to user: `"Looks like a grocery receipt — want me to process it? (yes/no)"`
- Set pending state for that user: `{"action": "confirm_receipt", "image_path": "<temp_path>"}`
- If user replies "yes" → call `groceryagent_bridge.py` with the saved image_path
- If user replies "no" → clear state, ignore
- If not a receipt → ignore silently

### 3. Pending state
Uses the same state machine pattern as menu approval. Key: `pending_receipt_<phone_number>`. Store image_path temporarily until confirmed.

## Notes
- Image temp file: write attachment bytes to `/tmp/receipt_<timestamp>.jpg` before calling bridge
- Clean up temp file after bridge returns
- The bridge pattern (subprocess + version boundary) is identical to `menubuilder_bridge.py` — use that as the reference implementation
