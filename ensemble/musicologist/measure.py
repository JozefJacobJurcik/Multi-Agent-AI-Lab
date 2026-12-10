"""Plays the Musicologist and its plain-prompt baseline on practice instances of quest R, for the
comparison in M1 §2.1. Run it outside Docker, from ensemble/, like improviser/measure.py
(SETUP.md step 5):

    docker compose up --detach arena
    export ARCHIVE_ARENA_URL=ws://localhost:8765
    set -a; . ./.env; set +a
    python -m musicologist.measure 1 2 3 --seeds 3 --scoring PATH/TO/scoring-practice.json

Every variant plays every instance once per seed: the Musicologist (every title in the prompt, its
memory of sections already read, no tools in code); with bm25_search; with bm25_search and the
titles shown only for the step after an empty search or all_titles (titles-on-fail); with
bm25_search and other words for a search that finds nothing (synonyms); with find_in_toc or
find_years; with a short thought before each step (thoughts); the workflow approach (workflow.py);
and the plain-prompt baseline. The table has a row per run: correct answers, their support credit,
characters read, model tokens and the score as the scoring document computes it. The summary gives,
per variant, the mean and standard deviation of each over the runs that finished. A run that failed
shows its error as the reason.
"""

from __future__ import annotations

import argparse
import signal
import json
import logging
import os
import subprocess

import llm
from arena_client import connect
from core.conductor import Conductor
from evaluation.common import spread
from evaluation.measure_overture import trace_end
from musicologist.baselines import PromptMusicologist
from musicologist.musicologist import Musicologist
from musicologist.workflow import WorkflowMusicologist

COLUMNS = ["instance", "variant", "seed", "correct", "credit", "characters", "tokens", "score", "reason"]
VARIANTS = {  # each makes a musicologist for a seed
    "musicologist": Musicologist,  # every title in the prompt, memory, no tools in code
    "search": lambda seed: Musicologist(seed, tools=("bm25_search",)),
    "titles-on-fail": lambda seed: Musicologist(seed, tools=("bm25_search", "all_titles"), titles=False),
    "synonyms": lambda seed: Musicologist(seed, tools=("bm25_search",), expand=True),
    "toc": lambda seed: Musicologist(seed, tools=("find_in_toc",)),
    "years": lambda seed: Musicologist(seed, tools=("find_years",)),
    "thoughts": lambda seed: Musicologist(seed, think=True),
    "thoughts-search-toc": lambda seed: Musicologist(seed, tools=("bm25_search", "find_in_toc"), think=True),
    "passages": lambda seed: Musicologist(seed, passages=True),
    "memory-pick": lambda seed: Musicologist(seed, pick=True),
    "stopwords": lambda seed: Musicologist(seed, stopwords=True),
    "search-stopwords": lambda seed: Musicologist(seed, tools=("bm25_search",), stopwords=True),
    "titles-once": lambda seed: Musicologist(seed, tools=("all_titles",), titles=False, once=True),
    "thoughts-last": lambda seed: Musicologist(seed, think=True, last_thought=True),
    # every tool planned in M1 together: search, toc, years, synonyms, thoughts and passages
    "m1-tools": lambda seed: Musicologist(seed, tools=("bm25_search", "find_in_toc", "find_years"),
                                          expand=True, think=True, passages=True),
    "thoughts-stopwords": lambda seed: Musicologist(seed, think=True, stopwords=True),
    "thoughts-stopwords-titles-once": lambda seed: Musicologist(seed, tools=("all_titles",), titles=False,
                                                                once=True, think=True, stopwords=True),
    "workflow-second": lambda seed: WorkflowMusicologist(seed, second=True),
    "workflow-sections": lambda seed: WorkflowMusicologist(seed, sections=True),
    # both build on workflow-sections, the best so far (round 15)
    "workflow-more": lambda seed: WorkflowMusicologist(seed, sections=True, candidates=5),
    "workflow-no-skip": lambda seed: WorkflowMusicologist(seed, sections=True, no_skip=True),
    # workflow-more read two volumes at most: the model picked one or none (holdout); BM25 fills up
    "workflow-more-fill": lambda seed: WorkflowMusicologist(seed, sections=True, candidates=5, fill=True),
    "workflow-no-skip-retry": lambda seed: WorkflowMusicologist(seed, sections=True, no_skip=True,
                                                                retry=True),
    "titles-until-read": lambda seed: Musicologist(seed, tools=("all_titles",), titles=False,
                                                   until_read=True),
    "titles-until-read-cap": lambda seed: Musicologist(seed, tools=("all_titles",), titles=False,
                                                       until_read=True, cap=12_000),
    "workflow-checks": lambda seed: WorkflowMusicologist(seed, checks=True),
    "all-tools": lambda seed: Musicologist(seed, tools=("bm25_search", "all_titles",
                                                        "find_in_toc", "find_years")),
    "workflow": WorkflowMusicologist,
    "prompt": PromptMusicologist,
}


