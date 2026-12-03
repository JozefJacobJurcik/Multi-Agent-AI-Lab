"""Tools in code for every part: they work on what the arena has already sent, so they cost nothing.

bm25 ranks short texts against a question by the words they share (M1 §2.1, Karpukhin et al.): a
rare word counts more than a common one, and a short text more than a long one.
"""

from __future__ import annotations

import math
import re

K1, B = 1.5, 0.75  # the usual BM25 settings


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def bm25(texts: list[str], query: str, k: int = 5) -> list[int]:
    """The positions of the k texts that fit the query best, best first; texts sharing no word are left out."""
    docs = [words(text) for text in texts]
    if not docs:
        return []
    mean = sum(len(doc) for doc in docs) / len(docs) or 1
    scores = []
    for doc in docs:
        score = 0.0
        for word in set(words(query)):
            count = doc.count(word)
            if count:
                holding = sum(word in other for other in docs)
                idf = math.log(1 + (len(docs) - holding + 0.5) / (holding + 0.5))
                score += idf * count * (K1 + 1) / (count + K1 * (1 - B + B * len(doc) / mean))
        scores.append(score)
    ranked = sorted((i for i, score in enumerate(scores) if score > 0), key=lambda i: -scores[i])
    return ranked[:k]
