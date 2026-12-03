"""Plays the practice Overture to try the Player at the locked doors. A stand-in Improviser walks the
trolley into every locked exit it finds, the nearest first, and explores until every exit has been
tried. At each door the team's Conductor has the Player answer the puzzle as in a real run, with the
same checks. No question is answered, so only the Player may call the model. Run it outside Docker,
from ensemble/, like improviser/measure.py (SETUP.md step 5):

    docker compose up --detach arena
    export ARCHIVE_ARENA_URL=ws://localhost:8765
    set -a; . ./.env; set +a              # the model's settings, for puzzles the model solves
    python -m player.doors

For each door it prints the arena's result, the puzzle, and every action sent there, with who decided
it and why and the arena's reply. An answer the arena refuses shows its code, and the door is skipped.
A traceback from the Player goes to stderr, or with --log FILE into that file, with every decision
and model reply. Keep that file out of the repository.
"""

from __future__ import annotations

import argparse
import json
import logging
import os

import llm
from arena_client import connect
from core.conductor import Conductor, Decision
from core.store import SharedStore
from evaluation.measure_overture import ticket
from improviser.improviser import Improviser
from player.player import Player


class DoorWalker(Improviser):
    """Walks into the nearest locked exit not tried yet, else explores by the Improviser's rule 3, and
    ends the run once every exit has been tried."""

    def __init__(self) -> None:
        super().__init__()
        self.locked: set[tuple[str, int]] = set()  # (place, exit) shown locked
        self.tried: set[tuple[str, int]] = set()  # the locked exits that have led to their door

    def fetch(self, store: SharedStore, left: dict[str, list[str]], goal: tuple[str, int] | None,
              feedback: str | None) -> dict | None:
        if feedback is not None:  # the arena refused the last walk: the Conductor walks the nearest exit
            return None
        archive = store.map
        exits = store.observation["trolley"]["position"]["exits"]
        self.locked |= {(archive.here, e["exit"]) for e in exits if e.get("locked")}
        # Tried only once it has led to the door: a walk in from the door's open side files the same
        # exit as leading to the room beyond.
        self.tried |= {exit for exit in self.locked if archive.leads.get(exit) in archive.doors}
        doors = self.costs(store, sorted(self.locked - self.tried))
        if doors:
            place, number = min(doors, key=doors.get)
            why = f"the nearest locked exit is {number} of {place}, {doors[place, number]} away"
            if place != archive.here:
                number = archive.first_exit(place)
            return self._walk(store, number, "exploring", why)
        return self._explore(store) or {"action": "end"}


class DoorConductor(Conductor):
    """The team's Conductor with the Overture cut down to its doors. At a door whose puzzle is open, the
    Player answers it through the Conductor's own _answer, as in _overture. Everywhere else the
    Improviser moves the trolley, with nothing to fetch."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.tries: list[dict] = []  # every action sent at a door: its gate, decision and the outcome

    def play(self) -> dict:
        last = super().play()
        self._file_outcome()
        return last

    def _overture(self) -> Decision:
        self._file_outcome()
        here = self.store.observation["trolley"]["position"]["id"]
        if here in self.store.open_items():
            decision = self._answer(here)
            self.tries.append({"gate": here, "decision": decision})
            return decision
        return self._move("fetch", {}, None)

    def _file_outcome(self) -> None:
        """Files the arena's reply to the last action sent at a door, once it has come, with that action.
        A refused answer shows here as invalid, with the arena's code."""
        if self.tries and "outcome" not in self.tries[-1]:
            self.tries[-1]["outcome"] = self.store.observation.get("outcome", {})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-steps", type=int, default=200, help="the arena stops the run there")
    parser.add_argument("--log", help="a file for the run's decisions and model replies")
    args = parser.parse_args()
    if args.log:
        logging.basicConfig(filename=args.log, level=logging.INFO,
                            format="%(asctime)s %(name)s %(message)s")

    arena = connect(os.environ["ARCHIVE_ARENA_URL"], ticket(args.max_steps))
    conductor = DoorConductor(arena, improviser=DoorWalker(), player=Player())
    last = conductor.play()
    results = conductor.store.results()
    gates = list(dict.fromkeys(attempt["gate"] for attempt in conductor.tries))  # in the order reached
    for gate in gates:
        print(f"{gate}: {results.get(gate, 'no result')}")
        print(f"  puzzle: {conductor.store.item(gate)['text']}")
        for attempt in (attempt for attempt in conductor.tries if attempt["gate"] == gate):
            decision = attempt["decision"]
            print(f"  sent by {decision.by} ({decision.why}): {json.dumps(decision.action)}")
            print(f"  arena: {json.dumps(attempt['outcome'])}")
        print()
    opened = sum(results.get(gate) == "correct" for gate in gates)
    print(f"{opened} of {len(gates)} doors opened, {llm.tokens} tokens. The run is over: "
          f"{last.get('reason')}, {last['spent']['steps']} steps")


if __name__ == "__main__":
    main()
