"""Classify puzzle text with TF-IDF, K-means clustering, and Naive Bayes."""

from __future__ import annotations

import math
import re
from collections import Counter
from enum import Enum


class PuzzleType(Enum):
    SUDOKU = "sudoku"
    KENKEN = "kenken"
    KAKURO = "kakuro"
    FUTOSHIKI = "futoshiki"
    SKYSCRAPERS = "skyscrapers"
    NONOGRAM = "nonogram"
    N_QUEENS = "n_queens"
    MINESWEEPER = "minesweeper"
    SLITHERLINK = "slitherlink"
    HASHI = "hashi"
    GRAPH_COLORING = "graph_coloring"
    CRYPTARITHM = "cryptarithm"
    ZEBRA = "zebra"
    KNIGHTS_KNAVES = "knights_knaves"
    UNKNOWN = "unknown"


_TRAINING_TEXT: dict[PuzzleType, tuple[str, ...]] = {
    PuzzleType.SUDOKU: (
        "Sudoku grid rows columns and boxes contain each number exactly once",
        "fill a number grid with no repeats in rows columns and square boxes",
        "latin number puzzle with subgrids and given entries",
        "Killer Sudoku cages require their given sums while rows columns and boxes have no repeats",
    ),
    PuzzleType.KENKEN: (
        "KenKen arithmetic cages target sums products differences or quotients in a Latin square",
        "mathdoku grid cages show a target and operation each row and column uses digits once",
        "killer cage arithmetic puzzle with cells grouped into operations and target values",
    ),
    PuzzleType.KAKURO: (
        "Kakuro crossword sum puzzle fill digits so each across and down clue totals its run",
        "cross sums diagonal clues specify totals digits cannot repeat in a run",
        "number crossword with horizontal and vertical sum clues",
    ),
    PuzzleType.FUTOSHIKI: (
        "Futoshiki Latin square numbers obey less than and greater than signs between cells",
        "unequal inequality symbols constrain adjacent cells in a number grid with no row repeats",
        "fill a Latin square while satisfying greater than less than clues",
    ),
    PuzzleType.SKYSCRAPERS: (
        "Skyscrapers puzzle buildings heights and row column clues count visible buildings",
        "tower visibility clues from each side give the number of buildings seen",
        "Latin square heights each line has a visibility count at its ends",
    ),
    PuzzleType.NONOGRAM: (
        "Nonogram Picross fill cells using row and column run length clues to reveal a picture",
        "painted and empty squares form contiguous groups matching line clues",
        "picture logic puzzle clues list runs of filled cells across rows and columns",
    ),
    PuzzleType.N_QUEENS: (
        "N queens place one queen per row and column with no shared diagonal",
        "chess queens must not attack each other on a board",
        "place queens so no two share a row column or diagonal",
    ),
    PuzzleType.MINESWEEPER: (
        "Minesweeper numbers count adjacent hidden mines identify mine cells",
        "revealed cell clues give the number of mines in neighboring squares",
        "mark mines around numbered safe cells on a minefield",
    ),
    PuzzleType.SLITHERLINK: (
        "Slitherlink draw a single loop along grid edges around numbered cells",
        "each number states how many of the cell edges belong to the loop",
        "make one continuous nonbranching loop satisfying edge counts",
    ),
    PuzzleType.HASHI: (
        "Hashi bridges connect numbered islands with one or two bridges",
        "connect islands by horizontal vertical bridges without crossings into one network",
        "bridges puzzle island numbers specify bridge counts and all islands connect",
    ),
    PuzzleType.GRAPH_COLORING: (
        "map coloring assign colors to regions so adjacent neighboring regions differ",
        "graph vertices need colors and connected vertices must have different colors",
        "color a map using the fewest colors with no equal adjacent regions",
    ),
    PuzzleType.CRYPTARITHM: (
        "cryptarithm alphametic letters stand for digits solve SEND plus MORE equals MONEY",
        "replace each letter by a unique digit so the arithmetic equation is correct",
        "word arithmetic puzzle with distinct digits assigned to letters",
    ),
    PuzzleType.ZEBRA: (
        "Zebra Einstein logic riddle match people houses pets drinks and colors from clues",
        "logic grid puzzle determine which person owns the zebra using relational clues",
        "Einstein riddle match categories using who lives next to whom clues",
    ),
    PuzzleType.KNIGHTS_KNAVES: (
        "Knights and knaves truth logic puzzle knights always tell truth liars always lie",
        "determine who is a knight or knave from statements and truth conditions",
        "island truth tellers and liars make statements about each other",
    ),
}

