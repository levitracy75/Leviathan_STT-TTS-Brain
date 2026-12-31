from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Literal

OverlayMode = Literal["listen", "think", "speak", "clear"]


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    """Write by swapping files, so the overlay never reads a half-written one."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload, ensure_ascii=False)
    temp = out_path.with_suffix(out_path.suffix + ".tmp")
    temp.write_text(body, encoding="utf-8")
    try:
        os.replace(temp, out_path)
    except PermissionError:  # Windows, while the server has the old file open
        out_path.write_text(body, encoding="utf-8")
        temp.unlink(missing_ok=True)
    return out_path


def write_state(
    path: str | Path,
    mode: OverlayMode,
    text: str = "",
    font_size: int = 30,
    persona: str = "leviathan",
    source: str = "",
) -> Path:
    """
    Write overlay state to a JSON file for the browser overlay.
    """
    return write_json(
        path,
        {"mode": mode, "text": text, "font_size": font_size, "persona": persona, "source": source,
         "ts": time.time()},
    )


def clear_state(path: str | Path, persona: str = "leviathan") -> Path:
    return write_state(path, mode="clear", persona=persona)
