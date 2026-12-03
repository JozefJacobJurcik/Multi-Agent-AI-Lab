"""The map of the archive, as far as the trolley has seen it. It lives in the shared store
(CONTEXT.md, decision 6), which hands it every arena message together with the action sent.

A place is filed when the trolley arrives: its exits with their lengths and, in a room, the volumes
on its shelves. A walk adds its corridor both ways, since the exit the trolley arrived by leads back
(README §4). Until it is walked, an exit shows only its length. Shortest paths come from NetworkX
(Hagberg et al., 2008).

In the Overture the map also keeps each exit's sign (the topic of the room beyond, "Junction" or
"Reading hall"), each room's topic and the locked doors reached (README §7.6). A solved puzzle takes
the trolley through its door in the reply to the answer, for nothing more than the walk to the door,
and that arrival joins the door and the place beyond it. So a path may lead through a locked door
until its puzzle fails or is skipped. From then on the door stays locked, and no path leaves by an
exit to it.
"""

from __future__ import annotations

import math

import networkx as nx


class ArchiveMap:
    def __init__(self) -> None:
        self.graph = nx.Graph()  # the places reached, joined by the corridors walked
        self.exits: dict[str, dict[int, int]] = {}  # place -> {exit: length}, places in the order found
        self.leads: dict[tuple[str, int | None], str] = {}  # (place, exit) -> where it leads once walked
        self.volumes: dict[str, list[str]] = {}  # room -> the volumes on its shelves when last seen
        self.signs: dict[tuple[str, int], str] = {}  # (place, exit) -> its sign
        self.topics: dict[str, str] = {}  # room -> its topic
        self.doors: set[str] = set()  # the locked doors reached, by the id of their puzzle
        self.barred: set[tuple[str, int]] = set()  # (place, exit) to a door that stays locked
        self.here: str | None = None
        self.hall: str | None = None

    def observe(self, message: dict, sent: dict | None) -> None:
        """File where the trolley stands and the corridor that brought it there."""
        if "trolley" not in message:
            return
        position = message["trolley"]["position"]
        move = message.get("outcome", {}).get("move", {})
        if move and sent and sent.get("action") == "walk":
            self._join(self.here, sent["exit"], position["id"], move["via"], move["walked"])
        elif self.here not in (None, position["id"]):  # a solved puzzle: through its door, by no exit
            self._join(self.here, None, position["id"], move.get("via"), move.get("walked", 0))
        answer = message.get("outcome", {}).get("answer", {})
        if answer.get("to") in self.doors and answer.get("result") != "correct":  # failed or skipped
            self.barred |= {exit for exit, place in self.leads.items() if place == answer["to"]}
        self.here = position["id"]
        self.graph.add_node(self.here)
        exits = position.get("exits", [])
        self.exits[self.here] = {e["exit"]: e["length"] for e in exits}
        self.signs.update({(self.here, e["exit"]): e["sign"] for e in exits if "sign" in e})
        if position["kind"] == "reading_hall":
            self.hall = self.here
        if position["kind"] == "locked_door":
            self.doors.add(self.here)
        if "topic" in position:
            self.topics[self.here] = position["topic"]
        if "volumes" in position:
            self.volumes[self.here] = list(position["volumes"])

    def untried(self) -> list[tuple[str, int, int]]:
        """Every exit not walked yet, as (place, exit, length). A door is passed only by solving its
        puzzle, so its exits are left out."""
        return [(place, number, length) for place, exits in self.exits.items() if place not in self.doors
                for number, length in exits.items() if (place, number) not in self.leads]

    def distance(self, start: str, end: str) -> float:
        """The length of the shortest known path, inf if none is known."""
        try:
            return nx.shortest_path_length(self.graph, start, end, weight=self._length)
        except nx.NetworkXNoPath:
            return math.inf

    def first_exit(self, place: str) -> int | None:
        """The exit here that starts the shortest known path to the place, None if none is known."""
        try:
            path = nx.shortest_path(self.graph, self.here, place, weight=self._length)
        except nx.NetworkXNoPath:
            return None
        return self.graph.edges[self.here, path[1]]["exit_at"][self.here]

    def _length(self, start: str, end: str, corridor: dict) -> int | None:
        """The corridor's length walked from start, None (no way) if it leaves start by a barred exit."""
        return None if (start, corridor["exit_at"][start]) in self.barred else corridor["length"]

    def _join(self, start: str, start_exit: int | None, end: str, end_exit: int | None,
              length: int) -> None:
        self.leads[start, start_exit] = end
        self.leads[end, end_exit] = start
        known = self.graph.get_edge_data(start, end)
        # A corridor back to the same place shortens no path; of two between the same places, the
        # shorter is the one to walk.
        if start != end and (known is None or length < known["length"]):
            self.graph.add_edge(start, end, length=length, exit_at={start: start_exit, end: end_exit})