_TOKEN = re.compile(r"[a-z]+|\d+")
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "each", "for", "from",
    "in", "into", "is", "it", "must", "of", "on", "or", "so", "the", "to",
    "use", "with",
}
_NAME_CUES = (
    (re.compile(r"\b(?:sudoku|killer sudoku)\b", re.IGNORECASE), PuzzleType.SUDOKU),
    (re.compile(r"\b(?:kenken|mathdoku)\b", re.IGNORECASE), PuzzleType.KENKEN),
    (re.compile(r"\bkakuro\b", re.IGNORECASE), PuzzleType.KAKURO),
    (re.compile(r"\bfutoshiki\b", re.IGNORECASE), PuzzleType.FUTOSHIKI),
    (re.compile(r"\bskyscrapers?\b", re.IGNORECASE), PuzzleType.SKYSCRAPERS),
    (re.compile(r"\b(?:nonogram|picross)\b", re.IGNORECASE), PuzzleType.NONOGRAM),
    (re.compile(r"\bn[\s-]*queens?\b", re.IGNORECASE), PuzzleType.N_QUEENS),
    (re.compile(r"\bminesweeper\b", re.IGNORECASE), PuzzleType.MINESWEEPER),
    (re.compile(r"\bslitherlink\b", re.IGNORECASE), PuzzleType.SLITHERLINK),
    (re.compile(r"\bhashi\b", re.IGNORECASE), PuzzleType.HASHI),
    (re.compile(r"\b(?:map|graph) coloring\b", re.IGNORECASE), PuzzleType.GRAPH_COLORING),
    (re.compile(r"\b(?:cryptarithm|alphametic)\b", re.IGNORECASE), PuzzleType.CRYPTARITHM),
    (re.compile(r"\b(?:zebra|einstein) (?:logic )?(?:riddle|puzzle)\b", re.IGNORECASE),
     PuzzleType.ZEBRA),
    (re.compile(r"\bknights? and knaves?\b", re.IGNORECASE), PuzzleType.KNIGHTS_KNAVES),
)


def _tokens(text: str) -> list[str]:
    words = [word for word in _TOKEN.findall(text.lower()) if word not in _STOP_WORDS]
    return words + [f"{left}_{right}" for left, right in zip(words, words[1:])]


def _tfidf(documents: list[str]) -> list[dict[str, float]]:
    tokenized = [_tokens(document) for document in documents]
    document_frequency: Counter[str] = Counter()
    for words in tokenized:
        document_frequency.update(set(words))
    count = len(tokenized)
    vectors = []
    for words in tokenized:
        frequencies = Counter(words)
        vector = {
            word: (1 + math.log(freq)) * (math.log((1 + count) / (1 + document_frequency[word])) + 1)
            for word, freq in frequencies.items()
        }
        norm = math.sqrt(sum(weight * weight for weight in vector.values())) or 1.0
        vectors.append({word: weight / norm for word, weight in vector.items()})
    return vectors


def _cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if len(left) > len(right):
        left, right = right, left
    return sum(weight * right.get(word, 0.0) for word, weight in left.items())


