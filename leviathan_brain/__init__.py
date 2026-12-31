"""
Leviathan brain: turns a request or a game event into one spoken line.

Backends: Ollama, OpenAI, or "demo", which uses canned lines and no model. If a real backend
fails, the co-host falls back to a canned line so that a stream never goes silent. Every Reply
says where it came from.
"""
from __future__ import annotations

import json
import logging
import random
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from config import Settings, load_settings

from .personas import DEFAULT_PERSONA, PERSONAS, Persona, get_persona

__all__ = ["DEFAULT_PERSONA", "PERSONAS", "PROVIDERS", "LeviathanBrain", "Persona", "Reply", "get_persona"]

logger = logging.getLogger(__name__)

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OLLAMA_MODEL = "llama3:8b"
PROVIDERS = ("ollama", "openai", "demo")


@dataclass(frozen=True)
class Reply:
    text: str
    source: str  # "ollama", "openai" or "canned"


class LeviathanBrain:
    def __init__(self, settings: Settings | None = None, provider: str | None = None):
        self.settings = settings or load_settings()
        provider = (provider or self.settings.llm_provider or "ollama").lower()
        self.provider = "ollama" if provider == "local" else provider  # "local" is the old name
        if self.provider not in PROVIDERS:
            raise ValueError(f"Unknown LLM_PROVIDER {provider!r}. Choose from: {', '.join(PROVIDERS)}")
        self.openai_model = self.settings.openai_llm_model or DEFAULT_OPENAI_MODEL
        self.ollama_model = self.settings.ollama_model or DEFAULT_OLLAMA_MODEL

    def reply(self, user_request: str, persona: Persona, context: Optional[str] = None) -> Reply:
        text = user_request.strip()
        return self._ask(build_prompt(text, context), persona) or Reply(canned_chat(text, persona), "canned")

    def announce(self, events: List[Dict[str, Any]], persona: Persona) -> Reply:
        """One line for a batch of game events."""
        return self._ask(build_prompt(event_request(events), None), persona) or Reply(
            canned_announcement(events, persona), "canned"
        )

    def _ask(self, prompt: str, persona: Persona) -> Optional[Reply]:
        if self.provider == "demo":
            return None
        call = self._ollama_chat if self.provider == "ollama" else self._openai_chat
        try:
            text = call(prompt, persona.system_prompt).strip()
        except Exception as exc:
            logger.warning("%s failed (%s); using a canned line.", self.provider, exc)
            return None
        return Reply(text, self.provider) if text else None

    def _ollama_chat(self, prompt: str, system: str) -> str:
        payload = {"model": self.ollama_model, "prompt": prompt, "system": system, "stream": False}
        return _post_json(f"{self.settings.ollama_url}/api/generate", payload).get("response", "")

    def _openai_chat(self, prompt: str, system: str) -> str:
        if not self.settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        payload = {
            "model": self.openai_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.6,
            "max_tokens": 120,
        }
        headers = {"Authorization": f"Bearer {self.settings.openai_api_key}"}
        choices = _post_json(OPENAI_CHAT_URL, payload, headers).get("choices") or [{}]
        return (choices[0].get("message") or {}).get("content") or ""


def _post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {err.code}: {body}") from err


def build_prompt(user_request: str, context: Optional[str]) -> str:
    ctx = f"\nContext: {context}" if context else ""
    return (
        f"Request: {user_request}{ctx}\n"
        "Provide one cohesive reply (no follow-up takes or meta asides). Keep it concise."
    )


def _split_events(events: List[Dict[str, Any]]) -> tuple[Optional[dict], List[str]]:
    winner = next((e["winner"] for e in events if isinstance(e.get("winner"), dict)), None)
    names = [str(e["event"]) for e in events if e.get("event") and not e.get("winner")]
    return winner, names


def event_request(events: List[Dict[str, Any]]) -> str:
    winner, names = _split_events(events)
    parts = []
    if names:
        parts.append(f"Announce clearly: {'; '.join(names)}. Include each team name verbatim.")
    if winner:
        reason = f" Reason: {winner['reason']}." if winner.get("reason") else ""
        parts.append(f"Declare victory: {winner.get('name', 'the winner')} wins.{reason}"
                     " Include the winner name verbatim.")
    return " ".join(parts)


def canned_chat(text: str, persona: Persona) -> str:
    return random.choice(persona.question if text.rstrip().endswith("?") else persona.chat)


def canned_announcement(events: List[Dict[str, Any]], persona: Persona) -> str:
    winner, names = _split_events(events)
    lines = []
    if names:
        teams = [n.removesuffix(" eliminated") for n in names]
        joined = teams[0] if len(teams) == 1 else f"{', '.join(teams[:-1])} and {teams[-1]}"
        lines.append(persona.elimination.format(names=joined))
    if winner:
        reason = str(winner.get("reason") or "").strip().rstrip(".")
        reason = f"{reason[0].upper()}{reason[1:]}. " if reason else ""
        lines.append(persona.victory.format(name=winner.get("name", "The winner"), reason=reason))
    return " ".join(lines)
