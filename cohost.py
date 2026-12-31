"""
CoHost: one turn of the show. Think, reply, speak, and keep the overlay in step.
Push-to-talk, --say, the demo page and game events all go through here.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, List

from leviathan_brain import PERSONAS, LeviathanBrain, Reply, get_persona
from overlay import clear_state, read_gamestate_log, write_state
from overlay.gamestate_store import event_id

logger = logging.getLogger(__name__)
SECONDS_PER_WORD = 0.32  # matches the overlay's word-by-word reveal


def reading_pause(text: str) -> None:
    """Hold the bubble for about as long as the line would take to say."""
    time.sleep(1.2 + SECONDS_PER_WORD * len(text.split()))


class CoHost:
    def __init__(self, brain: LeviathanBrain, state_path: str | Path, speaker: Callable[[str], Any] = reading_pause,
                 persona: str | None = None, font_size: int = 30, linger: float = 1.0, beat: float = 0.0):
        self.brain, self.state_path, self.speaker = brain, Path(state_path), speaker
        self.font_size, self.linger, self.beat = font_size, linger, beat
        self.persona = get_persona(persona)
        self.history: deque[dict] = deque(maxlen=20)
        self._turn = threading.Lock()  # one line at a time, whoever asked for it
        self.idle()

    def set_persona(self, key: str) -> bool:
        """Returns False in the middle of a line, so nobody finishes someone else's sentence."""
        persona = get_persona(key)
        if not self._turn.acquire(blocking=False):
            return False
        try:
            self.persona = persona
            self.idle()
        finally:
            self._turn.release()
        return True

    def idle(self) -> None:
        clear_state(self.state_path, persona=self.persona.key)

    def show(self, mode: str, text: str = "", source: str = "") -> None:
        try:
            write_state(self.state_path, mode, text, self.font_size, self.persona.key, source)
        except OSError as exc:
            logger.error("Could not update the overlay: %s", exc)

    def say(self, text: str, context: str | None = None) -> Reply:
        with self._turn:
            return self._perform(text, lambda: self.brain.reply(text, self.persona, context))

    def announce(self, events: List[Dict[str, Any]]) -> Reply:
        with self._turn:
            return self._perform("", lambda: self.brain.announce(events, self.persona))

    def say_in_background(self, text: str) -> bool:
        """For the demo page. Returns False if a line is already being spoken."""
        if not self._turn.acquire(blocking=False):
            return False

        def turn():
            try:
                self.show("listen")
                time.sleep(self.beat)
                self._perform(text, lambda: self.brain.reply(text, self.persona))
            finally:
                self._turn.release()

        threading.Thread(target=turn, daemon=True).start()
        return True

    def _perform(self, heard: str, get_reply: Callable[[], Reply]) -> Reply:
        name = self.persona.name
        try:
            self.show("think", "...")
            time.sleep(self.beat)
            reply = get_reply()
            logger.info("%s (%s): %s", name, reply.source, reply.text)
            self.history.append({"heard": heard, "persona": name, "text": reply.text, "source": reply.source})
            self.show("speak", reply.text, reply.source)
            try:
                self.speaker(reply.text)
            except Exception as exc:  # a speech problem must not end the show
                logger.error("Speech failed, showing the text only: %s", exc)
                reading_pause(reply.text)
            time.sleep(self.linger)
            return reply
        finally:
            self.idle()

    def info(self) -> dict:
        return {
            "provider": self.brain.provider,
            "persona": self.persona.key,
            "personas": [{"key": p.key, "name": p.name, "tagline": p.tagline} for p in PERSONAS.values()],
            "history": list(self.history),
        }


class GameWatcher:
    """Announces events added to gamestate.log. Events already there at startup are ignored."""

    def __init__(self, cohost: CoHost, log_path: str | Path):
        self.cohost, self.log_path = cohost, Path(log_path)
        self.seen = {event_id(e) for e in read_gamestate_log(self.log_path)}

    def check(self) -> List[Dict[str, Any]]:
        fresh = []
        for event in read_gamestate_log(self.log_path):
            key = event_id(event)
            if key and key not in self.seen:
                self.seen.add(key)
                fresh.append(event)
        if fresh:
            self.cohost.announce(fresh)
        return fresh

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                self.check()
            except Exception:
                logger.exception("Could not announce a game event")
            time.sleep(1.0)