def _naive_bayes(
    vector: dict[str, float],
    labels: list[PuzzleType],
    vectors: list[dict[str, float]],
) -> dict[PuzzleType, float]:
    vocabulary = set().union(*(row.keys() for row in vectors))
    class_count = Counter(labels)
    scores = {}
    for puzzle_type in _TRAINING_TEXT:
        class_vectors = [row for row, label in zip(vectors, labels) if label is puzzle_type]
        feature_totals: Counter[str] = Counter()
        for row in class_vectors:
            feature_totals.update(row)
        denominator = sum(feature_totals.values()) + len(vocabulary)
        score = math.log(class_count[puzzle_type] / len(labels))
        for word, weight in vector.items():
            likelihood = (feature_totals[word] + 1) / denominator
            score += weight * math.log(likelihood)
        scores[puzzle_type] = score

    max_score = max(scores.values())
    exponentials = {label: math.exp(score - max_score) for label, score in scores.items()}
    total = sum(exponentials.values())
    return {label: score / total for label, score in exponentials.items()}


def _kmeans_labels(vectors: list[dict[str, float]], labels: list[PuzzleType],
                   clusters: int) -> tuple[list[PuzzleType], list[dict[str, float]]]:
    """Cluster the seed corpus, then map clusters to their majority puzzle family."""
    initial = []
    for label in _TRAINING_TEXT:
        initial.append(next(vector for vector, known in zip(vectors, labels) if known is label))

    centers = [dict(center) for center in initial]
    assignments = [0] * len(vectors)
    for _ in range(20):
        updated = []
        for vector in vectors:
            updated.append(max(range(clusters), key=lambda index: _cosine(vector, centers[index])))
        if updated == assignments:
            break
        assignments = updated
        next_centers = []
        for cluster in range(clusters):
            members = [vectors[index] for index, value in enumerate(assignments) if value == cluster]
            totals: Counter[str] = Counter()
            for member in members:
                totals.update(member)
            norm = math.sqrt(sum(value * value for value in totals.values())) or 1.0
            next_centers.append({word: value / norm for word, value in totals.items()})
        centers = next_centers

    cluster_labels = []
    for cluster in range(clusters):
        member_labels = [labels[index] for index, value in enumerate(assignments) if value == cluster]
        cluster_labels.append(Counter(member_labels).most_common(1)[0][0] if member_labels
                              else list(_TRAINING_TEXT)[cluster])
    return cluster_labels, centers


def classify_puzzle(text: str) -> PuzzleType:
    """Predict the puzzle family from wording, returning UNKNOWN for weak matches."""
    if not text.strip():
        return PuzzleType.UNKNOWN
    for cue, puzzle_type in _NAME_CUES:
        if cue.search(text):
            return puzzle_type
    normalized = text.lower()
    if ("box" in normalized and "row" in normalized and "column" in normalized
            and re.search(r"\bexactly once\b", normalized)):
        return PuzzleType.SUDOKU

    labels = [label for label, examples in _TRAINING_TEXT.items() for _ in examples]
    training_texts = [example for examples in _TRAINING_TEXT.values() for example in examples]
    vectors = _tfidf([*training_texts, text])
    training_vectors, query_vector = vectors[:-1], vectors[-1]
    probabilities = _naive_bayes(query_vector, labels, training_vectors)
    cluster_labels, centers = _kmeans_labels(training_vectors, labels, len(_TRAINING_TEXT))
    nearest_cluster = max(range(len(centers)), key=lambda index: _cosine(query_vector, centers[index]))
    cluster_prediction = cluster_labels[nearest_cluster]

    # Blend supervised word evidence with the closest K-means seed cluster.
    bayes_prediction = max(probabilities, key=probabilities.get)
    if probabilities[bayes_prediction] < 0.14:
        return PuzzleType.UNKNOWN
    if (cluster_prediction is not bayes_prediction
            and probabilities[bayes_prediction] - probabilities[cluster_prediction] < 0.04):
        return cluster_prediction
    return bayes_prediction
