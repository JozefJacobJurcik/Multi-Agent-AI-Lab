"""Classify and solve gate puzzles, returning proposals to the Conductor."""

from __future__ import annotations

from collections.abc import Callable

from core.store import Proposal, SharedStore
from player.puzzle_classifier import PuzzleType, classify_puzzle
from player.puzzle_knownsolver import (
    KNOWN_SOLVER_TYPES,
    parse_sudoku,
    solve_known_puzzle,
    solve_sudoku,
    solve_sudoku_data,
)
from player.puzzle_modelcall import extract_puzzle_data, solve_with_model


class Player:
    def propose(self, item: dict, store: SharedStore, query: Callable[..., dict],
                feedback: str | None) -> Proposal | None:
        """Return a solved grid, or None when the puzzle text is unavailable."""
        text = item.get("text")
        if not isinstance(text, str):
            return None

        puzzle_type = classify_puzzle(text)
        if puzzle_type not in KNOWN_SOLVER_TYPES:
            return _model_proposal(text, feedback)

        if puzzle_type is PuzzleType.SUDOKU and "cage" not in text.lower():
            sudoku = parse_sudoku(text)
            if sudoku is not None:
                solution = solve_sudoku(sudoku)
                if solution is not None:
                    return Proposal(solution, [], 1.0, "Player")
                return _model_proposal(text, feedback)

        try:
            data = extract_puzzle_data(text, puzzle_type.value)
        except ValueError:
            return _model_proposal(text, feedback)
        if puzzle_type is PuzzleType.SUDOKU:
            solution = solve_sudoku_data(data)
        else:
            solution = solve_known_puzzle(puzzle_type, data)
        if solution is None:
            return _model_proposal(text, feedback)
        return Proposal(solution, [], 1.0, "Player")


def _model_proposal(text: str, feedback: str | None) -> Proposal:
    return Proposal(solve_with_model(text, feedback), [], 0.6, "Player")
