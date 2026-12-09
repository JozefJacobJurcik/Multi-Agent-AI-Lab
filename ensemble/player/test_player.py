import json
import sys
from types import SimpleNamespace

import pytest

from core.store import SharedStore
from player import player
from player.player import Player
from player.player_baseline import PlayerBaseline
from player.puzzle_classifier import PuzzleType, classify_puzzle
from player.puzzle_knownsolver import solve_known_puzzle
from player.puzzle_modelcall import extract_puzzle_data, solve_with_model


def arena_prompt(size: int, box_width: int, box_height: int, entries: list[str]) -> str:
    return (
        "The door is locked. To open it, complete this grid. "
        f"The grid is {size} cells wide and {size} cells tall, divided into boxes "
        f"{box_width} cells wide and {box_height} cells tall. "
        f"Every row, every column and every box must hold each of the numbers 1 to {size} "
        "exactly once. Reading row by row from the top left, the entries are: "
        f"{', '.join(entries)}. A dash is an empty cell. "
        'Reply with {"action": "answer", "to": "gate-1", "answer": [[...], ...]}: '
        "a list of the rows, top to bottom, each a list of the numbers from left to right."
    )


def expected_grid(size: int, box_width: int, box_height: int) -> list[list[int]]:
    return [
        [
            (row * box_width + row // box_height + column) % size + 1
            for column in range(size)
        ]
        for row in range(size)
    ]


def check_grid(grid: list[list[int]], size: int, box_width: int, box_height: int) -> None:
    numbers = set(range(1, size + 1))
    assert len(grid) == size
    assert all(len(row) == size and set(row) == numbers for row in grid)
    assert all({grid[row][column] for row in range(size)} == numbers for column in range(size))
    for top in range(0, size, box_height):
        for left in range(0, size, box_width):
            box = {
                grid[row][column]
                for row in range(top, top + box_height)
                for column in range(left, left + box_width)
            }
            assert box == numbers


@pytest.mark.parametrize(
    ("size", "box_width", "box_height"),
    [(4, 2, 2), (6, 3, 2), (9, 3, 3)],
)
def test_solves_arena_format_grids(size: int, box_width: int, box_height: int) -> None:
    expected = expected_grid(size, box_width, box_height)
    entries = [
        str(value) if index % 2 else "-"
        for index, value in enumerate(value for row in expected for value in row)
    ]
    item = {"id": "gate-1", "text": arena_prompt(size, box_width, box_height, entries)}

    def unexpected_query(*args, **kwargs):
        raise AssertionError("the Player must not query the arena")

    proposal = Player().propose(item, SharedStore(), unexpected_query, None)

    assert proposal is not None
    assert proposal.author == "Player"
    assert proposal.supporting == []
    check_grid(proposal.answer, size, box_width, box_height)
    for index, entry in enumerate(entries):
        if entry != "-":
            row, column = divmod(index, size)
            assert proposal.answer[row][column] == int(entry)


def test_unsolvable_sudoku_falls_back_to_model(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = expected_grid(4, 2, 2)
    calls = []

    def model_solution(text: str, feedback: str | None) -> list[list[int]]:
        calls.append((text, feedback))
        return expected

    monkeypatch.setattr(player, "solve_with_model", model_solution)
    entries = ["1", "1"] + ["-"] * 14
    item = {"id": "gate-1", "text": arena_prompt(4, 2, 2, entries)}
    proposal = Player().propose(item, SharedStore(), lambda **kwargs: {}, None)

    assert proposal is not None
    assert proposal.answer == expected
    assert proposal.confidence == 0.6
    assert calls == [(item["text"], None)]


def test_failed_puzzle_extraction_falls_back_to_model(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = [[1, 2], [2, 1]]
    item = {
        "id": "gate-1",
        "text": "Futoshiki: the left cell is less than the right cell.",
    }

    def failed_extraction(text: str, puzzle_type: str) -> dict:
        raise ValueError("invalid extracted puzzle data")

    monkeypatch.setattr(player, "extract_puzzle_data", failed_extraction)
    monkeypatch.setattr(player, "solve_with_model", lambda text, feedback: expected)

    proposal = Player().propose(item, SharedStore(), lambda **kwargs: {}, None)

    assert proposal is not None
    assert proposal.answer == expected
    assert proposal.confidence == 0.6


def test_unsolved_known_puzzle_falls_back_to_model(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = [[1, 2], [2, 1]]
    item = {
        "id": "gate-1",
        "text": "Futoshiki: the left cell is less than the right cell.",
    }
    monkeypatch.setattr(player, "extract_puzzle_data", lambda text, puzzle_type: {})
    monkeypatch.setattr(player, "solve_known_puzzle", lambda puzzle_type, data: None)
    monkeypatch.setattr(player, "solve_with_model", lambda text, feedback: expected)

    proposal = Player().propose(item, SharedStore(), lambda **kwargs: {}, None)

    assert proposal is not None
    assert proposal.answer == expected
    assert proposal.confidence == 0.6


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Every row, column and box contains each number exactly once.", PuzzleType.SUDOKU),
        ("KenKen arithmetic cages have target products.", PuzzleType.KENKEN),
        ("Kakuro crossing runs must match their sum clues.", PuzzleType.KAKURO),
        ("Futoshiki signs show which adjacent number is greater.", PuzzleType.FUTOSHIKI),
        ("Skyscraper visibility clues count the visible towers.", PuzzleType.SKYSCRAPERS),
        ("Nonogram row and column clues describe runs of filled cells.", PuzzleType.NONOGRAM),
        ("N queens must not share a diagonal.", PuzzleType.N_QUEENS),
        ("Minesweeper numbers count adjacent hidden mines.", PuzzleType.MINESWEEPER),
        ("Slitherlink numbers count edges in one continuous loop.", PuzzleType.SLITHERLINK),
        ("Hashi bridges connect numbered islands without crossings.", PuzzleType.HASHI),
        ("Map coloring gives adjacent regions different colors.", PuzzleType.GRAPH_COLORING),
        ("Cryptarithm SEND + MORE = MONEY assigns one digit per letter.", PuzzleType.CRYPTARITHM),
        ("Zebra logic riddle matches people, pets and houses from clues.", PuzzleType.ZEBRA),
        ("Knights and knaves make statements that are true or false.", PuzzleType.KNIGHTS_KNAVES),
        ("A mysterious puzzle with words and clues.", PuzzleType.UNKNOWN),
    ],
)
def test_classifies_grid_puzzle_families(text: str, expected: PuzzleType) -> None:
    assert classify_puzzle(text) is expected


@pytest.mark.parametrize(
    ("puzzle_type", "data"),
    [
        (PuzzleType.KENKEN, {
            "size": 2, "clues": [[0, 0], [0, 0]],
            "cages": [
                {"cells": [[0, 0]], "target": 1, "operation": "="},
                {"cells": [[0, 1]], "target": 2, "operation": "="},
                {"cells": [[1, 0]], "target": 2, "operation": "="},
                {"cells": [[1, 1]], "target": 1, "operation": "="},
            ],
        }),
        (PuzzleType.KAKURO, {
            "size": [2, 2],
            "runs": [
                {"cells": [[0, 0], [0, 1]], "sum": 3},
                {"cells": [[1, 0], [1, 1]], "sum": 3},
                {"cells": [[0, 0], [1, 0]], "sum": 3},
                {"cells": [[0, 1], [1, 1]], "sum": 3},
            ],
        }),
        (PuzzleType.FUTOSHIKI, {
            "size": 2, "clues": [[0, 0], [0, 0]],
            "inequalities": [{"first": [0, 0], "second": [0, 1], "relation": "<"}],
        }),
        (PuzzleType.SKYSCRAPERS, {
            "size": 2, "clues": [[0, 0], [0, 0]],
            "visibility": {
                "top": [2, 1], "bottom": [1, 2], "left": [2, 1], "right": [1, 2],
            },
        }),
        (PuzzleType.NONOGRAM, {"rows": [[1], [1]], "columns": [[1], [1]]}),
        (PuzzleType.N_QUEENS, {"size": 4, "queens": []}),
        (PuzzleType.MINESWEEPER, {"clues": [[1, -1]], "mines": 1}),
        (PuzzleType.SLITHERLINK, {"clues": [[2, 2], [2, 2]]}),
        (PuzzleType.HASHI, {"size": [1, 2], "islands": [[0, 0, 1], [0, 1, 1]]}),
        (PuzzleType.GRAPH_COLORING, {
            "nodes": ["a", "b", "c"],
            "edges": [["a", "b"], ["b", "c"], ["a", "c"]],
            "colors": 3,
        }),
    ],
)
def test_deterministic_solver_registry_solves_grid_families(
    puzzle_type: PuzzleType, data: dict
) -> None:
    answer = solve_known_puzzle(puzzle_type, data)
    assert answer is not None
    assert answer and all(isinstance(row, list) and row for row in answer)
    assert all(type(value) is int for row in answer for value in row)
    if puzzle_type in {PuzzleType.KENKEN, PuzzleType.FUTOSHIKI, PuzzleType.SKYSCRAPERS}:
        size = len(answer)
        expected = set(range(1, size + 1))
        assert all(set(row) == expected for row in answer)
        assert all({answer[row][column] for row in range(size)} == expected
                   for column in range(size))
    if puzzle_type is PuzzleType.KAKURO:
        for run in data["runs"]:
            values = [answer[row][column] for row, column in run["cells"]]
            assert sum(values) == run["sum"]
            assert len(values) == len(set(values))
    if puzzle_type is PuzzleType.FUTOSHIKI:
        for constraint in data["inequalities"]:
            (r1, c1), (r2, c2) = constraint["first"], constraint["second"]
            assert answer[r1][c1] < answer[r2][c2]
    if puzzle_type is PuzzleType.SKYSCRAPERS:
        visibility = data["visibility"]
        visible = lambda line: sum(
            value > max(line[:index], default=0) for index, value in enumerate(line)
        )
        assert [visible([answer[row][column] for row in range(2)])
                for column in range(2)] == visibility["top"]
        assert [visible([answer[row][column] for row in range(1, -1, -1)])
                for column in range(2)] == visibility["bottom"]
    if puzzle_type is PuzzleType.NONOGRAM:
        assert [[int(value) for value in row] for row in answer] in (
            [[1, 0], [0, 1]], [[0, 1], [1, 0]],
        )
    if puzzle_type is PuzzleType.N_QUEENS:
        positions = [row.index(1) for row in answer]
        assert all(sum(row) == 1 for row in answer)
        assert len(set(positions)) == len(positions)
        assert len({row - column for row, column in enumerate(positions)}) == len(positions)
        assert len({row + column for row, column in enumerate(positions)}) == len(positions)
    if puzzle_type is PuzzleType.MINESWEEPER:
        assert answer[0] == [1, 1]
    if puzzle_type is PuzzleType.SLITHERLINK:
        assert answer == [[9, 3], [12, 6]]
    if puzzle_type is PuzzleType.HASHI:
        assert answer == [[4, 64]]
    if puzzle_type is PuzzleType.GRAPH_COLORING:
        colors = dict(zip(data["nodes"], answer[0]))
        assert all(colors[left] != colors[right] for left, right in data["edges"])


def test_unknown_puzzle_uses_model_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = [[1, 2], [2, 1]]
    fake_llm = SimpleNamespace(
        chat=lambda messages, **options: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"answer": [[1, 2], [2, 1]]}'))]
        )
    )
    monkeypatch.setitem(sys.modules, "llm", fake_llm)
    item = {"id": "gate-1", "text": "Solve this 4 by 4 puzzle."}
    proposal = Player().propose(item, SharedStore(), lambda **kwargs: {}, None)

    assert classify_puzzle(item["text"]) is PuzzleType.UNKNOWN
    assert proposal is not None
    assert proposal.answer == answer
    assert proposal.confidence == 0.6


