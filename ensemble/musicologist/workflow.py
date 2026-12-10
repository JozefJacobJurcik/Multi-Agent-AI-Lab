"""The Musicologist's workflow approach for quest R (M1 §2.1, the alternative to the agentic one): code
finds the volume and the section, the model only answers. BM25 picks one volume by title; if it does
not answer, one model call picks up to two more from all titles. For each volume, examine and BM25
over the headings pick a section, and one model call per section read says whether it holds the
answer. If BM25 finds no title, one short call gives other words for the search. On the last section
the model gives its best guess, and is asked once more if it says it found nothing. It is measured
against the Musicologist (measure.py).
"""

from __future__ import annotations

import re

import llm
from core.store import Proposal, SharedStore
from core.tools import bm25
from musicologist.musicologist import AGAIN, EXPAND, NOTHING, TEMPERATURE, Musicologist, parse_move

CANDIDATES = 3  # volumes tried per question: BM25's best, then up to two the model picks from all titles
PICK = """\
Which volumes most likely answer this question? The question: {question}
The volumes:
{titles}
Reply {{"volumes": ["v-4326", "v-1234"]}}: at most {k}, best first."""
SECTION = """\
Which section of this volume most likely answers the question? The question: {question}
The sections:
{headings}
Reply {{"section": 3}}."""

ASK = """\
You answer a question of the Reading Desk in the Archive Games from the sections below. \
The archive is the authority, not what you know.
The question: {question}
The sections read:
{sections}
If they answer it, reply {{"answer": "...", "supporting": ["v-4326"]}}: the shortest phrase that \
answers the question, in the archive's own words, as few words as possible (a number, a name), \
with no alternatives; \
supporting lists exactly the volumes the answer rests on. {otherwise}"""
NOT_YET = 'If they do not answer it, reply {"answer": null}.'
GUESS = ("If unsure, always give your best guess; you may use what you know if the sections do not say it.")
ONLY_GUESS = ("The question: {}\nReply with your best guess only, a few words (a number, a name), "
              "from what you know. No apology, no explanation.")
ASKS_YEAR = re.compile(r"\b(in )?(what|which) year\b|\bwhen (was|were|did|is)\b", re.I)
YEAR = r"\b(?:1[0-9]|20)[0-9]{2}\b"



