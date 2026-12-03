"""The Musicologist: answers the questions of quest R (M1 §2.1). The Conductor asks it for every question.

This is the agentic approach (M1 §2.1, Fig. 2): the titles from browse are in the prompt, and the model
chooses every step in a ReAct loop, an arena query or a tool in code (core/tools.py), until it answers.

Its plain-prompt baseline, PromptMusicologist, is in baselines.py.
"""

from __future__ import annotations

import json
from collections import defaultdict

import llm
from core.store import Proposal, SharedStore
from core.tools import bm25

TEMPERATURE = 0.7  # sampled, so that seeds differ (M1 §2.1: mean and standard deviation over seeds)
BUDGET = 24_000  # characters read per question, about 6,000 tokens of context (M1 §2.1, Joren et al.)
CALLS = 20  # model calls per question; each search takes one, so the baseline's 10 are too few
ANSWER_NOW = "You have used up your queries. Answer now, as JSON only."
NO_TITLE = "No title shares these words. Choose from the titles above yourself; a title may use other words."
REPEATED = "You did this before, so it was not sent again. Its result is here; try something else."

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

# The Overture's rating (M1 §2.2): one call for all the questions given.
RATE = """\
In the Archive Games, the answer to each question below is in the volumes of an archive. The options \
are {what}. For each question, list the numbers of the options that may hold its answer, best first, \
or none if no option fits it.
The options:
{options}
The questions:
{questions}
Reply with JSON only, a list of numbers for each question, such as \
{{"question-1": [2], "question-2": []}}."""


class Musicologist:
    def __init__(self, seed: int = 7) -> None:
        self.seed = seed
        self.volumes: list[dict] | None = None  # the browse reply
        self.hall: list[str] | None = None  # the reading hall's volumes when browse was last asked for
        self.turns = defaultdict(list)  # per question: every step so far, as JSON
        self.read = defaultdict(int)  # per question: characters charged so far
        self.calls = defaultdict(int)  # per question: model calls so far
        self.sections: dict[tuple[str, int], str] = {}  # every section read in this run, by volume and number
        self.done: dict[str, object] = {}  # every search and query in this run, with its result

    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        hall = (store.observation or {}).get("reading_hall", {}).get("volumes")
        if self.volumes is None or (hall is not None and hall != self.hall):  # browse is free
            self.volumes, self.hall = query("browse")["reply"]["volumes"], hall
            # new titles can change what a search finds; what was read stays as it was
            self.done = {step: result for step, result in self.done.items() if '"tool"' not in step}
        volumes, titles = self.volumes, [volume["title"] for volume in self.volumes]
        id = item["id"]
        if id not in self.turns:  # a new question: first the sections already read (M1 §2.1)
            self.turns[id] = [self._already_read(item["text"])] if self.sections else []
        turns = self.turns[id]
        if feedback is not None:  # asked a second time: go on where the first ask stopped
            turns.append(f"Your answer was not accepted: {feedback}")

        while True:
            last_call = self.read[id] >= BUDGET or self.calls[id] >= CALLS
            self.calls[id] += 1
            prompt = "\n\n".join([
                RULES,
                "The volumes:\n" + "\n".join(f'{v["id"]}: {v["title"]}' for v in volumes),
                f"The question: {item['text']}",
                "The run so far, one turn a line:\n" + "\n".join(turns),
                ANSWER_NOW if last_call else "Your next step:",
            ])
            reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE,
                             seed=self.seed, max_tokens=1000)
            move = parse_move(reply, ("tool", "query", "action"))

            if move and move.get("action") == "answer":
                return Proposal(move.get("answer"), move.get("supporting", []), 0.0, "Musicologist")
            if last_call:
                return None  # no answer even now: the Conductor sends its fallback
            if not move or ("tool" not in move and "query" not in move):
                continue
            step = json.dumps(move, sort_keys=True)
            if step in self.done:  # a repeat would be charged again, or give the same search
                turns.append(json.dumps({"sent": move, "received": self.done[step], "note": REPEATED}))
                continue
            if move.get("tool") == "bm25_search":
                received = [volumes[i]["id"] for i in bm25(titles, move.get("query", ""))] or NO_TITLE
            else:
                arguments = {key: value for key, value in move.items() if key != "query"}
                received = query(move["query"], **arguments)
                self.read[id] += received.get("charged", 0)
                if move["query"] == "read" and "reply" in received:
                    self.sections[(move["volume"], move["section"])] = received["reply"]["text"]
            self.done[step] = received
            turns.append(json.dumps({"sent": move, "received": received}))

    def _already_read(self, question: str) -> str:
        """The three sections read for earlier questions that fit this one best, as one turn."""
        keys = list(self.sections)
        best = [keys[i] for i in bm25([self.sections[key] for key in keys], question, k=3)]
        found = [{"volume": volume, "section": section, "text": self.sections[(volume, section)]}
                 for volume, section in best]
        return json.dumps({"already read, no need to read again": found})

    def rate(self, questions: dict[str, str], options: list[str], what: str) -> dict[str, list[int]]:
        """The Overture: for each question id, the positions in options that may hold its answer, best
        first. The Conductor asks with the topics of the rooms in view, or with the titles in a room."""
        prompt = RATE.format(what=what,
                             options="\n".join(f"{n}. {option}" for n, option in enumerate(options, 1)),
                             questions="\n".join(f"{id}: {text}" for id, text in questions.items()))
        reply = llm.chat([{"role": "user", "content": prompt}], temperature=0, seed=self.seed,
                         max_tokens=1000)
        found = parse_move(reply, tuple(questions)) or {}
        rated = {}
        for id in questions:
            numbers = found.get(id) if isinstance(found.get(id), list) else []
            rated[id] = [n - 1 for n in numbers if type(n) is int and 1 <= n <= len(options)]
        return rated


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
