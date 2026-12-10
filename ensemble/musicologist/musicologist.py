"""The Musicologist: answers the questions of quest R (M1 §2.1). The Conductor asks it for every question.

This is the agentic approach (M1 §2.1, Fig. 2): the titles from browse are in the prompt, and the model
chooses every step in a ReAct loop, an arena query or a tool in code (core/tools.py), until it answers.

Its plain-prompt baseline, PromptMusicologist, is in baselines.py.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict

import llm
from core.store import Proposal, SharedStore
from core.tools import bm25

TEMPERATURE = 0.7  # sampled, so that seeds differ (M1 §2.1: mean and standard deviation over seeds)
BUDGET = 24_000  # characters read per question, about 6,000 tokens of context (M1 §2.1, Joren et al.)
PICK_READ = """Sections you read for earlier questions, one line each:
{lines}
Which of them may help with this question: {question}
Reply {{"sections": [2, 5]}}: at most three numbers, best first, or [] if none."""
# words that say little about a volume; "not", "no", "before", "after", "first" and the like stay in
STOP = frozenset("""a an the of in on at to for from by with and or but is are was were be been being
it its this that these those which what who whom whose how does do did has have had as into about
than then there their they them he she his her we our you your i""".split())
# a reply that finds nothing scores 0 for sure; a guess may score
NOTHING = re.compile(r"\bnot (found|mentioned|stated|given|provided|contain)"
                     r"|\b(do|does) not (say|state|mention)|\bcannot\b|\bunable\b|\bsorry\b"
                     r"|\bno (information|mention)\b|\binsufficient\b", re.I)
AGAIN = 'Your reply "{}" is no answer: a wrong answer costs no more than none. Give your best guess.'
NOT_A_TOOL = "{} is not a tool; send {}"
NO_SUCH_TOOL = "You have no tool {}; use only the steps listed above."
MEMORY = 6_000  # characters of earlier sections shown for a new question; the longest section seen had 5,635
CALLS = 10  # model calls per question, as the baseline; in round 3 a wrong answer searched on to 20
ANSWER_NOW = "You have used up your queries. Answer now, as JSON only."
NO_TITLE = "No title shares these words. Choose from the titles above yourself; a title may use other words."
REPEATED = "You did this before, so it was not sent again. Its result is above; try something else."

TOOLS = {  # the tools in code the model may call; each call is free in the arena
    "bm25_search": '- {"tool": "bm25_search", "query": "..."}: the ids of the volumes whose titles '
                   'fit your words best. Free.\n',
    "find_in_toc": '- {"tool": "find_in_toc", "volume": "v-4326", "query": "..."}: the numbers of the '
                   'sections of a volume you examined whose headings fit your words best. Free.\n',
    "all_titles": '- {"tool": "all_titles"}: the id and title of every volume, shown for your next step '
                  'only. Free.\n',
    "find_years": '- {"tool": "find_years", "volume": "v-4326", "section": 3}: the years named in a '
                  'section you read, in order. Free.\n',
}
NO_TITLE_SHOWN = "No title shares these words. Every title is shown above, for this step only."
SHOWN = "Every title is shown above, for this step only."
EXPAND = "Other words a title in a music archive might use for: {}. Reply with the words only."
STEP = "Send one step at a time, as JSON only; you will see each result:"
THINK = ("Send one step at a time: first one short sentence on what you need next, then the step as "
         "JSON; you will see each result:")
NO_HEADING = "No heading shares these words. Choose from the headings yourself."
RULES = """\
You answer a question of the Reading Desk in the Archive Games. The reading hall holds volumes; \
the answer is in them. The archive is the authority, not what you know.
<step>
<tools>
- {"query": "examine", "volume": "v-4326"}: the volume's title, abstract and section headings, each \
with its number n and length. Charged the abstract's length, at most 900 characters.
- {"query": "read", "volume": "v-4326", "section": 3}: the text of one section. Charged its length.
Every examine and read is charged, even a repeated one, so read only what you need.
When you know the answer, send {"action": "answer", "answer": "...", "supporting": ["v-4326"]}. \
The answer is the shortest phrase that answers the question, in the archive's own words, as few \
words as possible (a number, a name), with no alternatives. supporting lists exactly the volumes the \
answer rests on.
If unsure, give your best guess from what you have read; never say you cannot find it."""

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
    def __init__(self, seed: int = 7, tools: tuple[str, ...] = (),
                 memory: bool = True, titles: bool = True, expand: bool = False,
                 think: bool = False, passages: bool = False, pick: bool = False,
                 stopwords: bool = False, once: bool = False, last_thought: bool = False,
                 until_read: bool = False, cap: int | None = None) -> None:
        self.seed = seed
        self.tools = tools  # the tools in code offered to the model
        # every title in each prompt, or only for the step after an empty search or all_titles
        self.titles = titles
        self.think = think  # a short thought before each step, kept in the run (ReAct, Yao et al.)
        self.expand = expand  # a search that finds no title is tried again with other words (M1 §2.1)
        self.memory = memory  # a new question starts with the sections already read that fit it
        self.passages = passages  # the memory shows passages of five sentences, not whole sections
        self.pick = pick  # the model picks the sections for the memory from one line for each
        self.stopwords = stopwords  # every BM25 query leaves out words like "the" (STOP)
        # without titles: every title still in the first prompt of a question, and after a refusal
        self.once = once
        self.until_read = until_read  # without titles: every title in each prompt until a section is read
        self.last_thought = last_thought  # with think: only the newest thought goes with the next call
        self.cap = cap  # tokens per question; past them the model must answer, as past CALLS
        self.start: dict[str, int] = {}  # per question: llm.tokens when it was first asked
        self.volumes: list[dict] | None = None  # the browse reply
        self.hall: list[str] | None = None  # the reading hall's volumes when browse was last asked for
        self.turns = defaultdict(list)  # per question: every step so far, as JSON
        self.read = defaultdict(int)  # per question: characters charged so far
        self.calls = defaultdict(int)  # per question: model calls so far
        self.asked_again: set[str] = set()  # questions whose "not found" reply was asked again
        self.sections: dict[tuple[str, int], str] = {}  # every section read in this run, by volume and number
        self.done: dict[str, object] = {}  # every search and query in this run, with its result
        self.headings: dict[str, list[dict]] = {}  # the sections of every volume examined, by volume

    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        hall = (store.observation or {}).get("reading_hall", {}).get("volumes")
        if self.volumes is None or (hall is not None and hall != self.hall):  # browse is free
            self.volumes, self.hall = query("browse")["reply"]["volumes"], hall
            # new titles can change what a search finds; what was read stays as it was
            self.done = {step: result for step, result in self.done.items() if '"tool"' not in step}
        volumes, titles = self.volumes, [volume["title"] for volume in self.volumes]
        listed = "\n".join(f'{volume["id"]}: {volume["title"]}' for volume in volumes)
        id = item["id"]
        self.start.setdefault(id, llm.tokens)
        if id not in self.turns:  # a new question: first the sections already read (M1 §2.1)
            self.turns[id] = self._already_read(item["text"]) if self.memory else []
        turns = self.turns[id]
        if feedback is not None:  # asked a second time: go on where the first ask stopped
            turns.append(f"Your answer was not accepted: {feedback}")

        # every title in the next prompt only
        show = self.once and (self.calls[id] == 0 or feedback is not None)
        while True:
            last_call = self.read[id] >= BUDGET or self.calls[id] >= CALLS \
                or (self.cap is not None and llm.tokens - self.start[id] >= self.cap)
            self.calls[id] += 1
            prompt = "\n\n".join([
                RULES.replace("<tools>\n", "".join(TOOLS[tool] for tool in self.tools))
                     .replace("<step>", THINK if self.think else STEP),
                *(["The volumes:\n" + listed]
                  if self.titles or show or (self.until_read and not self.read[id]) else []),
                f"The question: {item['text']}",
                "The run so far, one turn a line:\n" + "\n".join(
                    [*map(_without_thought, turns[:-1]), *turns[-1:]] if self.last_thought else turns),
                ANSWER_NOW if last_call else "Your next step:",
            ])
            reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE,
                             seed=self.seed, max_tokens=1000)
            show = False
            move = parse_move(reply, ("tool", "query", "action"))
            text = reply.choices[0].message.content or ""
            thought = {"thought": text[:text.find("{")].strip()} if self.think and "{" in text else {}

            if move and move.get("action") == "answer" and NOTHING.search(str(move.get("answer"))) \
                    and id not in self.asked_again:  # once per question, even after the last call
                self.asked_again.add(id)
                turns.append(json.dumps({**thought, "sent": move,
                                         "received": AGAIN.format(move.get("answer"))}))
                continue
            if move and move.get("action") == "answer":
                return Proposal(move.get("answer"), move.get("supporting", []), 0.0, "Musicologist")
            if last_call:
                return None  # no answer even now: the Conductor sends its fallback
            if not move or ("tool" not in move and "query" not in move):
                continue
            if "tool" in move and move["tool"] not in self.tools:  # say what was wrong, or it is repeated
                rest = {key: value for key, value in move.items() if key != "tool"}
                right = json.dumps({"query": move["tool"], **rest})
                turns.append(json.dumps({**thought, "sent": move, "received": (
                    NOT_A_TOOL.format(move["tool"], right) if move["tool"] in ("examine", "read")
                    else NO_SUCH_TOOL.format(move["tool"]))}))
                continue
            step = json.dumps(move, sort_keys=True)
            # a repeat would be charged again, or give the same search; all_titles shows the titles again.
            # The result is shown again only if it is not above, done for an earlier question
            if step in self.done and move.get("tool") != "all_titles":
                done = self.done[step]
                above = json.dumps(done) in "\n".join(turns)
                turns.append(json.dumps({**thought, "sent": move, **({} if above else {"received": done}),
                                         "note": REPEATED}))
                continue
            if move.get("tool") == "bm25_search":
                found = self._rank(titles, move.get("query", ""))
                if not found and self.expand:
                    words = llm.chat([{"role": "user", "content": EXPAND.format(move.get("query", ""))}],
                                     temperature=0, seed=self.seed, max_tokens=60)
                    found = self._rank(titles, words.choices[0].message.content or "")
                received = ([volumes[i]["id"] for i in found]
                            or (NO_TITLE if self.titles else NO_TITLE_SHOWN))
                show = not found and not self.titles
            elif move.get("tool") == "all_titles":
                received, show = SHOWN, True
            elif move.get("tool") == "find_years":
                text = self.sections.get((move.get("volume"), move.get("section")))
                received = ("Read this section first." if text is None else
                            list(dict.fromkeys(re.findall(r"\b(?:1[0-9]|20)[0-9]{2}\b", text))))
            elif move.get("tool") == "find_in_toc":
                sections = self.headings.get(move.get("volume"))
                headings = [section["heading"] for section in sections or []]
                received = ("Examine this volume first." if sections is None else
                            [sections[i]["n"] for i in self._rank(headings, move.get("query", ""))]
                            or NO_HEADING)
            else:
                arguments = {key: value for key, value in move.items() if key != "query"}
                message = query(move["query"], **arguments)
                self.read[id] += message.get("charged", 0)
                # the model sees only the reply, or the error: what was charged and spent costs tokens
                received = message.get("reply", message.get("error"))
                if move["query"] == "examine" and "reply" in message:
                    self.headings[move["volume"]] = received.get("sections", [])
                if move["query"] == "read" and "reply" in message:
                    self.sections[(move["volume"], move["section"])] = received["text"]
            self.done[step] = received
            turns.append(json.dumps({**thought, "sent": move, "received": received}))

    def _already_read(self, question: str) -> list[str]:
        """Of the three sections read for earlier questions that fit this one best (with passages: the five
        passages of five sentences), those that fit into MEMORY characters, best first, as one turn;
        none if nothing fits."""
        pieces = [(volume, section, text) for (volume, section), text in self.sections.items()]
        if self.passages:  # BM25 favours long sections; passages are about the same length
            pieces = [(volume, section, " ".join(sentences[i:i + 5])) for volume, section, text in pieces
                      for sentences in [re.split(r"(?<=[.!?])\s+", text.strip())]
                      for i in range(0, len(sentences), 5)]
        found, room = [], MEMORY
        for index in (self._picked(question, pieces) if self.pick else
                      self._rank([text for _, _, text in pieces], question, k=5 if self.passages else 3)):
            volume, section, text = pieces[index]
            if len(text) <= room:
                found.append({"volume": volume, "section": section, "text": text})
                room -= len(text)
        return [json.dumps({"already read, no need to read again": found})] if found else []

    def _rank(self, texts: list[str], query: str, k: int = 5) -> list[int]:
        """BM25; with stopwords, the query leaves out the words in STOP, so they count for no text."""
        if self.stopwords:
            query = " ".join(word for word in re.findall(r"\w+", query.lower()) if word not in STOP)
        return bm25(texts, query, k=k)

    def _picked(self, question: str, pieces: list[tuple[str, int, str]]) -> list[int]:
        """The positions of the sections the model picks for this question, best first, from a line for
        each: where it is, its heading if the volume was examined, and its first sentence."""
        if not pieces:
            return []
        lines = []
        for n, (volume, section, text) in enumerate(pieces, 1):
            heading = next((s["heading"] for s in self.headings.get(volume, []) if s["n"] == section), None)
            where = f"{volume}, section {section}" + (f" ({heading})" if heading else "")
            first = re.split(r"(?<=[.!?])\s+", text.strip())[0]
            lines.append(f"{n}. {where}: {first}")
        prompt = PICK_READ.format(question=question, lines="\n".join(lines))
        reply = llm.chat([{"role": "user", "content": prompt}], temperature=0, seed=self.seed, max_tokens=60)
        numbers = (parse_move(reply, ("sections",)) or {}).get("sections") or []
        return [n - 1 for n in dict.fromkeys(numbers) if type(n) is int and 1 <= n <= len(pieces)][:3]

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


def _without_thought(turn: str) -> str:
    """A turn of the run without its thought; a turn that is no step stays as it is."""
    try:
        step = json.loads(turn)
    except json.JSONDecodeError:
        return turn
    if not isinstance(step, dict):
        return turn
    return json.dumps({key: value for key, value in step.items() if key != "thought"})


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
