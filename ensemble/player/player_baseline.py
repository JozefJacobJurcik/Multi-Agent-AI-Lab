"""A model-only baseline for the Gate puzzle task.

The model sees the puzzle prompt and returns either a rectangular integer grid or a skip choice.
Unlike Player, this baseline does no classification, parsing, or deterministic solving.
"""

from __future__ import annotations

import json

from core.store import Proposal, SharedStore


class PlayerBaseline:
    def propose(self, item: dict, _store: SharedStore, _query, _feedback: str | None) -> Proposal | None:
        """Ask the model once to solve the puzzle; return None to have the Conductor skip it."""
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            return None

        import llm

        response = llm.chat(
            [
                {
                    "role": "system",
                    "content": (
                        "Solve the given puzzle. Return only a JSON object in exactly "
                        "one of these forms: "
                        '{"action":"answer","answer":[[integer,...],...]}; or '
                        '{"action":"skip"} if you cannot solve it. '
                        "The answer must be a non-empty rectangular grid of integers. "
                        "Do not include markdown or any text outside the JSON object."
                    ),
                },
                {"role": "user", "content": f"Puzzle:\n{text}"},
            ],
            temperature=0,  # Prefer a consistent exact answer over varied candidate grids.
            seed=7,  # Make the baseline repeatable where the endpoint supports seeds.
            max_tokens=1000,  # Enough for a grid plus the JSON wrapper, while bounding output.
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            return None
        try:
            result = json.loads(content)
        except json.JSONDecodeError:
            return None
        if not isinstance(result, dict) or result.get("action") != "answer":
            return None

        answer = result.get("answer")
        if not _is_grid(answer):
            return None
        return Proposal(answer, [], 0.0, "PlayerBaseline")


def _is_grid(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and isinstance(value[0], list)
        and bool(value[0])
        and all(
            isinstance(row, list)
            and len(row) == len(value[0])
            and all(type(cell) is int for cell in row)
            for row in value
        )
    )
