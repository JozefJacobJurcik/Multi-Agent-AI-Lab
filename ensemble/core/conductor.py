"""The Conductor: plain code at the top of the Ensemble (M1 §2.2).

It holds the one arena connection, runs the loop and hands each decision to one specialist: the
Improviser moves the trolley, the Musicologist answers questions, the Player solves puzzles. Every
action is checked in code before it is sent (checks.py). What fails goes back once, with the reason;
then the Conductor sends the last proposal in the store if it is well-formed, else a default that
uses no tokens: a skip, or the nearest exit. In the Night Round an action the arena refuses goes
back to the Improviser once as well. Each action is logged with who decided it, why, its tokens and
its change in spent. Interface: docs/conductor.md.

In the Overture the Conductor also decides where the trolley goes: to the untried exit with the most
worth per distance, from the Musicologist's rating of the topics on the signs against the open
questions and the Improviser's distances. With take="titles" the Musicologist also picks, in each
room entered, the titles that may answer each question. The Improviser fetches what is needed. Once
nothing is left to fetch or explore, the questions are answered in the reading hall as in the Reading
Desk, or skipped if nothing was found for them. At a locked door the Player answers its puzzle.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from itertools import takewhile
from typing import Any

import llm
from arena_client import ArenaClient
from core.checks import doubt, refusal
from core.specialists import Improviser, Musicologist, Player
from core.store import Proposal, SharedStore

log = logging.getLogger("conductor")

ASKS = 2  # the first ask, and one more with the reason when a check fails
# Nearest-exit defaults: this many in a row end the Night Round, this many in all end the Overture's
# fetching (the Overture is never ended early, as that would forfeit every open question).
DEFAULT_WALKS = 3
# What the Musicologist rates in the Overture (README §7.6): the room topics in view, and with
# take="titles" the titles in each room the trolley enters. The first option stands for "none of
# these": on the practice Overture, offered only the topics, the model fitted every question to one.
TOPICS = ("the topics of the rooms in view, each room holding the volumes on its topic; the answer to "
          "each question is in the volumes of one room. More rooms lie beyond the junctions, not in "
          "view yet: option 1 stands for them, for a question that no topic shown clearly fits")
NOT_IN_VIEW = "a room not in view yet"
TITLES = ("the titles of the volumes in one room; option 1 is for a question whose answer is in none "
          "of them")
NO_TITLE = "none of these titles"
MOST = 3  # topics or titles kept per question, best first


@dataclass
class Decision:
    action: dict
    by: str  # the part that decided
    why: str  # the check's result, or why the Conductor fell back


class Conductor:
    def __init__(self, arena: ArenaClient, improviser: Improviser | None = None,
                 musicologist: Musicologist | None = None,
                 player: Player | None = None, take: str = "titles") -> None:
        self.arena = arena
        self.store = SharedStore()
        self.store.observe(arena.observation, sent=None)
        self.improviser = improviser
        self.answerers = {
            "question": musicologist,
            "gate": player,
        }  # a team of three gets no claims
        self.default_walks = 0
        self.retried = False  # the last action was the Improviser's second try after an arena refusal
        # The Overture: take="rooms" fetches every volume of a room an open question needs, "titles"
        # only the volumes the Musicologist picks there by title. "titles" scored better on the
        # practice Overture (evaluation/measure_overture.py), with fewer volumes to carry and to
        # read through.
        self.take = take
        self.rated: list[str] | None = None  # the topics the questions were last rated against
        self.ranked: dict[str, list[str]] = {}  # question -> the topics rated to it, best first
        self.goal: tuple[str, int] | None = None  # the untried exit (place, exit) to explore next
        # room -> question -> the volumes picked there by title, or None if that rating failed
        self.picks: dict[str, dict[str, list[str]] | None] = {}
        self.fetch_defaults = 0  # nearest-exit walks chosen in the Improviser's place, in all

    def play(self) -> dict:
        """Play the run to its end and return the arena's last message."""
        while not self.arena.done:
            spent_before, tokens_before = self.store.spent, llm.tokens
            decision = self._decide()
            message = self.arena.step(decision.action)
            self.store.observe(message, sent=decision.action)
            spent = {meter: n - spent_before.get(meter, 0) for meter, n in self.store.spent.items()}
            log.info("decision %s", json.dumps({
                "by": decision.by, "why": decision.why, "action": decision.action,
                "outcome": message.get("outcome"), "tokens": llm.tokens - tokens_before,
                "spent": spent}))
        return self.arena.observation

    def query(self, name: str, **arguments) -> dict:
        """A specialist's query: sent to the arena, its reply filed in the store and returned."""
        reply = self.arena.query(name, **arguments)
        self.store.observe(reply, sent={"query": name, **arguments})
        return reply

    def _decide(self) -> Decision:
        if self.store.quest["id"] == "N":
            return self._move()
        if self.store.quest["id"] == "O":
            return self._overture()
        items = self.store.open_items()
        if not items:
            return Decision({"action": "end"}, "Conductor", "no open item")
        return self._answer(items[0])

    def _answer(self, item_id: str) -> Decision:
        """A proposal that passes the checks, else the last proposal if well-formed, else a skip."""
        if self._was_refused() and self.store.last_action.get("to") == item_id:
            return Decision(skip_action(item_id), "Conductor", "the arena refused the answer")
        answerer = self.answerers.get(item_id.split("-")[0])
        item = self.store.item(item_id)
        feedback = None
        for _ in range(ASKS):
            proposal = self._ask(answerer, "propose", item, self.store, self.query, feedback)
            if proposal is None:
                break
            if not isinstance(proposal, Proposal):
                feedback = "propose returns a Proposal or None"
                continue
            action = answer_action(item_id, proposal)
            feedback = refusal(action, self.store)
            if feedback is not None:
                continue
            self.store.propose(item_id, proposal)  # well-formed: sent if no later proposal passes
            feedback = doubt(item_id, proposal, self.store)
            if feedback is None:
                return Decision(action, proposal.author, "passed the checks")
        best = self.store.best(item_id)
        if isinstance(best, Proposal) and refusal(answer_action(item_id, best), self.store) is None:
            why = f"best so far: {feedback or 'no new proposal'}"
            return Decision(answer_action(item_id, best), best.author, why)
        return Decision(skip_action(item_id), "Conductor", feedback or "no proposal")

    def _move(self, method: str = "next_action", *args) -> Decision:
        """The Improviser's checked action, else the nearest exit, else the end (DEFAULT_WALKS).

        After the arena refuses an action, the Improviser is asked once, with the arena's reason. If
        the arena refuses the action it gives then as well, the Conductor walks the nearest exit.
        The Overture asks fetch, with its args before the feedback, in place of next_action.
        """
        refused = self._was_refused()
        feedback, asks = None, ASKS
        if refused:
            code = self.store.observation["outcome"]["invalid"].get("code")
            feedback = f"the arena refused the last action: {code}"
            asks = 0 if self.retried else 1
        self.retried = False
        for _ in range(asks):
            action = self._ask(self.improviser, method, self.store, *args, feedback)
            if action is None:
                break
            feedback = refusal(action, self.store)
            if feedback is None:
                self.default_walks, self.retried = 0, refused
                return Decision(action, "Improviser", "passed the checks")
        self.default_walks += 1
        if self.default_walks > DEFAULT_WALKS:
            return Decision({"action": "end"}, "Conductor", "the Improviser keeps failing")
        exits = self.store.observation["trolley"]["position"]["exits"]
        nearest = min(exits, key=lambda e: e["length"])
        return Decision({"action": "walk", "exit": nearest["exit"]}, "Conductor",
                        f"nearest exit: {feedback or 'no action'}")

    def _overture(self) -> Decision:
        """A puzzle at its door, else the Improviser's fetching while there is something to fetch or
        explore, else the first open question, answered in the reading hall as in the Reading Desk, or
        skipped if nothing was found for it."""
        position = self.store.observation["trolley"]["position"]
        if position["id"] in self.store.open_items():  # at a locked door: its puzzle is answered here
            return self._answer(position["id"])
        self._pick()
        rooms = self._rooms()
        goal, left = self._goal(rooms), self._left(rooms)
        if self.fetch_defaults < DEFAULT_WALKS and (goal or left or position["kind"] != "reading_hall"):
            decision = self._move("fetch", left, goal)
            if decision.by == "Conductor":
                self.fetch_defaults += 1
            return decision
        questions = list(self._questions())
        if not questions:
            return Decision({"action": "end"}, "Conductor", "no open question")
        if not self._settled(questions[0]):  # its answer is in no volume fetched: save the tokens
            return Decision(skip_action(questions[0]), "Conductor", "no volume was found for it")
        return self._answer(questions[0])

    def _questions(self) -> dict[str, str]:
        """The open questions' texts, by id."""
        return {id: self.store.item(id)["text"] for id in self.store.open_items()
                if id.startswith("question")}

    def _rooms(self) -> dict[str, str | None]:
        """For each open question, the topic of the room that holds its answer (_room_of). When new
        topics come into view, the Musicologist rates every open question against them again: a topic
        that fits better unsettles a question whose title was picked in the best room seen before."""
        archive = self.store.map
        topics = sorted((set(archive.signs.values()) | set(archive.topics.values()))
                        - {"Junction", "Reading hall"})
        questions = self._questions()
        if topics and questions and topics != self.rated:
            options = [NOT_IN_VIEW, *topics]
            rated = self._rate(questions, options, TOPICS)
            if rated is not None:
                self.ranked = {id: [options[n] for n in positions] for id, positions in rated.items()}
            self.rated = topics
            log.info("ranked %s", json.dumps(self.ranked))
        return {id: self._room_of(id) for id in questions}

    def _room_of(self, id: str) -> str | None:
        """The topic of the room that holds the question's answer, as far as is known: the first topic
        rated to it that has not rejected it, else the topic of a room where a title was picked for
        it, else None. A room rejects a question when its titles were rated and none was picked for
        it."""
        for topic in self.ranked.get(id, []):
            picks = self.picks.get(self._entered(topic))
            if not picks or picks.get(id):
                return topic
        for room, picks in self.picks.items():
            if picks and picks.get(id):
                return self.store.map.topics[room]
        return None

    def _settled(self, id: str) -> bool:
        """Whether the question's volumes are found: the trolley has entered its room and, with
        take="titles", rated the titles there."""
        room = self._entered(self._room_of(id))
        return room is not None and (self.take == "rooms" or room in self.picks)

    def _entered(self, topic: str | None) -> str | None:
        """The room entered whose topic this is, None if none."""
        return next((room for room, seen in self.store.map.topics.items() if seen == topic), None)

    def _goal(self, rooms: dict[str, str | None]) -> tuple[str, int] | None:
        """The untried exit to a place not seen yet with the most worth per distance. It is kept until it
        is walked, so that the trolley gets there. An exit no known way reaches has no distance and is
        left out.

        An exit is worth the number of questions whose room its sign names. A junction is worth the
        number of questions not settled yet: their rooms may lie beyond it, and its signs show the
        topics there. When nothing is worth anything while some question is not settled, any place not
        seen yet is worth 1, so that the room beyond a door whose puzzle failed is sought another way.
        """
        archive = self.store.map
        seen = {None, "Reading hall", *archive.topics.values()}
        signs = {(place, number): archive.signs.get((place, number))
                 for place, number, _ in archive.untried()}
        signs = {exit: sign for exit, sign in signs.items() if sign not in seen}
        unsettled, placed = sum(not self._settled(id) for id in rooms), list(rooms.values())
        worth = {exit: unsettled if sign == "Junction" else placed.count(sign)
                 for exit, sign in signs.items()}
        if not any(worth.values()) and unsettled:
            worth = dict.fromkeys(signs, 1)
        worth = {exit: n for exit, n in worth.items() if n}
        if self.goal not in worth:
            costs = self._ask(self.improviser, "costs", self.store, list(worth)) if worth else None
            self.goal = max(costs, key=lambda exit: worth[exit] / costs[exit]) if costs else None
            if self.goal is not None:
                log.info("goal %s: worth %d, %d away", self.goal, worth[self.goal], costs[self.goal])
        return self.goal

    def _left(self, rooms: dict[str, str | None]) -> dict[str, list[str]]:
        """The volumes to fetch, by room: in every room seen that holds some open question's answer,
        every volume on its shelves, or with take="titles" those picked there for its questions."""
        archive, left = self.store.map, {}
        for room, topic in archive.topics.items():
            questions = [id for id, placed in rooms.items() if placed == topic]
            shelf, picks = archive.volumes.get(room, []), self.picks.get(room)
            if self.take == "titles" and picks is not None:
                wanted = {volume for id in questions for volume in picks.get(id, [])}
                shelf = [volume for volume in shelf if volume in wanted]
            if questions and shelf:
                left[room] = shelf
        return left

    def _pick(self) -> None:
        """take="titles": the first time the trolley stands in a room while some question is not
        settled, the Musicologist rates those questions against the titles on its shelves, from a free
        browse (the trolley's lamp lights the room). A failed rating keeps the whole shelf."""
        archive = self.store.map
        here, shelf = archive.here, archive.volumes.get(archive.here)
        if self.take != "titles" or here not in archive.topics or here in self.picks or not shelf:
            return
        unsettled = {id: text for id, text in self._questions().items() if not self._settled(id)}
        if not unsettled:
            return
        lit = self.query("browse").get("reply", {}).get("volumes", [])
        volumes = [volume for volume in lit if volume["id"] in shelf]
        options = [NO_TITLE, *(volume["title"] for volume in volumes)]
        rated = self._rate(unsettled, options, TITLES) if volumes else None
        self.picks[here] = None if rated is None else {
            id: [volumes[n - 1]["id"] for n in positions] for id, positions in rated.items()}
        log.info("picked %s in %s", json.dumps(self.picks[here]), here)

    def _rate(self, questions: dict[str, str], options: list[str],
              what: str) -> dict[str, list[int]] | None:
        """The Musicologist's rating against options whose first is "none of these": for each question
        the positions of the options that fit it, best first, up to the first "none" and at most MOST.
        None if the rating failed, which rate shows by no position for any question."""
        rated = self._ask(self.answerers["question"], "rate", questions, options, what)
        if not rated or not any(rated.values()):
            return None
        return {id: list(takewhile(lambda n: n != 0, rated.get(id, [])))[:MOST] for id in questions}

    def _ask(self, part: object, method: str, *args) -> Any:
        """Call a specialist's method; None if the specialist is missing or raises."""
        if part is None:
            return None
        try:
            return getattr(part, method)(*args)
        except Exception:
            log.exception("%s.%s failed", type(part).__name__, method)
            return None

    def _was_refused(self) -> bool:
        """Whether the arena refused the last action."""
        return "invalid" in self.store.observation.get("outcome", {})


def answer_action(item_id: str, proposal: Proposal) -> dict:
    action = {"action": "answer", "to": item_id, "answer": proposal.answer}
    if item_id.startswith("question"):
        action["supporting"] = proposal.supporting
    return action


def skip_action(item_id: str) -> dict:
    return {"action": "skip", "to": item_id}