def ticket(instance: int, questions: int) -> str:
    """A ticket for one practice run of quest R with this many questions, asked for as ./practice does."""
    command = ["docker", "compose", "exec", "-T", "arena", "archive-arena", "practice", "--quest", "R",
               "--instance", str(instance), "--questions", str(questions), "--silence", "0"]
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()


def score(end: dict, tokens: int, scoring: dict, instance: int) -> float:
    """The run's score (scoring document §1): each right answer 1 plus its support credit, less the
    characters beyond the run's floor and the tokens, by the published weights."""
    items, weights = end["summary"]["items"], scoring["weights"]
    right = [item for item in items if item["state"] == "correct"]
    floor = scoring["floors"]["R"][str(instance)][str(len(items))]
    beyond = max(end["spent"]["characters"] - floor, 0)
    return round(len(right) + sum(item["supporting_credit"] for item in right)
                 - weights["characters_per_1000"] * beyond / 1000
                 - weights["tokens_per_1000"] * tokens / 1000, 2)


def play(musicologist: object, instance: int, questions: int, scoring: dict) -> dict:
    """One run with this musicologist: how many answers were correct, what it spent and its score."""
    tokens = llm.tokens
    run = ticket(instance, questions)
    conductor = Conductor(connect(os.environ["ARCHIVE_ARENA_URL"], run), musicologist=musicologist)
    conductor.play()
    tokens = llm.tokens - tokens
    end = trace_end(run)
    items = end["summary"]["items"]
    right = [item for item in items if item["state"] == "correct"]
    return {"correct": f"{len(right)}/{len(items)}",
            "credit": round(sum(item["supporting_credit"] for item in right), 2),
            "characters": end["spent"]["characters"], "tokens": tokens,
            "score": score(end, tokens, scoring, instance), "reason": end["reason"]}


class Only:
    """A musicologist that answers only the chosen questions; the Conductor skips the others, at no cost."""

    def __init__(self, musicologist, ids: set[str]) -> None:
        self.musicologist, self.ids = musicologist, ids

    def propose(self, item, store, query, feedback):
        return self.musicologist.propose(item, store, query, feedback) if item["id"] in self.ids else None

    def __getattr__(self, name):
        return getattr(self.musicologist, name)


RUN_LIMIT = 45 * 60  # seconds; the longest finished run so far took about 45 minutes


def give_up(signum, frame):
    raise TimeoutError(f"no end after {RUN_LIMIT // 60} minutes")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("instances", type=int, nargs="+", help="the practice instances to play")
    parser.add_argument("--seeds", type=int, default=3, help="runs per variant and instance")
    parser.add_argument("--first-seed", type=int, default=0,
                        help="the seed to start at, to go on after a stop")
    parser.add_argument("--questions", type=int, default=8, help="questions per run; fewer run faster")
    parser.add_argument("--variants", nargs="+", choices=list(VARIANTS), default=list(VARIANTS),
                        help="the variants to play, all if left out")
    parser.add_argument("--scoring", required=True,
                        help="scoring-practice.json: the weights and the practice floors")
    parser.add_argument("--only", nargs="+", default=[],
                        help="play only these questions, as instance/number such as 2/5; skip the others")
    parser.add_argument("--log", help="a file for every run's decisions and model replies")
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, give_up)
    scoring = json.loads(open(args.scoring).read())
    if args.log:
        logging.basicConfig(filename=args.log, level=logging.INFO,
                            format="%(asctime)s %(name)s %(message)s")

    print("| " + " | ".join(COLUMNS) + " |")
    print("|" + "---|" * len(COLUMNS))
    rows = []
    # seed first: every variant has a run on every instance early on
    for seed in range(args.first_seed, args.first_seed + args.seeds):
        for instance in args.instances:
            for variant in args.variants:
                row = {"instance": instance, "variant": variant, "seed": seed}
                try:  # a model call can hang for hours although the client gives up after 240 s
                    signal.alarm(RUN_LIMIT)
                    musicologist = VARIANTS[variant](seed)
                    chosen = {f"question-{q.split('/')[1]}" for q in args.only
                              if q.split("/")[0] == str(instance)}
                    if args.only:
                        musicologist = Only(musicologist, chosen)
                    row |= play(musicologist, instance, args.questions, scoring)
                except Exception as error:  # one failed run must not stop the comparison
                    row |= dict.fromkeys(COLUMNS[3:-1], "–") | {"reason": f"failed: {error!r}"}
                signal.alarm(0)
                rows.append(row)
                print("| " + " | ".join(str(row[column]) for column in COLUMNS) + " |", flush=True)

    print()
    for variant in args.variants:
        done = [row for row in rows if row["variant"] == variant and row["reason"] == "finished"]
        if not done:
            print(f"{variant}: no run finished")
            continue
        correct = [int(row["correct"].split("/")[0]) for row in done]
        print(f"{variant}, {len(done)} runs: correct {spread(correct)}, "
              f"characters {spread([row['characters'] for row in done])}, "
              f"tokens {spread([row['tokens'] for row in done])}, "
              f"score {spread([row['score'] for row in done])}")


if __name__ == "__main__":
    main()
