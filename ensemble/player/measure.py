"""Compare the robust Player with its model-only baseline on matched Gate instances.

Run from ensemble/ after starting the practice arena and loading .env:

    docker compose up --detach arena
    export ARCHIVE_ARENA_URL=ws://localhost:8765
    set -a; . ./.env; set +a
    python -m player.measure 1 2 3

Each variant gets a fresh ticket for the same practice instance. The report shows puzzles
answered correctly, skipped, steps, model tokens and the run result.
"""

from __future__ import annotations

import argparse
import os
import subprocess

import llm
from arena_client import connect
from core.conductor import Conductor
from player.player import Player
from player.player_baseline import PlayerBaseline

COLUMNS = ["instance", "implementation", "correct", "skipped", "steps", "tokens", "reason"]
VARIANTS = {"designed Player implementation": Player, "model-only baseline": PlayerBaseline}


def ticket(instance: int) -> str:
    """Request a fresh Gate practice ticket for a fixed puzzle instance."""
    command = [
        "docker", "compose", "exec", "-T", "arena", "archive-arena", "practice",
        "--quest", "G", "--instance", str(instance), "--silence", "0",
    ]
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()


def play(agent: object, instance: int) -> dict:
    """Run one Player variant and return correctness and resource usage."""
    tokens_before = llm.tokens
    arena = connect(os.environ["ARCHIVE_ARENA_URL"], ticket(instance))
    conductor = Conductor(arena, player=agent)
    last = conductor.play()
    results = list(conductor.store.results().values())
    return {
        "correct": f"{results.count('correct')}/{len(results)}",
        "skipped": results.count("skipped"),
        "steps": last["spent"]["steps"],
        "tokens": llm.tokens - tokens_before,
        "reason": last.get("reason", "unknown"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("instances", type=int, nargs="+", help="Gate practice instance numbers")
    args = parser.parse_args()

    print("| " + " | ".join(COLUMNS) + " |")
    print("|" + "---|" * len(COLUMNS))
    rows = []
    for instance in args.instances:
        for implementation, agent_type in VARIANTS.items():
            row = {"instance": instance, "implementation": implementation}
            tokens_before = llm.tokens
            try:
                row |= play(agent_type(), instance)
            except Exception as error:  # Keep a failed run from stopping the comparison.
                row |= {
                    "correct": "–",
                    "skipped": "–",
                    "steps": "–",
                    "tokens": llm.tokens - tokens_before,
                    "reason": f"failed: {error!r}",
                }
            rows.append(row)
            print("| " + " | ".join(str(row[column]) for column in COLUMNS) + " |", flush=True)

    print("\nSummary:")
    for implementation in VARIANTS:
        completed = [
            row for row in rows
            if row["implementation"] == implementation and row["reason"] == "finished"
        ]
        if not completed:
            print(f"{implementation}: no run finished")
            continue
        correct = sum(int(row["correct"].split("/")[0]) for row in completed)
        total = sum(int(row["correct"].split("/")[1]) for row in completed)
        print(
            f"{implementation}: {correct}/{total} correct across {len(completed)} runs; "
            f"{sum(row['skipped'] for row in completed)} skipped; "
            f"{sum(row['steps'] for row in completed)} steps; "
            f"{sum(row['tokens'] for row in completed)} model tokens"
        )


if __name__ == "__main__":
    main()
