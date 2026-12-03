"""Deterministic solvers for puzzle formats supported directly by the team."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from math import prod
from typing import TypeAlias

from player.puzzle_classifier import PuzzleType

Grid: TypeAlias = list[list[int]]
KNOWN_SOLVER_TYPES = frozenset({
    PuzzleType.SUDOKU,
    PuzzleType.KENKEN,
    PuzzleType.KAKURO,
    PuzzleType.FUTOSHIKI,
    PuzzleType.SKYSCRAPERS,
    PuzzleType.NONOGRAM,
    PuzzleType.N_QUEENS,
    PuzzleType.MINESWEEPER,
    PuzzleType.SLITHERLINK,
    PuzzleType.HASHI,
    PuzzleType.GRAPH_COLORING,
})


_GRID_DESCRIPTION = re.compile(
    r"grid is (\d+) cells wide and (\d+) cells tall, divided into "
    r"boxes (\d+) cells wide and (\d+) cells tall",
    re.IGNORECASE,
)
_ENTRIES = re.compile(r"entries are:\s*(.*?)\s*\.?\s*A dash is an empty cell", re.IGNORECASE)


@dataclass(frozen=True)
class SudokuPuzzle:
    size: int
    box_width: int
    box_height: int
    clues: tuple[int, ...]


def parse_sudoku(text: str) -> SudokuPuzzle | None:
    """Parse dimensions, box geometry, and row-major clues from an arena puzzle paragraph."""
    description = _GRID_DESCRIPTION.search(text)
    entries = _ENTRIES.search(text)
    if description is None or entries is None:
        return None

    width, height, box_width, box_height = map(int, description.groups())
    if (width != height or width < 1 or box_width < 1 or box_height < 1
            or width % box_width or height % box_height
            or box_width * box_height != width):
        return None

    tokens = [token.strip() for token in entries.group(1).split(",")]
    if len(tokens) != width * height:
        return None

    clues: list[int] = []
    for token in tokens:
        if token in {"-", "–", "—"}:
            clues.append(0)
        elif token.isdecimal():
            value = int(token)
            if not 1 <= value <= width:
                return None
            clues.append(value)
        else:
            return None

    return SudokuPuzzle(width, box_width, box_height, tuple(clues))


def solve_sudoku(puzzle: SudokuPuzzle, cages: list[dict] | None = None,
                 variants: dict | None = None) -> list[list[int]] | None:
    """Solve a generalized Sudoku using bitmask constraints and minimum-remaining-values search."""
    size = puzzle.size
    box_width = puzzle.box_width
    box_height = puzzle.box_height
    box_columns = size // box_width
    box_count = (size // box_height) * box_columns
    rows = [0] * size
    columns = [0] * size
    boxes = [0] * box_count
    grid = list(puzzle.clues)
    blanks: list[int] = []
    cage_by_cell: dict[int, int] = {}
    cage_values = [[] for _ in cages or []]

    for cage_index, cage in enumerate(cages or []):
        if not isinstance(cage, dict) or not isinstance(cage.get("cells"), list):
            return None
        for cell in cage["cells"]:
            if (not isinstance(cell, list) or len(cell) != 2 or
                    any(type(part) is not int or not 0 <= part < size for part in cell)):
                return None
            position = cell[0] * size + cell[1]
            if position in cage_by_cell:
                return None
            cage_by_cell[position] = cage_index
            if puzzle.clues[position]:
                cage_values[cage_index].append(puzzle.clues[position])

    for position, value in enumerate(grid):
        row, column = divmod(position, size)
        box = (row // box_height) * box_columns + column // box_width
        if value == 0:
            blanks.append(position)
            continue
        bit = 1 << value
        if rows[row] & bit or columns[column] & bit or boxes[box] & bit:
            return None
        rows[row] |= bit
        columns[column] |= bit
        boxes[box] |= bit

    all_values = (1 << (size + 1)) - 2

    def search() -> bool:
        if not blanks:
            return (all(_cage_complete(cage, cage_values[index])
                        for index, cage in enumerate(cages or []))
                    and _valid_sudoku_variants(grid, size, variants or {}))

        best_index = -1
        best_candidates = 0
        fewest_candidates = size + 1
        for index, position in enumerate(blanks):
            row, column = divmod(position, size)
            box = (row // box_height) * box_columns + column // box_width
            candidates = all_values & ~(rows[row] | columns[column] | boxes[box])
            cage_index = cage_by_cell.get(position)
            if cage_index is not None:
                cage = cages[cage_index]
                allowed = 0
                for value in range(1, size + 1):
                    if (1 << value) & candidates and _cage_possible(
                            cage, cage_values[cage_index], value, size) and _variant_allows(
                                grid, position, value, size, variants or {}):
                        allowed |= 1 << value
                candidates = allowed
            elif variants:
                allowed = 0
                for value in range(1, size + 1):
                    if (1 << value) & candidates and _variant_allows(
                            grid, position, value, size, variants):
                        allowed |= 1 << value
                candidates = allowed
            count = candidates.bit_count()
            if count == 0:
                return False
            if count < fewest_candidates:
                best_index = index
                best_candidates = candidates
                fewest_candidates = count
                if count == 1:
                    break

        position = blanks.pop(best_index)
        row, column = divmod(position, size)
        box = (row // box_height) * box_columns + column // box_width
        cage_index = cage_by_cell.get(position)
        candidates = best_candidates
        while candidates:
            bit = candidates & -candidates
            candidates ^= bit
            value = bit.bit_length() - 1
            grid[position] = value
            rows[row] |= bit
            columns[column] |= bit
            boxes[box] |= bit
            if cage_index is not None:
                cage_values[cage_index].append(value)
            if search():
                return True
            if cage_index is not None:
                cage_values[cage_index].pop()
            rows[row] ^= bit
            columns[column] ^= bit
            boxes[box] ^= bit
            grid[position] = 0
        blanks.insert(best_index, position)
        return False

    if not search():
        return None
    return [grid[start:start + size] for start in range(0, len(grid), size)]


def is_valid_sudoku_solution(puzzle: SudokuPuzzle, solution: object) -> bool:
    """Check a proposed solution against the full Sudoku rules and every given entry."""
    size = puzzle.size
    if (not isinstance(solution, list) or len(solution) != size
            or any(not isinstance(row, list) or len(row) != size for row in solution)
            or any(type(value) is not int or not 1 <= value <= size
                   for row in solution for value in row)):
        return False

    expected = set(range(1, size + 1))
    if any(set(row) != expected for row in solution):
        return False
    if any({solution[row][column] for row in range(size)} != expected for column in range(size)):
        return False

    for top in range(0, size, puzzle.box_height):
        for left in range(0, size, puzzle.box_width):
            box = {
                solution[row][column]
                for row in range(top, top + puzzle.box_height)
                for column in range(left, left + puzzle.box_width)
            }
            if box != expected:
                return False

    return all(
        clue == 0 or solution[position // size][position % size] == clue
        for position, clue in enumerate(puzzle.clues)
    )


def solve_known_puzzle(puzzle_type: PuzzleType, data: dict) -> Grid | None:
    """Dispatch normalized puzzle data to its deterministic grid solver."""
    solvers = {
        PuzzleType.SUDOKU: solve_sudoku_data,
        PuzzleType.KENKEN: solve_kenken,
        PuzzleType.KAKURO: solve_kakuro,
        PuzzleType.FUTOSHIKI: solve_futoshiki,
        PuzzleType.SKYSCRAPERS: solve_skyscrapers,
        PuzzleType.NONOGRAM: solve_nonogram,
        PuzzleType.N_QUEENS: solve_n_queens,
        PuzzleType.MINESWEEPER: solve_minesweeper,
        PuzzleType.SLITHERLINK: solve_slitherlink,
        PuzzleType.HASHI: solve_hashi,
        PuzzleType.GRAPH_COLORING: solve_graph_coloring,
    }
    solver = solvers.get(puzzle_type)
    return solver(data) if solver is not None else None


def solve_sudoku_data(data: dict) -> Grid | None:
    size = data.get("size")
    box_width = data.get("box_width")
    box_height = data.get("box_height")
    clues = _number_grid(data.get("clues"), size, allow_zero=True)
    if (clues is None or not _valid_dimensions(size, box_width, box_height)
            or any(value > size for row in clues for value in row)):
        return None
    puzzle = SudokuPuzzle(size, box_width, box_height, tuple(value for row in clues for value in row))
    cages = data.get("cages", [])
    variants = data.get("variants", {})
    if not isinstance(cages, list) or not isinstance(variants, dict):
        return None
    if (set(variants) - {"diagonal", "anti_knight", "anti_king", "nonconsecutive"}
            or any(type(enabled) is not bool for enabled in variants.values())):
        return None
    solution = solve_sudoku(puzzle, cages, variants)
    if solution is None or not is_valid_sudoku_solution(puzzle, solution):
        return None

    if cages and not _check_cages(solution, cages):
        return None
    return solution


def solve_futoshiki(data: dict) -> Grid | None:
    size = data.get("size")
    clues = _number_grid(data.get("clues"), size, allow_zero=True)
    inequalities = data.get("inequalities", [])
    if clues is None or not _valid_latin_size(size) or not isinstance(inequalities, list):
        return None

    def valid(row: int, column: int, value: int, grid: Grid) -> bool:
        for constraint in inequalities:
            if isinstance(constraint, dict):
                first, second, relation = (
                    constraint.get("first"), constraint.get("second"), constraint.get("relation")
                )
            elif isinstance(constraint, list) and len(constraint) == 3:
                first, second, relation = constraint
            else:
                return False
            if (not isinstance(first, list) or not isinstance(second, list)
                    or len(first) != 2 or len(second) != 2
                    or any(type(part) is not int or not 0 <= part < size for part in first + second)
                    or relation not in ("<", ">", "=", "less", "greater", "equal")):
                return False
            r1, c1 = first
            r2, c2 = second
            if (r1, c1) == (row, column) and grid[r2][c2]:
                if not _compare(value, grid[r2][c2], relation):
                    return False
            elif (r2, c2) == (row, column) and grid[r1][c1]:
                if not _compare(grid[r1][c1], value, relation):
                    return False
        return True

    return _solve_latin(clues, valid)


def solve_kenken(data: dict) -> Grid | None:
    size = data.get("size")
    clues = _number_grid(data.get("clues", [[0] * size for _ in range(size)])
                         if isinstance(size, int) else None, size, allow_zero=True)
    cages = data.get("cages")
    if clues is None or not _valid_latin_size(size) or not isinstance(cages, list):
        return None
    cells_by_cage: dict[tuple[int, int], int] = {}
    for index, cage in enumerate(cages):
        if not isinstance(cage, dict) or not isinstance(cage.get("cells"), list):
            return None
        if (type(cage.get("target")) is not int or cage["target"] < 1
                or cage.get("operation") not in
                {"+", "add", "sum", "*", "x", "multiply", "product",
                 "-", "subtract", "difference", "/", "divide", "quotient", "=", "equal"}):
            return None
        for cell in cage["cells"]:
            if (not isinstance(cell, list) or len(cell) != 2 or
                    any(type(part) is not int or not 0 <= part < size for part in cell)):
                return None
            position = (cell[0], cell[1])
            if position in cells_by_cage:
                return None
            cells_by_cage[position] = index
    if len(cells_by_cage) != size * size:
        return None

    grid = [row[:] for row in clues]
    row_used = [set() for _ in range(size)]
    col_used = [set() for _ in range(size)]
    cages_used = [[] for _ in cages]
    for r in range(size):
        for c in range(size):
            value = grid[r][c]
            if value:
                if value in row_used[r] or value in col_used[c]:
                    return None
                row_used[r].add(value)
                col_used[c].add(value)
                cages_used[cells_by_cage[(r, c)]].append(value)

    def search() -> bool:
        best: tuple[int, int, list[int]] | None = None
        for r in range(size):
            for c in range(size):
                if grid[r][c]:
                    continue
                options = [v for v in range(1, size + 1)
                           if v not in row_used[r] and v not in col_used[c]
                           and _cage_possible(cages[cells_by_cage[(r, c)]],
                                              cages_used[cells_by_cage[(r, c)]], v, size)]
                if not options:
                    return False
                if best is None or len(options) < len(best[2]):
                    best = (r, c, options)
        if best is None:
            return all(_cage_complete(cage, cages_used[index])
                       for index, cage in enumerate(cages))

        r, c, options = best
        cage_index = cells_by_cage[(r, c)]
        for value in options:
            grid[r][c] = value
            row_used[r].add(value)
            col_used[c].add(value)
            cages_used[cage_index].append(value)
            if search():
                return True
            cages_used[cage_index].pop()
            col_used[c].remove(value)
            row_used[r].remove(value)
            grid[r][c] = 0
        return False

    return grid if search() else None


def solve_kakuro(data: dict) -> Grid | None:
    size = data.get("size")
    runs = data.get("runs")
    if (not isinstance(size, list) or len(size) != 2
            or any(type(value) is not int or value < 1 for value in size)
            or not isinstance(runs, list)):
        return None
    height, width = size
    run_cells: list[list[tuple[int, int]]] = []
    targets: list[int] = []
    participating: set[tuple[int, int]] = set()
    for run in runs:
        if not isinstance(run, dict) or not isinstance(run.get("cells"), list):
            return None
        cells = []
        for cell in run["cells"]:
            if (not isinstance(cell, list) or len(cell) != 2
                    or any(type(v) is not int for v in cell)
                    or not 0 <= cell[0] < height or not 0 <= cell[1] < width):
                return None
            cells.append((cell[0], cell[1]))
        target = run.get("sum")
        if (not cells or len(cells) > 9 or len(set(cells)) != len(cells)
                or type(target) is not int or not len(cells) <= target <= 9 * len(cells)):
            return None
        run_cells.append(cells)
        targets.append(target)
        participating.update(cells)
    if not participating:
        return None

    memberships: dict[tuple[int, int], list[int]] = {cell: [] for cell in participating}
    for index, cells in enumerate(run_cells):
        for cell in cells:
            memberships[cell].append(index)
    grid = [[0] * width for _ in range(height)]
    run_values = [set() for _ in runs]
    run_sums = [0] * len(runs)
    remaining = [len(cells) for cells in run_cells]
    positions = list(participating)

    def search() -> bool:
        cell = None
        choices = None
        for candidate in positions:
            r, c = candidate
            if grid[r][c]:
                continue
            options = []
            for value in range(1, 10):
                if all(value not in run_values[run] and
                       _sum_run_possible(run_sums[run] + value, remaining[run] - 1, targets[run])
                       for run in memberships[candidate]):
                    options.append(value)
            if not options:
                return False
            if choices is None or len(options) < len(choices):
                cell, choices = candidate, options
        if cell is None:
            return all(run_sums[i] == targets[i] for i in range(len(runs)))

        r, c = cell
        for value in choices:
            grid[r][c] = value
            for run in memberships[cell]:
                run_values[run].add(value)
                run_sums[run] += value
                remaining[run] -= 1
            if search():
                return True
            for run in memberships[cell]:
                run_values[run].remove(value)
                run_sums[run] -= value
                remaining[run] += 1
            grid[r][c] = 0
        return False

    return grid if search() else None


def solve_skyscrapers(data: dict) -> Grid | None:
    size = data.get("size")
    clues = _number_grid(data.get("clues", [[0] * size for _ in range(size)])
                         if isinstance(size, int) else None, size, allow_zero=True)
    visibility = data.get("visibility", {})
    if clues is None or not _valid_latin_size(size) or not isinstance(visibility, dict):
        return None
    sides = {side: visibility.get(side, [0] * size) for side in ("top", "bottom", "left", "right")}
    if any(not isinstance(values, list) or len(values) != size
           or any(type(value) is not int or not 0 <= value <= size for value in values)
           for values in sides.values()):
        return None

    def row_candidates(row_index: int):
        row: list[int] = []

        def place(column: int, used: set[int]):
            if column == size:
                if ((not sides["left"][row_index] or _visible(row) == sides["left"][row_index])
                        and (not sides["right"][row_index]
                             or _visible(row[::-1]) == sides["right"][row_index])):
                    yield tuple(row)
                return
            given = clues[row_index][column]
            values = [given] if given else range(1, size + 1)
            for value in values:
                if value in used:
                    continue
                row.append(value)
                if not sides["left"][row_index] or _visible(row) <= sides["left"][row_index]:
                    yield from place(column + 1, used | {value})
                row.pop()

        yield from place(0, set())

    grid: list[tuple[int, ...]] = []

    def search(row_index: int) -> bool:
        if row_index == size:
            return all(
                (not sides["top"][c] or _visible([grid[r][c] for r in range(size)]) == sides["top"][c])
                and (not sides["bottom"][c] or _visible([grid[r][c] for r in range(size)][::-1])
                     == sides["bottom"][c])
                for c in range(size)
            )
        for row in row_candidates(row_index):
            if any(row[c] in {previous[c] for previous in grid} for c in range(size)):
                continue
            grid.append(row)
            if search(row_index + 1):
                return True
            grid.pop()
        return False

    return [list(row) for row in grid] if search(0) else None


def solve_nonogram(data: dict) -> Grid | None:
    rows = data.get("rows")
    columns = data.get("columns")
    if (not isinstance(rows, list) or not rows or not isinstance(columns, list) or not columns
            or any(not _valid_line_clue(clue, len(columns)) for clue in rows)
            or any(not _valid_line_clue(clue, len(rows)) for clue in columns)):
        return None
    row_patterns = [_line_patterns(len(columns), clue) for clue in rows]
    column_patterns = [_line_patterns(len(rows), clue) for clue in columns]
    if any(not patterns for patterns in row_patterns + column_patterns):
        return None
    selected: list[tuple[int, ...]] = []
    possible_columns = [patterns[:] for patterns in column_patterns]

    def search(row_index: int) -> bool:
        if row_index == len(rows):
            return True
        for row in row_patterns[row_index]:
            filtered = [
                [pattern for pattern in possible_columns[c] if pattern[row_index] == row[c]]
                for c in range(len(columns))
            ]
            if any(not choices for choices in filtered):
                continue
            previous = possible_columns[:]
            possible_columns[:] = filtered
            selected.append(row)
            if search(row_index + 1):
                return True
            selected.pop()
            possible_columns[:] = previous
        return False

    return [[int(value) for value in row] for row in selected] if search(0) else None


def solve_n_queens(data: dict) -> Grid | None:
    size = data.get("size")
    fixed = data.get("queens", [])
    if type(size) is not int or size < 1 or size > 30 or not isinstance(fixed, list):
        return None
    fixed_by_row: dict[int, int] = {}
    for cell in fixed:
        if (not isinstance(cell, list) or len(cell) != 2 or
                any(type(value) is not int or not 0 <= value < size for value in cell)):
            return None
        row, column = cell
        if row in fixed_by_row and fixed_by_row[row] != column:
            return None
        fixed_by_row[row] = column
    positions = [-1] * size
    used_columns: set[int] = set()

    def search(row: int, descending: set[int], ascending: set[int]) -> bool:
        if row == size:
            return True
        candidates = [fixed_by_row[row]] if row in fixed_by_row else range(size)
        for column in candidates:
            if (column in used_columns or row - column in descending or row + column in ascending):
                continue
            positions[row] = column
            used_columns.add(column)
            descending.add(row - column)
            ascending.add(row + column)
            if search(row + 1, descending, ascending):
                return True
            positions[row] = -1
            used_columns.remove(column)
            descending.remove(row - column)
            ascending.remove(row + column)
        return False

    if not search(0, set(), set()):
        return None
    return [[int(column == positions[row]) for column in range(size)] for row in range(size)]


def solve_minesweeper(data: dict) -> Grid | None:
    clues = data.get("clues")
    if not isinstance(clues, list) or not clues or not isinstance(clues[0], list) or not clues[0]:
        return None
    height, width = len(clues), len(clues[0])
    if any(not isinstance(row, list) or len(row) != width for row in clues):
        return None
    if any(type(value) is not int or value < -1 or value > 8 for row in clues for value in row):
        return None
    hidden = [(r, c) for r in range(height) for c in range(width) if clues[r][c] == -1]
    index = {cell: i for i, cell in enumerate(hidden)}
    constraints = []
    for r in range(height):
        for c in range(width):
            if clues[r][c] < 0:
                continue
            neighbors = [(rr, cc) for rr in range(max(0, r - 1), min(height, r + 2))
                         for cc in range(max(0, c - 1), min(width, c + 2))
                         if (rr, cc) != (r, c)]
            unknown = [index[cell] for cell in neighbors if cell in index]
            target = clues[r][c]
            if target < 0 or target > len(unknown):
                return None
            constraints.append((unknown, target))
    total_mines = data.get("mines")
    if total_mines is not None and (type(total_mines) is not int or not 0 <= total_mines <= len(hidden)):
        return None
    assigned: list[int | None] = [None] * len(hidden)

    def possible() -> bool:
        for variables, target in constraints:
            known = sum(assigned[i] == 1 for i in variables)
            unknown_count = sum(assigned[i] is None for i in variables)
            if not known <= target <= known + unknown_count:
                return False
        if total_mines is not None:
            known = sum(value == 1 for value in assigned)
            unknown_count = sum(value is None for value in assigned)
            if not known <= total_mines <= known + unknown_count:
                return False
        return True

    def search() -> bool:
        unresolved = [index for index, value in enumerate(assigned) if value is None]
        if not unresolved:
            return all(sum(assigned[i] for i in variables) == target
                       for variables, target in constraints) and (
                           total_mines is None or sum(assigned) == total_mines)
        variable = max(
            unresolved,
            key=lambda index: sum(index in variables for variables, _ in constraints),
        )
        for value in (0, 1):
            assigned[variable] = value
            if possible() and search():
                return True
            assigned[variable] = None
        return False

    if not search():
        return None
    result = [row[:] for row in clues]
    for cell, value in zip(hidden, assigned):
        result[cell[0]][cell[1]] = value
    return result


def solve_graph_coloring(data: dict) -> Grid | None:
    nodes = data.get("nodes")
    edges = data.get("edges")
    color_count = data.get("colors")
    if (not isinstance(nodes, list) or not nodes or len(set(nodes)) != len(nodes)
            or not isinstance(edges, list) or type(color_count) is not int
            or not 1 <= color_count <= len(nodes)):
        return None
    index = {node: i for i, node in enumerate(nodes)}
    neighbors = [set() for _ in nodes]
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2 or edge[0] not in index or edge[1] not in index:
            return None
        a, b = index[edge[0]], index[edge[1]]
        if a == b:
            return None
        neighbors[a].add(b)
        neighbors[b].add(a)
    colors = [-1] * len(nodes)

    def search(remaining: set[int]) -> bool:
        if not remaining:
            return True
        vertex = max(remaining, key=lambda item: len({colors[n] for n in neighbors[item]}))
        forbidden = {colors[n] for n in neighbors[vertex] if colors[n] >= 0}
        for color in range(color_count):
            if color in forbidden:
                continue
            colors[vertex] = color
            if search(remaining - {vertex}):
                return True
            colors[vertex] = -1
        return False

    return [[color + 1 for color in colors]] if search(set(range(len(nodes)))) else None


def solve_slitherlink(data: dict) -> Grid | None:
    clues = data.get("clues")
    if not isinstance(clues, list) or not clues or not isinstance(clues[0], list) or not clues[0]:
        return None
    height, width = len(clues), len(clues[0])
    if any(not isinstance(row, list) or len(row) != width for row in clues):
        return None
    if any(value is not None and (type(value) is not int or not 0 <= value <= 3)
           for row in clues for value in row):
        return None

    h_edges = {(r, c): ("h", r, c) for r in range(height + 1) for c in range(width)}
    v_edges = {(r, c): ("v", r, c) for r in range(height) for c in range(width + 1)}
    constraints: list[tuple[list[tuple[str, int, int]], set[int]]] = []
    for r in range(height):
        for c in range(width):
            if clues[r][c] is not None:
                constraints.append(([h_edges[r, c], h_edges[r + 1, c],
                                     v_edges[r, c], v_edges[r, c + 1]], {clues[r][c]}))
    for r in range(height + 1):
        for c in range(width + 1):
            incident = []
            if c > 0:
                incident.append(h_edges[r, c - 1])
            if c < width:
                incident.append(h_edges[r, c])
            if r > 0:
                incident.append(v_edges[r - 1, c])
            if r < height:
                incident.append(v_edges[r, c])
            constraints.append((incident, {0, 2}))

    edge_values: dict[tuple[str, int, int], int | None] = {
        edge: None for edge in list(h_edges.values()) + list(v_edges.values())
    }

    def propagate(values: dict[tuple[str, int, int], int | None]) -> bool:
        changed = True
        while changed:
            changed = False
            for variables, targets in constraints:
                known = sum(values[var] == 1 for var in variables)
                unknown = [var for var in variables if values[var] is None]
                viable = [target for target in targets if known <= target <= known + len(unknown)]
                if not viable:
                    return False
                for var in unknown:
                    allowed = {
                        value for value in (0, 1)
                        if any(known + value <= target <= known + value + len(unknown) - 1
                               for target in viable)
                    }
                    if not allowed:
                        return False
                    if len(allowed) == 1:
                        values[var] = allowed.pop()
                        changed = True
        return True

    def one_loop(values: dict[tuple[str, int, int], int | None]) -> bool:
        active = [edge for edge, value in values.items() if value == 1]
        if not active:
            return False
        adjacency: dict[tuple[int, int], set[tuple[int, int]]] = {}
        for orientation, r, c in active:
            if orientation == "h":
                a, b = (r, c), (r, c + 1)
            else:
                a, b = (r, c), (r + 1, c)
            adjacency.setdefault(a, set()).add(b)
            adjacency.setdefault(b, set()).add(a)
        if any(len(neighbors) != 2 for neighbors in adjacency.values()):
            return False
        seen = set()
        pending = [next(iter(adjacency))]
        while pending:
            vertex = pending.pop()
            if vertex in seen:
                continue
            seen.add(vertex)
            pending.extend(adjacency[vertex] - seen)
        return len(seen) == len(adjacency)

    def search(values: dict[tuple[str, int, int], int | None]) -> dict[tuple[str, int, int], int] | None:
        if not propagate(values):
            return None
        unknown = [edge for edge, value in values.items() if value is None]
        if not unknown:
            return {edge: int(value) for edge, value in values.items()} if one_loop(values) else None
        degree = Counter(edge for variables, _ in constraints for edge in variables)
        edge = max(unknown, key=lambda candidate: degree[candidate])
        for value in (0, 1):
            branch = values.copy()
            branch[edge] = value
            solution = search(branch)
            if solution is not None:
                return solution
        return None

    solution = search(edge_values)
    if solution is None:
        return None
    result = [[0] * width for _ in range(height)]
    for r in range(height):
        for c in range(width):
            mask = 0
            if solution[h_edges[r, c]]:
                mask |= 1
            if solution[v_edges[r, c + 1]]:
                mask |= 2
            if solution[h_edges[r + 1, c]]:
                mask |= 4
            if solution[v_edges[r, c]]:
                mask |= 8
            result[r][c] = mask
    return result


def solve_hashi(data: dict) -> Grid | None:
    size = data.get("size")
    islands_data = data.get("islands")
    if (not isinstance(size, list) or len(size) != 2 or
            any(type(value) is not int or value < 1 for value in size) or
            not isinstance(islands_data, list) or not islands_data):
        return None
    height, width = size
    islands: list[tuple[int, int, int]] = []
    for item in islands_data:
        if (not isinstance(item, list) or len(item) != 3 or
                any(type(value) is not int for value in item)):
            return None
        r, c, target = item
        if not 0 <= r < height or not 0 <= c < width or not 1 <= target <= 8:
            return None
        islands.append((r, c, target))
    if len({(r, c) for r, c, _ in islands}) != len(islands):
        return None

    edges: list[tuple[int, int]] = []
    for i, (r1, c1, _) in enumerate(islands):
        for j in range(i + 1, len(islands)):
            r2, c2, _ = islands[j]
            if r1 == r2 and not any(rr == r1 and min(c1, c2) < cc < max(c1, c2)
                                    for rr, cc, _ in islands):
                edges.append((i, j))
            elif c1 == c2 and not any(cc == c1 and min(r1, r2) < rr < max(r1, r2)
                                      for rr, cc, _ in islands):
                edges.append((i, j))
    if not edges:
        return None

    def cross(a: tuple[int, int], b: tuple[int, int]) -> bool:
        a1, a2 = (islands[a[0]][:2], islands[a[1]][:2])
        b1, b2 = (islands[b[0]][:2], islands[b[1]][:2])
        return (a1[0] == a2[0] and b1[1] == b2[1]
                and min(a1[1], a2[1]) < b1[1] < max(a1[1], a2[1])
                and min(b1[0], b2[0]) < a1[0] < max(b1[0], b2[0]))

    crossings = {(i, j) for i in range(len(edges)) for j in range(i + 1, len(edges))
                 if cross(edges[i], edges[j])}
    values = [None] * len(edges)
    incident = [[index for index, edge in enumerate(edges) if node in edge]
                for node in range(len(islands))]

    def connected(active: list[int]) -> bool:
        adjacency = [[] for _ in islands]
        for index in active:
            a, b = edges[index]
            adjacency[a].append(b)
            adjacency[b].append(a)
        reached, pending = {0}, [0]
        while pending:
            current = pending.pop()
            for neighbor in adjacency[current]:
                if neighbor not in reached:
                    reached.add(neighbor)
                    pending.append(neighbor)
        return len(reached) == len(islands)

    def search() -> bool:
        for node, (_, _, target) in enumerate(islands):
            assigned = [values[index] for index in incident[node]]
            total = sum(value or 0 for value in assigned)
            possible = sum(value is None for value in assigned) * 2
            if not total <= target <= total + possible:
                return False
        possible_adjacency = [[] for _ in islands]
        for index, (first, second) in enumerate(edges):
            if values[index] != 0:
                possible_adjacency[first].append(second)
                possible_adjacency[second].append(first)
        reachable, pending = {0}, [0]
        while pending:
            current = pending.pop()
            for neighbor in possible_adjacency[current]:
                if neighbor not in reachable:
                    reachable.add(neighbor)
                    pending.append(neighbor)
        if len(reachable) != len(islands):
            return False
        if all(value is not None for value in values):
            if any(sum(values[index] for index in incident[node]) != islands[node][2]
                   for node in range(len(islands))):
                return False
            active = [index for index, value in enumerate(values) if value]
            return connected(active)
        index = next(i for i, value in enumerate(values) if value is None)
        for value in (0, 1, 2):
            if value and any(values[b if a == index else a] for a, b in crossings
                             if index in (a, b) and values[b if a == index else a] is not None):
                continue
            values[index] = value
            if search():
                return True
            values[index] = None
        return False

    if not search():
        return None
    result = [[0] * width for _ in range(height)]
    shifts = {(1, 0): 0, (0, 1): 2, (-1, 0): 4, (0, -1): 6}
    for index, (first, second) in enumerate(edges):
        count = values[index]
        if not count:
            continue
        r1, c1, _ = islands[first]
        r2, c2, _ = islands[second]
        shift_a = shifts[(0 if r2 == r1 else (1 if r2 > r1 else -1),
                          0 if c2 == c1 else (1 if c2 > c1 else -1))]
        shift_b = shifts[(-((r2 > r1) - (r2 < r1)), -((c2 > c1) - (c2 < c1)))]
        result[r1][c1] |= count << shift_a
        result[r2][c2] |= count << shift_b
    return result


def _solve_latin(clues: Grid, extra: object) -> Grid | None:
    size = len(clues)
    grid = [row[:] for row in clues]
    rows = [set() for _ in range(size)]
    columns = [set() for _ in range(size)]
    for r in range(size):
        for c in range(size):
            value = grid[r][c]
            if value:
                if not 1 <= value <= size or value in rows[r] or value in columns[c]:
                    return None
                rows[r].add(value)
                columns[c].add(value)

    def search() -> bool:
        best = None
        for r in range(size):
            for c in range(size):
                if grid[r][c]:
                    continue
                options = [value for value in range(1, size + 1)
                           if value not in rows[r] and value not in columns[c]
                           and extra(r, c, value, grid)]
                if not options:
                    return False
                if best is None or len(options) < len(best[2]):
                    best = (r, c, options)
        if best is None:
            return True
        r, c, options = best
        for value in options:
            grid[r][c] = value
            rows[r].add(value)
            columns[c].add(value)
            if search():
                return True
            grid[r][c] = 0
            rows[r].remove(value)
            columns[c].remove(value)
        return False

    return grid if search() else None


def _number_grid(value: object, size: object, allow_zero: bool) -> Grid | None:
    if (type(size) is not int or size < 1 or not isinstance(value, list) or len(value) != size
            or any(not isinstance(row, list) or len(row) != size for row in value)):
        return None
    low = 0 if allow_zero else 1
    if any(type(cell) is not int or not low <= cell <= size for row in value for cell in row):
        return None
    return [row[:] for row in value]


def _valid_dimensions(size: object, box_width: object, box_height: object) -> bool:
    return (type(size) is int and size > 0 and type(box_width) is int and box_width > 0
            and type(box_height) is int and box_height > 0 and size % box_width == 0
            and size % box_height == 0 and box_width * box_height == size)


def _valid_latin_size(size: object) -> bool:
    return type(size) is int and 1 <= size <= 9


def _variant_allows(grid: list[int], position: int, value: int, size: int, variants: dict) -> bool:
    row, column = divmod(position, size)
    if variants.get("diagonal"):
        if row == column and any(grid[i * size + i] == value for i in range(size)):
            return False
        if row + column == size - 1 and any(
                grid[i * size + size - 1 - i] == value for i in range(size)):
            return False
    if variants.get("anti_knight"):
        if any(0 <= row + dr < size and 0 <= column + dc < size
               and grid[(row + dr) * size + column + dc] == value
               for dr, dc in ((1, 2), (1, -2), (-1, 2), (-1, -2),
                              (2, 1), (2, -1), (-2, 1), (-2, -1))):
            return False
    if variants.get("anti_king"):
        if any(0 <= row + dr < size and 0 <= column + dc < size
               and grid[(row + dr) * size + column + dc] == value
               for dr in (-1, 1) for dc in (-1, 1)):
            return False
    if variants.get("nonconsecutive"):
        if any(0 <= row + dr < size and 0 <= column + dc < size
               and grid[(row + dr) * size + column + dc]
               and abs(grid[(row + dr) * size + column + dc] - value) == 1
               for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1))):
            return False
    return True


def _valid_sudoku_variants(grid: list[int], size: int, variants: dict) -> bool:
    for position, value in enumerate(grid):
        if not _variant_allows(grid, position, value, size, variants):
            return False
    return True


def _compare(left: int, right: int, relation: object) -> bool:
    return (left < right if relation in ("<", "less") else
            left > right if relation in (">", "greater") else
            left == right if relation in ("=", "equal") else False)


def _cage_possible(cage: dict, values: list[int], next_value: int, size: int) -> bool:
    target, operation = cage.get("target"), cage.get("operation")
    current = [*values, next_value]
    remaining = len(cage["cells"]) - len(current)
    if operation in ("+", "add", "sum"):
        total = sum(current)
        return total <= target <= total + remaining * size
    if operation in ("*", "x", "multiply", "product"):
        product_value = prod(current)
        return target % product_value == 0 and product_value <= target <= product_value * size ** remaining
    if remaining:
        return True
    return _cage_complete(cage, current)


def _cage_complete(cage: dict, values: list[int]) -> bool:
    target, operation = cage.get("target"), cage.get("operation")
    if operation in ("+", "add", "sum"):
        return sum(values) == target
    if operation in ("*", "x", "multiply", "product"):
        return prod(values) == target
    if operation in ("-", "subtract", "difference") and len(values) == 2:
        return abs(values[0] - values[1]) == target
    if operation in ("/", "divide", "quotient") and len(values) == 2:
        low, high = min(values), max(values)
        return low != 0 and high % low == 0 and high // low == target
    if operation in ("=", "equal") and len(values) == 1:
        return values[0] == target
    return False


def _check_cages(grid: Grid, cages: object) -> bool:
    if not isinstance(cages, list):
        return False
    for cage in cages:
        try:
            values = [grid[r][c] for r, c in cage["cells"]]
            if not _cage_complete(cage, values):
                return False
        except (KeyError, TypeError, IndexError):
            return False
    return True


def _sum_run_possible(current: int, remaining: int, target: int) -> bool:
    if remaining < 0:
        return False
    return current + remaining <= target <= current + remaining * 9


def _visible(line: list[int] | tuple[int, ...]) -> int:
    highest, count = 0, 0
    for value in line:
        if value > highest:
            highest, count = value, count + 1
    return count


def _valid_line_clue(clue: object, length: int) -> bool:
    return (isinstance(clue, list)
            and all(type(value) is int and value > 0 for value in clue)
            and sum(clue) + max(0, len(clue) - 1) <= length)


def _line_patterns(length: int, clue: list[int]) -> list[tuple[int, ...]]:
    patterns = []

    def place(index: int, start: int, pattern: list[int]) -> None:
        if index == len(clue):
            patterns.append(tuple(pattern))
            return
        remaining_min = sum(clue[index:]) + len(clue) - index - 1
        for position in range(start, length - remaining_min + 1):
            next_pattern = pattern[:]
            for cell in range(position, position + clue[index]):
                next_pattern[cell] = 1
            place(index + 1, position + clue[index] + 1, next_pattern)

    if not clue:
        return [(0,) * length]
    place(0, 0, [0] * length)
    return patterns
