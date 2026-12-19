"""Device-independent Persian games. No I/O, model calls or hidden timers."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any

from .speech import PHRASES

COLORS = ("red", "blue", "yellow")
FACE_STABLE_SAMPLES = 2
FACE_HIDE_TIMEOUT = 12.0

def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(str.maketrans({"ي":"ی","ى":"ی","ك":"ک","\u200c":" ","\u200d":" ","ـ":""}))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W\d_]+", text.lower(), flags=re.UNICODE))

def spoken_color(text: str) -> str | None:
    words = normalize(text).split()
    if not words or any(w in words for w in ("نه","نیست","نمی","نباشه","not")):
        return None
    aliases = {"قرمز":"red","سرخ":"red","آبی":"blue","ابی":"blue","زرد":"yellow"}
    choices = {aliases[w] for w in words if w in aliases}
    # Avoid scoring alternatives or long, uncertain sentences.
    return next(iter(choices)) if len(choices) == 1 and len(words) <= 5 else None

@dataclass
class GameState:
    game: str = "idle"
    phase: str = "idle"
    target: str | None = None
    score: int = 0
    round: int = 0
    face_present: bool | None = None
    expression: str = "neutral"

class GameEngine:
    def __init__(self) -> None:
        self.state = GameState()
        self._face_candidate: bool | None = None
        self._face_samples = 0
        self._hidden_at: float | None = None

    def snapshot(self) -> dict[str, Any]:
        return {"state": asdict(self.state), "actions": []}

    def _say(self, clip: str) -> dict[str, str]:
        return {"type":"say", "clip":clip, "text":PHRASES[clip]}

    def _expression(self, value: str, actions: list) -> None:
        self.state.expression = value
        actions.append({"type":"expression", "value":value})

    def handle(self, event: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else now
        kind = event.get("type")
        actions: list[dict[str, Any]] = []
        if kind == "start":
            mode = event.get("game")
            self._start(mode, actions)
        elif kind == "stop":
            self.state = GameState()
            self._face_candidate = None
            self._face_samples = 0
            self._hidden_at = None
            acts = {"type":"expression","value":"neutral"}
            actions.append(acts)
        elif kind == "speech":
            value = event.get("text")
            if not isinstance(value, str) or not value.strip() or len(value) > 400:
                raise ValueError("speech text must contain 1–400 characters")
            command = normalize(value)
            if command in {"دالی موشه","دالی","بازی دالی","دالی بازی"} and self.state.game != "peekaboo":
                self._start("peekaboo", actions)
            elif command in {"رنگ","رنگ ها","رنگها","بازی رنگ ها","بازی رنگ"}:
                self._start("colors", actions)
            elif self.state.game == "colors":
                color = spoken_color(value)
                if color is None:
                    actions.append(self._say("colors_retry"))
                else:
                    self._answer(color, actions)
            elif self.state.game == "peekaboo":
                # Saying "dali" must not bypass the face-state sequence.
                actions.append(self._say("peekaboo_wait"))
        elif kind == "touch":
            color = event.get("color")
            if color not in COLORS:
                raise ValueError("invalid color")
            if self.state.game == "colors":
                self._answer(color, actions)
        elif kind == "face":
            present = event.get("present")
            if type(present) is not bool:
                raise ValueError("face.present must be boolean")
            if self.state.game == "peekaboo":
                self._face(present, now, actions)
        else:
            raise ValueError("unknown event type")
        return {"state": asdict(self.state), "actions": actions}

    def _start(self, mode: Any, actions: list) -> None:
        if mode not in ("colors", "peekaboo"):
            raise ValueError("invalid game")
        self.state = GameState(game=mode)
        self._face_candidate = None
        self._face_samples = 0
        self._hidden_at = None
        if mode == "colors":
            self.state.phase = "awaiting_color"
            self.state.target = COLORS[0]
            self.state.round = 1
            self._expression("happy", actions)
            actions.append(self._say("colors_start_red"))
        else:
            self.state.phase = "seeking_face"
            self._expression("curious", actions)
            actions.append(self._say("peekaboo_start"))

    def _answer(self, color: str, actions: list) -> None:
        target = self.state.target
        if target is None:
            return
        if color == target:
            next_color = COLORS[(COLORS.index(color)+1) % len(COLORS)]
            self.state.score += 1
            self.state.round += 1
            self.state.target = next_color
            self._expression("happy", actions)
            actions.append(self._say(f"colors_correct_{color}_then_{next_color}"))
        else:
            self._expression("gentle", actions)
            actions.append(self._say(f"colors_wrong_{color}_for_{target}"))

    def _face(self, present: bool, now: float, actions: list) -> None:
        # A long disappearance is not a successful peekaboo sequence.
        if self.state.phase == "hidden" and self._hidden_at is not None and now - self._hidden_at > FACE_HIDE_TIMEOUT:
            self.state.phase = "seeking_face"
            self._hidden_at = None
            self.state.face_present = None
            self._face_candidate = None
            self._face_samples = 0
            self._expression("curious", actions)
            actions.append(self._say("peekaboo_retry"))
        if present is not self._face_candidate:
            self._face_candidate = present
            self._face_samples = 1
        else:
            self._face_samples = min(FACE_STABLE_SAMPLES, self._face_samples + 1)
        if self._face_samples < FACE_STABLE_SAMPLES or self.state.face_present is present:
            return
        self.state.face_present = present
        if self.state.phase == "seeking_face" and present:
            self.state.phase = "waiting_hide"
            self._expression("curious", actions)
        elif self.state.phase == "waiting_hide" and not present:
            self.state.phase = "hidden"
            self._hidden_at = now
            self._expression("hide", actions)
        elif self.state.phase == "hidden" and present:
            self.state.phase = "waiting_hide"
            self._hidden_at = None
            self.state.score += 1
            self.state.round += 1
            self._expression("happy", actions)
            actions.append(self._say("peekaboo_found"))
