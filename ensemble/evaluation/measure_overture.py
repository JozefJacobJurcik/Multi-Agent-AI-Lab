"""Plays the Overture with each way of taking volumes (Conductor take=): every volume of the rooms
the questions need, or only those the Musicologist picks by title. Run it outside Docker, from
ensemble/, like improviser/measure.py (SETUP.md step 5):

    docker compose up --detach arena
    export ARCHIVE_ARENA_URL=ws://localhost:8765
    set -a; . ./.env; set +a
    python -m evaluation.measure_overture PATH/TO/scoring-practice.json --seeds 3

scoring-practice.json comes with the course's scoring document: the weights and the practice floors.
Each take plays the practice Overture once per Musicologist seed. The table has a row per run:
questions right, their support credit, characters read, distance, tokens, and the score as the
scoring document computes it. Result, characters and distance come from the last line of the
arena's trace in traces/, tokens from llm.tokens. The summary gives, per take, the mean and standard
deviation of each over the runs that finished. A run that failed shows its error as the reason.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import time
from pathlib import Path

import llm
from arena_client import connect
from core.conductor import Conductor
from evaluation.common import spread
from improviser.improviser import Improviser
from musicologist.workflow import WorkflowMusicologist
from player.player import Player

COLUMNS = ["take", "seed", "right", "credit", "characters", "distance", "tokens", "score", "reason"]
TAKES = ["rooms", "titles"]


def ticket(max_steps: int) -> str:
    """A ticket for one practice run of the Overture, asked for as ./practice does."""
    command = ["docker", "compose", "exec", "-T", "arena", "archive-arena", "practice", "--quest", "O",
               "--max-steps", str(max_steps), "--silence", "0"]
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()


def trace_end(ticket: str) -> dict:
    """The last line of the arena's trace of the run, "event": "end", once the arena has written it."""
    for _ in range(50):
        for path in Path("traces").glob(f"*-{ticket.removeprefix('T-')}.jsonl"):
            lines = path.read_text().splitlines()
            last = json.loads(lines[-1]) if lines else {}
            if last.get("event") == "end":
                return last
        time.sleep(0.1)
    raise RuntimeError(f"no end in the trace of {ticket}")


def play(take: str, seed: int, scoring: dict, max_steps: int) -> dict:
    """One run, and its score (scoring document §1 and §3)."""
    tokens = llm.tokens
    run = ticket(max_steps)
    conductor = Conductor(connect(os.environ["ARCHIVE_ARENA_URL"], run), improviser=Improviser(),
                          musicologist=WorkflowMusicologist(seed, sections=True, candidates=5),
                          player=Player(), take=take)  # the Musicologist main.py plays
    conductor.play()
    tokens = llm.tokens - tokens
    end = trace_end(run)
    right = [item for item in end["summary"]["items"]
             if item["kind"] == "question" and item["state"] == "correct"]
    credit = sum(item["supporting_credit"] for item in right)
    characters, distance = end["spent"]["characters"], end["spent"]["distance"]
    weights, floor = scoring["weights"], scoring["floors"]["O"]["0"]  # a team of three gets no claims
    score = (len(right) + credit - weights["characters_per_1000"] * max(characters - floor, 0) / 1000
             - weights["tokens_per_1000"] * tokens / 1000 - weights["distance_per_unit"] * distance)
    return {"right": len(right), "credit": round(credit, 2), "characters": characters,
            "distance": distance, "tokens": tokens, "score": round(score, 2), "reason": end["reason"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scoring", help="the course's scoring-practice.json")
    parser.add_argument("--seeds", type=int, default=3, help="runs per take")
    parser.add_argument("--max-steps", type=int, default=200, help="the arena stops a run there")
    parser.add_argument("--log", help="a file for every run's decisions and model replies")
    args = parser.parse_args()
    scoring = json.loads(Path(args.scoring).read_text())
    if args.log:
        logging.basicConfig(filename=args.log, level=logging.INFO,
                            format="%(asctime)s %(name)s %(message)s")

    print("| " + " | ".join(COLUMNS) + " |")
    print("|" + "---|" * len(COLUMNS))
    rows = []
    for take in TAKES:
        for seed in range(args.seeds):
            row = {"take": take, "seed": seed}
            try:
                row |= play(take, seed, scoring, args.max_steps)
            except Exception as error:  # one failed run must not stop the comparison
                row |= dict.fromkeys(COLUMNS[2:-1], "–") | {"reason": f"failed: {error!r}"}
            rows.append(row)
            print("| " + " | ".join(str(row[column]) for column in COLUMNS) + " |", flush=True)

    print()
    for take in TAKES:
        done = [row for row in rows if row["take"] == take and row["reason"] == "finished"]
        if not done:
            print(f"{take}: no run finished")
            continue
        print(f"{take}, {len(done)} runs: " + ", ".join(
            f"{column} {spread([row[column] for row in done])}" for column in COLUMNS[2:-1]))


if __name__ == "__main__":
    main()
