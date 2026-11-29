"""The Musicologist: answers the questions of quest R (M1 §2.1). The Conductor asks it for every question.

Musicologist is the skeleton: it answers every question with a placeholder, so that quest R runs
through the Conductor end to end. The agentic approach will replace it.

PromptMusicologist is the plain-prompt baseline (S4 slide 30): the course model plays alone, given
the rules, the question and the arena's replies so far. It chooses every query and its answer
itself, with no help from code.
"""

from __future__ import annotations

import json

import llm
from store import Proposal, SharedStore

PLACEHOLDER = "unknown"  # a wrong answer scores no less than a skip (README §7.3)
TEMPERATURE = 0.7  # sampled, so that seeds differ (M1 §2.1: mean and standard deviation over seeds)
BUDGET = 24_000  # characters read per question, about 6,000 tokens of context (M1 §2.1, Joren et al.)
CALLS = 10  # an emergency brake as well, as browse is free; one more call then asks for the answer
ANSWER_NOW = "You have used up your queries. Answer now, as JSON only."

RULES = """\
You answer a question of the Reading Desk in the Archive Games. The reading hall holds volumes; \
the answer is in them. The archive is the authority, not what you know.
You may send these queries, one at a time, and you will see each reply:
- {"query": "browse"}: every volume's index, id, title and length in characters. Free.
- {"query": "examine", "volume": "v-4326"}: the volume's title, abstract and section headings, each \
with its number n and length. Charged the abstract's length, at most 900 characters.
- {"query": "read", "volume": "v-4326", "section": 3}: the text of one section. Charged its length.
Every examine and read is charged, even a repeated one, so read only what you need.
When you know the answer, send {"action": "answer", "answer": "...", "supporting": ["v-4326"]}. \
The answer is the shortest phrase that answers the question, in the archive's own words, at most \
twelve words, with no alternatives. supporting lists exactly the volumes the answer rests on."""


class Musicologist:
    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        return Proposal(PLACEHOLDER, [], 0.0, "Musicologist")


class PromptMusicologist:
    def __init__(self, seed: int = 7) -> None:
        self.seed = seed
        self.turns: dict[str, list[str]] = {}  # per question, each turn as JSON: what was sent and the reply
        self.calls: dict[str, int] = {}  # per question, the model calls so far
        self.read: dict[str, int] = {}  # per question, the characters charged so far
        self.told: set[str] = set()  # the questions whose last call has been made

    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        id = item["id"]
        turns = self.turns.setdefault(id, [])
        if feedback is not None:
            turns.append(f"Your answer was not accepted: {feedback}")
        while id not in self.told:
            last_call = self.calls.get(id, 0) >= CALLS or self.read.get(id, 0) >= BUDGET
            if last_call:
                self.told.add(id)
            self.calls[id] = self.calls.get(id, 0) + 1
            prompt = (f"{RULES}\n\nThe question: {item['text']}\n\nThe run so far, one turn a line:\n"
                      + "\n".join(turns) + "\n\n")
            prompt += ANSWER_NOW if last_call else "Reply with your next query or your answer, as JSON only."
            reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE,
                             seed=self.seed, max_tokens=1000)
            move = parse_move(reply)
            if move and move.get("action") == "answer":
                turns.append(json.dumps({"sent": move}))
                return Proposal(move.get("answer"), move.get("supporting", []), 0.0, "Musicologist")
            if move and "query" in move:
                sent = {key: value for key, value in move.items() if key != "query"}
                received = query(move["query"], **sent)
                self.read[id] = self.read.get(id, 0) + received.get("charged", 0)
                turns.append(json.dumps({"sent": move, "received": received}))
        return None


def parse_move(reply) -> dict | None:
    """The first JSON object with a "query" or an "action" in a model reply; None if the reply was cut
    off or holds none. Decoding is tried from each "{" in turn, so braces in the text do no harm."""
    choice = reply.choices[0]
    if choice.finish_reason != "stop":
        return None
    text, decoder = choice.message.content or "", json.JSONDecoder()
    for start in (i for i, char in enumerate(text) if char == "{"):
        try:
            found, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(found, dict) and ("query" in found or "action" in found):
            return found
    return None
