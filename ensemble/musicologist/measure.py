"""Plays the Musicologist and its plain-prompt baseline on practice instances of quest R, for the
comparison in M1 §2.1. Run it outside Docker, from ensemble/, like improviser/measure.py
(SETUP.md step 5):

    docker compose up --detach arena
    export ARCHIVE_ARENA_URL=ws://localhost:8765
    set -a; . ./.env; set +a
    python -m musicologist.measure 1 2 3 --seeds 3

Both variants play every instance once per seed. The table has a row per run: correct answers,
characters read and model tokens. The summary gives, per variant, the mean and standard deviation of
each over the runs that finished. A run that failed shows its error as the reason.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess

import llm
from arena_client import connect
from core.conductor import Conductor
from evaluation.common import spread
from musicologist.baselines import PromptMusicologist
from musicologist.musicologist import Musicologist

COLUMNS = ["instance", "variant", "seed", "correct", "characters", "tokens", "reason"]
VARIANTS = {"musicologist": Musicologist, "prompt": PromptMusicologist}


def ticket(instance: int) -> str:
    """A ticket for one practice run of quest R, asked for as ./practice does."""
    command = ["docker", "compose", "exec", "-T", "arena", "archive-arena", "practice", "--quest", "R",
               "--instance", str(instance), "--silence", "0"]
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()


def play(musicologist: object, instance: int) -> dict:
    """One run with this musicologist: how many answers were correct, and what it spent."""
    tokens = llm.tokens
    arena = connect(os.environ["ARCHIVE_ARENA_URL"], ticket(instance))
    conductor = Conductor(arena, musicologist=musicologist)
    last = conductor.play()
    results = list(conductor.store.results().values())
    return {"correct": f"{results.count('correct')}/{len(results)}",
            "characters": last["spent"]["characters"], "tokens": llm.tokens - tokens,
            "reason": last.get("reason")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("instances", type=int, nargs="+", help="the practice instances to play")
    parser.add_argument("--seeds", type=int, default=3, help="runs per variant and instance")
    parser.add_argument("--log", help="a file for every run's decisions and model replies")
    args = parser.parse_args()
    if args.log:
        logging.basicConfig(filename=args.log, level=logging.INFO,
                            format="%(asctime)s %(name)s %(message)s")

    print("| " + " | ".join(COLUMNS) + " |")
    print("|" + "---|" * len(COLUMNS))
    rows = []
    for instance in args.instances:
        for variant, kind in VARIANTS.items():
            for seed in range(args.seeds):
                row = {"instance": instance, "variant": variant, "seed": seed}
                try:
                    row |= play(kind(seed), instance)
                except Exception as error:  # one failed run must not stop the comparison
                    row |= dict.fromkeys(COLUMNS[3:-1], "–") | {"reason": f"failed: {error!r}"}
                rows.append(row)
                print("| " + " | ".join(str(row[column]) for column in COLUMNS) + " |", flush=True)

    print()
    for variant in VARIANTS:
        done = [row for row in rows if row["variant"] == variant and row["reason"] == "finished"]
        if not done:
            print(f"{variant}: no run finished")
            continue
        correct = [int(row["correct"].split("/")[0]) for row in done]
        print(f"{variant}, {len(done)} runs: correct {spread(correct)}, "
              f"characters {spread([row['characters'] for row in done])}, "
              f"tokens {spread([row['tokens'] for row in done])}")


if __name__ == "__main__":
    main()