def test_classified_type_without_a_grid_solver_uses_model_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_llm = SimpleNamespace(
        chat=lambda messages, **options: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"answer": [[1]]}'))]
        )
    )
    monkeypatch.setitem(sys.modules, "llm", fake_llm)
    text = "Cryptarithm: SEND + MORE = MONEY assigns one digit per letter."

    proposal = Player().propose(
        {"id": "gate-1", "text": text}, SharedStore(), lambda **kwargs: {}, None
    )

    assert classify_puzzle(text) is PuzzleType.CRYPTARITHM
    assert proposal is not None
    assert proposal.answer == [[1]]


def test_model_extracts_futoshiki_data_before_deterministic_solve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_llm = SimpleNamespace(
        chat=lambda messages, **options: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(
                content='{"size": 2, "clues": [[0,0],[0,0]], "inequalities": '
                        '[{"first": [0,0], "second": [0,1], "relation": "<"}]}'
            ))]
        )
    )
    monkeypatch.setitem(sys.modules, "llm", fake_llm)
    item = {"id": "gate-1", "text": "Futoshiki: the left cell is less than the right cell."}

    proposal = Player().propose(item, SharedStore(), lambda **kwargs: {}, None)

    assert proposal is not None
    assert proposal.answer == [[1, 2], [2, 1]]


