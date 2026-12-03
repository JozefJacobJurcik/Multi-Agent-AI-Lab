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
            solution = solve_with_model(text, feedback)
            return Proposal(solution, [], 0.6, "Player")

        if puzzle_type is PuzzleType.SUDOKU and "cage" not in text.lower():
            sudoku = parse_sudoku(text)
            if sudoku is not None:
                solution = solve_sudoku(sudoku)
                if solution is None:
                    raise ValueError("the deterministic Sudoku solver found no solution")
                return Proposal(solution, [], 1.0, "Player")

        data = extract_puzzle_data(text, puzzle_type.value)
        if puzzle_type is PuzzleType.SUDOKU:
            solution = solve_sudoku_data(data)
        else:
            solution = solve_known_puzzle(puzzle_type, data)
        if solution is None:
            raise ValueError(f"the deterministic {puzzle_type.value} solver found no solution")
        return Proposal(solution, [], 1.0, "Player")
