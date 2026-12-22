"""Apply jp.wording to every claim that can render."""

from __future__ import annotations

from rac.graph import ResumeGraph

from jp import persona, wording
from jp.cv import renderable, section_of

def is_confidential(position_id: str | None) -> bool:
    """Positions under an NDA (persona.yaml `wording.confidential_positions`)."""
    return position_id in persona.get()["wording"]["confidential_positions"]


def claim_problems(graph: ResumeGraph) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for c in graph.document.claims:
        if not renderable(c):
            continue
        msgs = wording.problems(c.text, section=section_of(c), confidential=is_confidential(c.position_id))
        if msgs:
            out[c.id] = msgs
    return out
