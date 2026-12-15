"""Humanizer: Legitimate human-paced rhythm, curved cursor paths, and anti-runaway task budgets.

Principles:
1. Rhythm, NOT spoofing: natural randomized pauses (`think -> move -> hover -> act -> verify`),
   preventing accidental platform rate-limit triggers or runaway infinite loops.
2. Never solves/bypasses CAPTCHAs, 2FA, or bot checks.
3. Supports 4 profiles: `instant` (local unit/dev AX), `brisk` (local native apps),
   `careful` (default for web & external apps), `slow` (sensitive or first-run flows).
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

PROFILES: dict[str, dict[str, tuple[float, float]]] = {
    "instant": {
        "think": (0.0, 0.0),
        "hover": (0.0, 0.0),
        "after_action": (0.0, 0.0),
        "char": (0.005, 0.01),
        "word_pause": (0.01, 0.02),
        "punct_pause": (0.01, 0.02),
    },
    "brisk": {
        "think": (0.25, 0.75),
        "hover": (0.12, 0.28),
        "after_action": (0.20, 0.55),
        "char": (0.04, 0.09),
        "word_pause": (0.08, 0.22),
        "punct_pause": (0.14, 0.32),
    },
    "careful": {
        "think": (0.75, 2.20),
        "hover": (0.28, 0.58),
        "after_action": (0.55, 1.30),
        "char": (0.07, 0.17),
        "word_pause": (0.15, 0.42),
        "punct_pause": (0.25, 0.58),
    },
    "slow": {
        "think": (1.40, 3.60),
        "hover": (0.45, 0.95),
        "after_action": (0.95, 1.90),
        "char": (0.10, 0.24),
        "word_pause": (0.25, 0.58),
        "punct_pause": (0.40, 0.88),
    },
}

MAX_STEPS_PER_SESSION_WINDOW = 60
MAX_WEB_SENSITIVE_PER_MINUTE = 30
MAX_EXTERNAL_SENDS_PER_TASK = 1


def bezier_trajectory(
    start: tuple[float, float],
    end: tuple[float, float],
    steps: int = 16,
    rng: random.Random | None = None,
) -> list[tuple[int, int]]:
    """Cubic Bezier mouse path with smoothstep easing and subtle target jitter (±2pt)."""
    rng = rng or random.Random()
    steps = max(8, min(28, steps))
    (x0, y0), (x3, y3) = start, end
    dx, dy = x3 - x0, y3 - y0
    dist = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / dist, dx / dist
    # Guarantee a noticeable natural arc (avoid zero bend)
    sign = -1.0 if rng.random() < 0.5 else 1.0
    bend = sign * rng.uniform(0.06, 0.16) * dist
    x1, y1 = x0 + dx * 0.30 + nx * bend * 0.55, y0 + dy * 0.30 + ny * bend * 0.55
    x2, y2 = x0 + dx * 0.70 + nx * bend * 0.55, y0 + dy * 0.70 + ny * bend * 0.55

    points: list[tuple[int, int]] = []
    for i in range(steps + 1):
        t = i / steps
        e = t * t * (3.0 - 2.0 * t)
        x = (1 - e) ** 3 * x0 + 3 * (1 - e) ** 2 * e * x1 + 3 * (1 - e) * e**2 * x2 + e**3 * x3
        y = (1 - e) ** 3 * y0 + 3 * (1 - e) ** 2 * e * y1 + 3 * (1 - e) * e**2 * y2 + e**3 * y3
        points.append((round(x), round(y)))

    ex, ey = points[-1]
    points[-1] = (ex + rng.randint(-2, 2), ey + rng.randint(-2, 2))
    return points


def typing_delays(text: str, profile: str = "careful", seed: int | None = None) -> list[float]:
    rng = random.Random(seed)
    p = PROFILES.get(profile, PROFILES["careful"])
    delays: list[float] = []
    for ch in text:
        d = rng.uniform(*p["char"])
        if ch in "，。；：！？,.!?;:\n":
            d += rng.uniform(*p["punct_pause"])
        elif ch == " ":
            d = rng.uniform(*p["word_pause"])
        delays.append(round(d, 3))
    return delays


@dataclass
class Humanizer:
    profile: str = "brisk"
    delay_scale: float = 1.0
    seed: int | None = None
    dry_run: bool = False
    max_steps: int = MAX_STEPS_PER_SESSION_WINDOW
    _rng: random.Random = field(init=False, repr=False)
    _steps: int = field(default=0, init=False)
    _external_sends: int = field(default=0, init=False)
    _web_sensitive_times: list[float] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        if self.profile not in PROFILES:
            raise ValueError(f"未知节奏档位 {self.profile!r}，可选：{sorted(PROFILES)}")
        self._rng = random.Random(self.seed)

    def reset_budget(self) -> None:
        self._steps = 0
        self._external_sends = 0
        self._web_sensitive_times.clear()

    def _sleep(self, lo_hi: tuple[float, float], override_profile: str = "") -> float:
        lo, hi = lo_hi
        secs = self._rng.uniform(lo, hi) * max(0.0, min(3.0, self.delay_scale))
        if not self.dry_run and secs > 0:
            time.sleep(secs)
        return round(secs, 3)

    def think(self, profile: str = "") -> float:
        p = PROFILES.get(profile or self.profile, PROFILES["careful"])
        return self._sleep(p["think"])

    def after_action(self, profile: str = "") -> float:
        p = PROFILES.get(profile or self.profile, PROFILES["careful"])
        return self._sleep(p["after_action"])

    def check_budget(self, *, is_web_sensitive: bool = False, is_external_send: bool = False) -> str:
        if self._steps >= self.max_steps:
            return f"连续动作步数已达安全上限 ({self.max_steps} 步)，已自动暂停以防死循环；可在控制台重置预算后继续"
        if is_external_send:
            if self._external_sends >= MAX_EXTERNAL_SENDS_PER_TASK:
                return f"单轮任务最多允许 {MAX_EXTERNAL_SENDS_PER_TASK} 次对外发送动作，已拦截重复发送"
            self._external_sends += 1
        if is_web_sensitive:
            now = time.monotonic()
            self._web_sensitive_times = [t for t in self._web_sensitive_times if now - t < 60.0]
            if len(self._web_sensitive_times) >= MAX_WEB_SENSITIVE_PER_MINUTE:
                return f"网页敏感操作 1 分钟内已达 {MAX_WEB_SENSITIVE_PER_MINUTE} 次速率上限，请稍候继续"
            self._web_sensitive_times.append(now)
        self._steps += 1
        return ""
