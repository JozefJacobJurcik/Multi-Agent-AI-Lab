"""The baselines of M1 §2.1, played on the same practice instances as the parts they are measured against.

DepthFirstWalker is the simplest version and the alternative: rules 1 and 2 as in the Improviser,
then the untried exits of the place found last, and no routing phase.
PromptImproviser is the plain-prompt baseline (S4 slide 30): the course model plays alone, given the
rules and the messages so far. Both are measured against the Improviser (measure.py).
PromptMusicologist is the Musicologist's plain-prompt baseline for quest R: the course model plays
alone, given the rules, the question and the arena's replies so far. It chooses every query and its
answer itself, with no help from code.
"""

from __future__ import annotations

import json

import llm
from improviser import RULES, Improviser, free, parse_action, unseen
from musicologist import ANSWER_NOW, BUDGET, parse_move
from store import Proposal, SharedStore

TEMPERATURE = 0.7  # sampled, so that seeds differ (M1 §2.1: mean and standard deviation over seeds)
CALLS = 10  # an emergency brake as well, as browse is free; one more call then asks for the answer

DESK_RULES = """\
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


class DepthFirstWalker(Improviser):
    def next_action(self, store: SharedStore, feedback: str | None) -> dict | None:
        if feedback is not None:
            return None  # no model to fall back on: the Conductor walks the nearest exit
        archive, trolley = store.map, store.observation["trolley"]
        here, space = trolley["position"], free(trolley)
        if here.get("volumes") and space:
            return self._take(here["volumes"][:space], "rule 1: as many as fit")
        if not space:
            return self._walk_to(store, archive.hall, "carrying", "rule 2: the trolley is full")
        exploring = unseen(store) > 0
        # Back to the place found last that still has work: volumes on its shelves, or an exit
        # to try while volumes are missing. Volumes here were taken by rule 1 already.
        for place in reversed(archive.exits):
            if archive.volumes.get(place):
                return self._walk_to(store, place, "carrying", f"depth-first: the volumes in {place}")
            untried = [number for number in archive.exits[place] if (place, number) not in archive.leads]
            if exploring and untried:
                why = f"depth-first: exit {untried[0]} of {place}"
                if place == archive.here:
                    return self._walk(store, untried[0], "exploring", why)
                return self._walk_to(store, place, "exploring", why)
        return self._home(store, "depth-first: nothing left to fetch")


class PromptImproviser:
    def __init__(self, seed: int = 7) -> None:
        self.seed = seed
        self.turns: list[str] = []  # each turn as JSON: the action sent and the arena's reply
        self.seen: dict | None = None  # the arena's message in the last turn recorded
        self.action: dict | None = None  # the model's last proposal

    def next_action(self, store: SharedStore, feedback: str | None) -> dict:
        if store.observation is not self.seen:  # a new message, a refusal by the arena included
            self.turns.append(json.dumps({"sent": store.last_action, "received": store.observation}))
            self.seen = store.observation
        prompt = f"{RULES}\n\nThe run so far, one turn a line:\n" + "\n".join(self.turns)
        if feedback is not None:
            prompt += f"\n\nYour action {json.dumps(self.action)} was not accepted: {feedback}"
        prompt += "\n\nReply with your next action, as JSON only."
        reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE,
                         seed=self.seed, max_tokens=1000)
        self.action = parse_action(reply)
        # An unreadable reply goes to the Conductor's check like any action: it is refused there and
        # comes back once with the reason.
        return self.action if self.action is not None else {}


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
            prompt = (f"{DESK_RULES}\n\nThe question: {item['text']}\n\nThe run so far, one turn a line:\n"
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
