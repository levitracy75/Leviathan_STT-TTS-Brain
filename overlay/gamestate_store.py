from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def read_gamestate_log(path: str | Path) -> List[Dict[str, Any]]:
    """Every readable event in the log, oldest first. Lines that aren't JSON objects are skipped."""
    p = Path(path)
    if not p.exists():
        return []
    events: List[Dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def event_id(event: Dict[str, Any]) -> str | None:
    return event.get("event_id") or event.get("event")
