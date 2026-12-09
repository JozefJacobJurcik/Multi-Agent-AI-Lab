"""Model fallback for puzzles without a supported deterministic solver."""

from __future__ import annotations

import json


_PUZZLE_SCHEMAS = {
    "kenken": (
        '{"size": 4, "clues": [[0,0,0,0], ...], "cages": '
        '[{"cells": [[0,0], ...], "target": 6, "operation": "+"}]}'
    ),
    "kakuro": (
        '{"size": [height,width], "runs": '
        '[{"cells": [[0,1], ...], "sum": 16}]}'
    ),
    "futoshiki": (
        '{"size": 4, "clues": [[0,0,0,0], ...], "inequalities": '
        '[{"first": [0,0], "second": [0,1], "relation": "<"}]}'
    ),
    "skyscrapers": (
        '{"size": 4, "clues": [[0,0,0,0], ...], "visibility": '
        '{"top": [0,0,0,0], "bottom": [0,0,0,0], '
        '"left": [0,0,0,0], "right": [0,0,0,0]}}'
    ),
    "nonogram": '{"rows": [[1,2], ...], "columns": [[2,1], ...]}',
    "n_queens": '{"size": 8, "queens": [[0,2], ...]}',
    "minesweeper": '{"clues": [[-1,1,...], ...], "mines": 5}',
    "slitherlink": '{"clues": [[3,null,...], ...]}',
    "hashi": '{"size": [height,width], "islands": [[row,column,bridges], ...]}',
    "graph_coloring": '{"nodes": ["A","B"], "edges": [["A","B"]], "colors": 3}',
    "sudoku": (
        '{"size": 9, "box_width": 3, "box_height": 3, '
        '"clues": [[0,0,...], ...], "cages": [], "variants": '
        '{"diagonal": false, "anti_knight": false, "anti_king": false, "nonconsecutive": false}}'
    ),
}


def extract_puzzle_data(text: str, puzzle_type: str) -> dict:
    """Convert prose into a solver-specific JSON structure without solving the puzzle."""
    schema = _PUZZLE_SCHEMAS.get(puzzle_type)
    if schema is None:
        raise ValueError(f"no structured-data schema exists for puzzle type {puzzle_type!r}")

    import llm

    response = llm.chat(
        [
            {
                "role": "system",
                "content": (
                    "Extract puzzle dimensions, clues, and rules into the requested JSON schema. "
                    "Do not solve the puzzle or invent missing information. Use 0 for blank numeric "
                    "grid cells and null for absent clues. Use zero-based row and column indices. "
                    "Return only a JSON object."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Puzzle type: {puzzle_type}\nRequired JSON shape: {schema}\n\n"
                    f"Puzzle text:\n{text}"
                ),
            },
        ],
        temperature=0,  # Structured extraction should favor consistent, low-variance output.
        seed=7,  # Keep extraction behavior repeatable across runs where the endpoint supports seeds.
        max_tokens=2000,  # Allow detailed clue/cage data while bounding parser output length.
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content
    if not isinstance(content, str) or not content.strip():
        raise ValueError("the puzzle parser model returned no data")
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("the puzzle parser model response was not valid JSON") from error
    if not isinstance(result, dict):
        raise ValueError("the puzzle parser model response must be a JSON object")
    return result


def solve_with_model(text: str, feedback: str | None = None) -> list[list[int]]:
    """Ask the configured OpenAI-compatible endpoint for a grid answer.

    The import is deferred so known-solvable puzzles do not require model dependencies or settings.
    """
    import llm

    user_message = (
        "Solve this puzzle and return only a JSON object in this form: "
        '{"answer": [[integer, ...], ...]}. '
        "Do not include markdown or any text outside the JSON object.\n\n"
        f"Puzzle:\n{text}"
    )
    if feedback:
        user_message += f"\n\nThe previous proposal failed this check: {feedback}. Correct it."

    response = llm.chat([
        {
            "role": "system",
            "content": "You solve puzzles accurately and return the requested JSON grid only.",
        },
        {"role": "user", "content": user_message},
    ],
        temperature=0,  # A single exact grid is preferable to creative variation.
        seed=7,  # Make repeated attempts reproducible where the endpoint supports seeds.
        max_tokens=1000,  # A grid needs few tokens; cap runaway prose or oversized output.
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content
    if not isinstance(content, str) or not content.strip():
        raise ValueError("the puzzle model returned no solution text")

    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("the puzzle model response was not valid JSON") from error
    if not isinstance(result, dict):
        raise ValueError("the puzzle model response must be a JSON object")
    answer = result.get("answer")
    if (not isinstance(answer, list) or not answer
            or any(not isinstance(row, list) or not row for row in answer)
            or any(len(row) != len(answer[0]) for row in answer)
            or any(type(value) is not int for row in answer for value in row)):
        raise ValueError("the puzzle model response must contain a rectangular integer grid")
    return answer
