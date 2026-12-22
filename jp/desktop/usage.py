"""What the person's API key has been charged through JP: an estimate from token counts and list prices."""

from __future__ import annotations

import json
from datetime import date

from jp import DATA, llm

FILE = DATA / "usage.json"
# USD per million tokens (input, output), list prices of December 2026; web searches USD 10 per 1,000.
PRICES = {llm.MODEL: (4.0, 20.0), llm.FAST_MODEL: (2.0, 10.0)}
SEARCH = 0.01
# first guesses until this PC has its own averages
START = {"score": 0.03, "prep": 0.40, "import": 0.10}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"months": {}, "tasks": {}}


def cost(model: str, usage) -> float:
    price_in, price_out = PRICES.get(model, PRICES[llm.MODEL])
    n = lambda k: getattr(usage, k, None) or 0  # noqa: E731
    tokens_in = n("input_tokens") + 1.25 * n("cache_creation_input_tokens") + 0.05 * n("cache_read_input_tokens")
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    return (tokens_in * price_in + n("output_tokens") * price_out) / 1e6 + searches * SEARCH


class Meter:
    """Adds up model calls. `task` says what is running, so averages can be shown before the next one."""

    def __init__(self):
        self.pending = 0.0

    def hook(self, model: str, usage) -> None:
        if usage is None:
            return
        c = cost(model, usage)
        self.pending += c
        d = _load()
        m = date.today().strftime("%Y-%m")
        d["months"][m] = round(d["months"].get(m, 0) + c, 5)
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(d), encoding="utf-8")

    def done(self, task: str) -> None:
        """Close one item (a scored job, a prepared CV): its cost goes into that task's average."""
        if self.pending:
            d = _load()
            n, total = d["tasks"].get(task, [0, 0.0])
            d["tasks"][task] = [n + 1, round(total + self.pending, 5)]
            FILE.write_text(json.dumps(d), encoding="utf-8")
        self.pending = 0.0


def summary() -> dict:
    d = _load()
    each = {k: round(d["tasks"][k][1] / d["tasks"][k][0], 3) if d["tasks"].get(k, [0])[0] >= 3 else v for k, v in START.items()}
    return {"month": round(d["months"].get(date.today().strftime("%Y-%m"), 0), 2), "each": each}