def test_all_player_model_calls_set_temperature_seed_and_token_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contents = iter([
        '{"size": 1}',
        '{"answer": [[1]]}',
        '{"action": "answer", "answer": [[1]]}',
    ])
    call_options = []

    def fake_chat(messages, **options):
        call_options.append(options)
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=next(contents)),
            )],
        )

    monkeypatch.setitem(sys.modules, "llm", SimpleNamespace(chat=fake_chat))

    assert extract_puzzle_data("puzzle", "sudoku") == {"size": 1}
    assert solve_with_model("puzzle") == [[1]]
    baseline = PlayerBaseline().propose({"text": "puzzle"}, SharedStore(), None, None)

    assert baseline is not None and baseline.answer == [[1]]
    assert call_options == [
        {"temperature": 0, "seed": 7, "max_tokens": 2000, "response_format": {"type": "json_object"}},
        {"temperature": 0, "seed": 7, "max_tokens": 1000, "response_format": {"type": "json_object"}},
        {"temperature": 0, "seed": 7, "max_tokens": 1000, "response_format": {"type": "json_object"}},
    ]


def test_killer_sudoku_uses_model_for_cage_extraction_and_solver_for_solution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    solution = [[1, 2, 3, 4], [3, 4, 1, 2], [2, 1, 4, 3], [4, 3, 2, 1]]
    cages = [
        {"cells": [[row, column]], "target": value, "operation": "="}
        for row, values in enumerate(solution)
        for column, value in enumerate(values)
    ]
    fake_llm = SimpleNamespace(chat=lambda messages, **options: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "size": 4,
            "box_width": 2,
            "box_height": 2,
            "clues": [[0] * 4 for _ in range(4)],
            "cages": cages,
            "variants": {},
        })))]
    ))
    monkeypatch.setitem(sys.modules, "llm", fake_llm)
    proposal = Player().propose(
        {"id": "gate-1", "text": "Killer Sudoku: each cage has a target."},
        SharedStore(),
        lambda **kwargs: {},
        None,
    )

    assert proposal is not None
    assert proposal.answer == solution
