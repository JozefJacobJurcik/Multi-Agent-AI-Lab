"""The Musicologist: answers the questions of quest R (M1 §2.1). The Conductor asks it for every question.

This is the agentic approach (M1 §2.1, Fig. 2): the titles from browse are in the prompt, and the model
chooses every step in a ReAct loop, an arena query or a tool in code (tools.py), until it answers.

Its plain-prompt baseline, PromptMusicologist, is in baselines.py.
"""

from __future__ import annotations

import json

import llm
from store import Proposal, SharedStore
from tools import bm25

TEMPERATURE = 0.7  # sampled, so that seeds differ (M1 §2.1: mean and standard deviation over seeds)
BUDGET = 24_000  # characters read per question, about 6,000 tokens of context (M1 §2.1, Joren et al.)
ANSWER_NOW = "You have used up your queries. Answer now, as JSON only."

RULES = """\
You answer a question of the Reading Desk in the Archive Games. The reading hall holds volumes; \
the answer is in them. The archive is the authority, not what you know.
Send one step at a time, as JSON only; you will see each result:
- {"tool": "bm25_search", "query": "..."}: the ids of the volumes whose titles fit your words best. Free.
- {"query": "examine", "volume": "v-4326"}: the volume's title, abstract and section headings, each \
with its number n and length. Charged the abstract's length, at most 900 characters.
- {"query": "read", "volume": "v-4326", "section": 3}: the text of one section. Charged its length.
Every examine and read is charged, even a repeated one, so read only what you need.
When you know the answer, send {"action": "answer", "answer": "...", "supporting": ["v-4326"]}. \
The answer is the shortest phrase that answers the question, in the archive's own words, at most \
twelve words, with no alternatives. supporting lists exactly the volumes the answer rests on."""


class Musicologist:
    def __init__(self, seed: int = 7) -> None:
        self.seed = seed

    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        volumes = query("browse")["reply"]["volumes"]
        titles = [volume["title"] for volume in volumes]
        turns = []  # every step so far, as JSON: what was sent and what came back
        read = 0  # characters charged for this question so far

        while True:
            out_of_budget = read >= BUDGET
            prompt = "\n\n".join([
                RULES,
                "The volumes:\n" + "\n".join(f'{v["id"]}: {v["title"]}' for v in volumes),
                f"The question: {item['text']}",
                "The run so far, one turn a line:\n" + "\n".join(turns),
                ANSWER_NOW if out_of_budget else "Your next step:",
            ])
            reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE,
                             seed=self.seed, max_tokens=1000)
            move = parse_move(reply, ("tool", "query", "action"))

            if move and move.get("action") == "answer":
                return Proposal(move.get("answer"), move.get("supporting", []), 0.0, "Musicologist")
            if out_of_budget:
                return None  # no answer even now: the Conductor sends its fallback
            if move and move.get("tool") == "bm25_search":
                found = [volumes[i]["id"] for i in bm25(titles, move.get("query", ""))]
                turns.append(json.dumps({"sent": move, "received": found}))
            elif move and "query" in move:
                arguments = {key: value for key, value in move.items() if key != "query"}
                received = query(move["query"], **arguments)
                read += received.get("charged", 0)
                turns.append(json.dumps({"sent": move, "received": received}))


def parse_move(reply, keys: tuple[str, ...] = ("query", "action")) -> dict | None:
    """The first JSON object with one of these keys in a model reply; None if the reply was cut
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
        if isinstance(found, dict) and any(key in found for key in keys):
            return found
    return None
