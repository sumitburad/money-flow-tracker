"""Dry run: ask the AI for the trends text three times and print only its text and the reasons."""
import json
from datetime import datetime, timezone
from backend.macro_trends import build_macro_trends

for n in range(3):  # third dry run
    block, health = build_macro_trends(datetime.now(timezone.utc))
    print("TRY", n + 1, json.dumps({k: health[k] for k in ("status", "method", "providers_tried", "reasons", "problems")}))
    print("TEXT", json.dumps(block["explanation"], ensure_ascii=False))
