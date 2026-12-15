"""
PropPulse Bet Slip Scanner (Phase 2)
Supports:
1. Plain-text sportsbook slip parsing (zero API keys required).
2. Optional screenshot OCR via local pytesseract or Claude Vision (ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from typing import Any


LINE_PATTERN = re.compile(
    r"(?P<player>[A-Za-z][A-Za-z.'\- ]{2,30}?)\s+"
    r"(?P<side>Over|Under|O|U)\s*"
    r"(?P<line>\d+(?:\.\d+)?)\s*"
    r"(?P<stat>[A-Za-z0-9+/\- ]{2,25}?)"
    r"(?:\s+(?P<odds>[+-]\d{3,4}))?$",
    re.IGNORECASE,
)


def parse_slip_text(raw_text: str, default_league: str = "NBA", default_matchup: str = "Custom Game") -> list[dict[str, Any]]:
    """Parse pasted sportsbook prop lines into structured PropPulse legs."""
    legs: list[dict[str, Any]] = []
    for idx, raw_line in enumerate(raw_text.splitlines()):
        line_str = raw_line.strip().lstrip("•-*").strip()
        if not line_str:
            continue
        m = LINE_PATTERN.search(line_str)
        if not m:
            continue
        side_raw = m.group("side").lower()
        side = "Over" if side_raw in ("over", "o") else "Under"
        odds_raw = m.group("odds")
        odds = int(odds_raw) if odds_raw else -110
        player = m.group("player").strip()
        stat_label = m.group("stat").strip().title()
        val = float(m.group("line"))
        legs.append(
            {
                "legKey": f"scan_{idx}_{player.lower().replace(' ', '_')}_{side}_{val}",
                "propId": f"scan_{idx}",
                "playerId": f"scan_{player.lower().replace(' ', '_')}",
                "player": player,
                "team": "",
                "headshot": "",
                "league": default_league.upper(),
                "gameId": default_matchup.lower().replace(" ", "_"),
                "matchup": default_matchup,
                "statLabel": stat_label,
                "side": side,
                "line": val,
                "odds": odds,
                "explicitPrice":bool(odds_raw), "trueProb": 0.5,
            }
        )
    return legs


def scan_slip_image_bytes(image_bytes: bytes, content_type: str = "image/png") -> dict[str, Any]:
    """Extract legs from a bet slip screenshot using Claude Vision (if key set) or pytesseract."""
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if anthropic_key and os.getenv("PROPPULSE_VISION_OPT_IN")=="true":
        b64 = base64.b64encode(image_bytes).decode("ascii")
        body = json.dumps(
            {
                "model": "claude-sonnet-4-20250514",
                "max_tokens": 800,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": content_type, "data": b64}},
                            {
                                "type": "text",
                                "text": (
                                    "Extract every player prop leg from this sportsbook bet slip screenshot. "
                                    "Return one leg per line in the exact format: Player Name Over/Under Line Stat Odds "
                                    "(example: Connor McDavid Over 2.5 Shots -130). Output only the lines."
                                ),
                            },
                        ],
                    }
                ],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-api-key": anthropic_key,
                "anthropic-version": "2023-06-01",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        extracted_text = "\n".join(c.get("text", "") for c in data.get("content", []) if c.get("type") == "text")
        legs = parse_slip_text(extracted_text)
        return {"method": "claude_vision", "raw_text": extracted_text, "legs": legs}

    # Fallback: local pytesseract OCR (zero API keys)
    try:
        import io
        from PIL import Image
        import pytesseract

        img = Image.open(io.BytesIO(image_bytes))
        raw_text = pytesseract.image_to_string(img)
        legs = parse_slip_text(raw_text)
        return {"method": "pytesseract_ocr", "raw_text": raw_text, "legs": legs}
    except Exception:
        return {
            "method": "unavailable",
            "error": "Install pytesseract + Tesseract OCR for offline screenshot scanning, set ANTHROPIC_API_KEY, or paste slip text directly.",
            "legs": [],
        }