class WorkflowMusicologist:
    def __init__(self, seed: int = 7, checks: bool = False, second: bool = False,
                 sections: bool = False, candidates: int = CANDIDATES, no_skip: bool = False,
                 retry: bool = False, fill: bool = False) -> None:
        self.seed = seed
        self.fill = fill  # the model picked too few volumes: the next BM25 hits, up to candidates
        self.retry = retry  # asked again after a failed check: volumes not read yet, and the refusal shown
        self.tried: dict[str, list[str]] = {}  # per question: the volumes read for it
        self.note = ""  # the Conductor's refusal, shown to the model on the second ask
        self.no_skip = no_skip  # still no answer after the ask again: one last call for the guess alone
        self.candidates = candidates  # volumes tried per question before the guess
        self.pick_sections = sections  # no heading shares a word with the question: the model picks one
        self.second = second  # a volume that does not answer: a second section, before the next volume
        self.checks = checks  # M1: code answers a year question itself if the section holds one year only
        self.volumes: list[dict] | None = None  # the browse reply
        self.hall: list[str] | None = None  # the reading hall's volumes when browse was last asked for
        self.headings: dict[str, list[dict]] = {}  # the sections of every volume examined
        self.sections: dict[tuple[str, int], str] = {}  # every section read in this run

    rate = Musicologist.rate  # the Overture: one model call over the options, as the Musicologist

    def propose(self, item: dict, store: SharedStore, query, feedback: str | None) -> Proposal | None:
        hall = (store.observation or {}).get("reading_hall", {}).get("volumes")
        if self.volumes is None or (hall is not None and hall != self.hall):  # browse is free
            self.volumes, self.hall = query("browse")["reply"]["volumes"], hall
        question, titles = item["text"], [volume["title"] for volume in self.volumes]
        skip = self.tried.get(item["id"], []) if self.retry and feedback else []
        self.note = f"Your earlier answer was refused: {feedback}" if skip else ""
        found = self._first(bm25(titles, question, k=len(skip) + 1), skip)
        if not found:  # no title shares a word with the question: one short call for other words
            words = llm.chat([{"role": "user", "content": EXPAND.format(question)}], temperature=0,
                             seed=self.seed, max_tokens=60)
            found = self._first(bm25(titles, words.choices[0].message.content or "", k=len(skip) + 1), skip)

        candidates, read, picked = [self.volumes[index]["id"] for index in found], [], False
        for n in range(self.candidates):
            if n == len(candidates) and not picked:  # BM25's volume did not answer, or there was none:
                # the model picks; if it names none it has not tried, the next BM25 hit
                more = self._pick(question, candidates, skip)
                more = more or [self.volumes[index]["id"]
                                for index in bm25(titles, question, k=self.candidates + len(skip))
                                if self.volumes[index]["id"] not in candidates + skip][:1]
                candidates, picked = candidates + more, True
                if self.fill:
                    hits = [self.volumes[index]["id"] for index in bm25(titles, question, k=len(titles))]
                    hits = [id for id in hits if id not in candidates + skip]
                    candidates += hits[:self.candidates - len(candidates)]
            if n == len(candidates):
                break
            volume = candidates[n]
            section = self._section(volume, question, query)
            text = self._read(volume, section, query)
            self.tried.setdefault(item["id"], []).append(volume)
            read.append(f"{volume}, section {section}: {text}")
            years = set(re.findall(YEAR, text)) if self.checks and ASKS_YEAR.search(question) else set()
            if len(years) == 1:  # clearly yes: no model call
                return Proposal(years.pop(), [volume], 0.0, "Musicologist")
            if n > 0 and n == len(candidates) - 1:
                return self._ask(question, read, volume, GUESS)
            proposal = self._ask(question, read, volume, NOT_YET)
            if proposal:
                return proposal
            other = self._section(volume, question, query, skip=section) if self.second else section
            if other != section:
                read.append(f"{volume}, section {other}: {self._read(volume, other, query)}")
                proposal = self._ask(question, read, volume, NOT_YET)
                if proposal:
                    return proposal
        return self._ask(question, read, read[-1].split(",")[0], GUESS) if read else None

    def _ask(self, question: str, read: list[str], volume: str, otherwise: str) -> Proposal | None:
        """One model call over the sections read; with GUESS a reply like "not found" is asked once more."""
        prompt = ASK.format(question=question, sections="\n".join(read), otherwise=otherwise)
        prompt += f"\n{self.note}" if self.note else ""
        reply = llm.chat([{"role": "user", "content": prompt}], temperature=TEMPERATURE, seed=self.seed,
                         max_tokens=300)
        move = parse_move(reply, ("answer",))
        if move and NOTHING.search(str(move.get("answer"))) and otherwise == GUESS:
            reply = llm.chat([{"role": "user", "content": prompt + "\n" + AGAIN.format(move["answer"])}],
                             temperature=TEMPERATURE, seed=self.seed, max_tokens=300)
            move = parse_move(reply, ("answer",))
            if self.no_skip and not (move and move.get("answer") and not NOTHING.search(str(move["answer"]))):
                reply = llm.chat([{"role": "user", "content": ONLY_GUESS.format(question)}],
                                 temperature=TEMPERATURE, seed=self.seed, max_tokens=30)
                move = {"answer": (reply.choices[0].message.content or "").strip(), "supporting": [volume]}
        if move and move.get("answer") and not NOTHING.search(str(move["answer"])):
            return Proposal(move["answer"], move.get("supporting", [volume]), 0.0, "Musicologist")
        return None  # not answered: the next volume, or the Conductor's fallback

    def _first(self, found: list[int], skip: list[str]) -> list[int]:
        """The best of these BM25 hits that is not to be skipped, as a list of at most one."""
        return [index for index in found if self.volumes[index]["id"] not in skip][:1]

    def _pick(self, question: str, tried: list[str], skip: list[str] = ()) -> list[str]:
        """Up to two more volumes, picked by the model from the titles of those not tried yet."""
        # the volumes tried are left out, not named: "none of these" was overread
        titles = "\n".join(f'{volume["id"]}: {volume["title"]}' for volume in self.volumes
                           if volume["id"] not in [*tried, *skip])
        prompt = PICK.format(question=question, titles=titles, k=self.candidates - len(tried))
        reply = llm.chat([{"role": "user", "content": prompt}], temperature=0, seed=self.seed, max_tokens=60)
        ids = {volume["id"] for volume in self.volumes}
        picked = (parse_move(reply, ("volumes",)) or {}).get("volumes") or []
        new = [id for id in dict.fromkeys(picked) if id in ids and id not in [*tried, *skip]]
        return new[:self.candidates - len(tried)]

    def _section(self, volume: str, question: str, query, skip: int | None = None) -> int:
        """The section whose heading fits the question best, by BM25; the first if none does; never skip."""
        if volume not in self.headings:
            self.headings[volume] = query("examine", volume=volume).get("reply", {}).get("sections", [])
        sections = [section for section in self.headings[volume] if section["n"] != skip]
        best = bm25([section["heading"] for section in sections], question, k=1)
        if best or not sections:
            return sections[best[0]]["n"] if best else skip or 1
        if len(sections) == 1 or not self.pick_sections:  # one section: nothing to pick from
            return sections[0]["n"]
        return self._pick_section(question, sections)

    def _pick_section(self, question: str, sections: list[dict]) -> int:
        """One short call with the headings only; the first section if the model names none of them."""
        headings = "\n".join(f'{section["n"]}: {section["heading"]}' for section in sections)
        reply = llm.chat([{"role": "user", "content": SECTION.format(question=question, headings=headings)}],
                         temperature=0, seed=self.seed, max_tokens=20)
        n = (parse_move(reply, ("section",)) or {}).get("section")
        return n if n in {section["n"] for section in sections} else sections[0]["n"]

    def _read(self, volume: str, section: int, query) -> str:
        if (volume, section) not in self.sections:
            reply = query("read", volume=volume, section=section).get("reply", {})
            self.sections[(volume, section)] = reply.get("text", "")
        return self.sections[(volume, section)]
