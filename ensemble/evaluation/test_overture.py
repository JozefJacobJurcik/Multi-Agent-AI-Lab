"""The Overture on small archives: whole runs through the Conductor with all three specialists, and the
Musicologist's rate and the Improviser's costs on their own."""

import llm
from core.conductor import Conductor
from core.store import Proposal, SharedStore
from improviser.improviser import Improviser
from musicologist.musicologist import Musicologist
from musicologist.test_musicologist import replies
from player.player import Player
from player.test_player import arena_prompt, expected_grid

MAX_STEPS = 200  # as the arena's --max-steps: a run that goes round in circles stops, not the tests
GRID = expected_grid(4, 2, 2)
PUZZLE = arena_prompt(4, 2, 2, [str(cell) if i % 2 else "-"  # every other cell is given
                                for i, cell in enumerate(cell for row in GRID for cell in row)])
# question -> (text, answer, the volume that holds the answer)
QUESTIONS = {"question-1": ("Which filter does the archive recommend?", "Butterworth", "v-1"),
             "question-2": ("How many colours did the first display show?", "sixteen", "v-3")}


class Overture:
    """A small archive that plays the Overture as README §3, §4 and §7.6 describe. H is the hall.

    corridors are (place, exit, place, exit, length), rooms map a room to (topic, volumes) and doors
    map a locked exit (place, exit) to its gate. A door locks its corridor from that side only: the
    locked exit leads to the door, whose one exit leads back, and GRID opens it. titles give what
    browse shows for a volume, else its id. Of the queries, only browse is answered.
    """

    def __init__(self, corridors: list[tuple], rooms: dict[str, tuple[str, list[str]]],
                 questions: dict[str, tuple[str, str, str]],
                 doors: dict[tuple[str, int], str] | None = None,
                 titles: dict[str, str] | None = None) -> None:
        self.ends = {}
        for a, exit_a, b, exit_b, length in corridors:
            self.ends[a, exit_a] = (b, exit_b, length)
            self.ends[b, exit_b] = (a, exit_a, length)
        self.topics = {room: topic for room, (topic, _) in rooms.items()}
        self.shelves = {room: list(volumes) for room, (_, volumes) in rooms.items()}
        self.texts = {id: text for id, (text, _, _) in questions.items()}
        self.right = {id: answer for id, (_, answer, _) in questions.items()}
        self.doors, self.beyond = doors or {}, {}
        for (place, number), gate in self.doors.items():
            beyond, via, length = self.ends[place, number]
            self.beyond[gate] = (beyond, via)
            self.ends[gate, 1] = (place, number, length)
            self.texts[gate], self.right[gate] = PUZZLE, GRID
        self.titles = titles or {}
        self.open, self.new, self.opened, self.results = list(questions), set(questions), set(), {}
        self.here, self.carrying, self.hall, self.entered = "H", [], [], ["H"]
        self.spent = {"steps": 0, "distance": 0, "characters": 0}
        self.observation = self._message(quest={"id": "O", "goal": "..."})

    @property
    def done(self) -> bool:
        return self.observation["done"]

    def step(self, action: dict) -> dict:
        self.spent["steps"] += 1
        outcome = {}
        if action["action"] == "walk":
            self._walk(action["exit"], outcome)
        if action["action"] == "take":
            for volume in action["volumes"]:
                self.shelves[self.here].remove(volume)
            self.carrying = self.carrying + action["volumes"]
            outcome["took"] = {"volumes": action["volumes"]}
        if action["action"] in ("answer", "skip"):
            self._answer(action, outcome)
        self.observation = self._message(end=action["action"] == "end", outcome=outcome)
        return self.observation

    def query(self, name: str, **arguments) -> dict:
        lit = self.hall + self.carrying + self.shelves.get(self.here, [])
        volumes = sorted(lit, key=lambda volume: self.titles.get(volume, volume))
        reply = {"volumes": [{"index": index, "id": volume, "title": self.titles.get(volume, volume),
                              "characters": 100} for index, volume in enumerate(volumes, 1)]}
        return {"query": name, "reply": reply, "charged": 0, "spent": dict(self.spent)}

    def _walk(self, number: int, outcome: dict) -> None:
        place, via, length = self.ends[self.here, number]
        gate = self.doors.get((self.here, number))
        if gate and gate not in self.opened:
            place, via = gate, 1
            if gate not in self.open and gate not in self.results:  # posed on the first arrival
                self.open.append(gate)
                self.new.add(gate)
        self.here = place
        self.entered.append(place)
        self.spent["distance"] += length
        outcome["move"] = {"walked": length, "via": via}
        if place == "H" and self.carrying:
            outcome["deposited"] = {"volumes": self.carrying}
            self.hall, self.carrying = self.hall + self.carrying, []

    def _answer(self, action: dict, outcome: dict) -> None:
        item = action["to"]
        if action["action"] == "answer" and item.startswith("gate") and item != self.here:
            outcome["invalid"] = {"code": "not_at_door"}
            return
        result = ("skipped" if action["action"] == "skip" else
                  "correct" if action["answer"] == self.right[item] else "incorrect")
        self.open.remove(item)
        self.results[item] = result
        outcome["answer"] = {"to": item, "result": result}
        if item.startswith("gate") and result == "correct":  # through the door, at no cost
            self.opened.add(item)
            self.here, via = self.beyond[item]
            self.entered.append(self.here)
            outcome["move"] = {"walked": 0, "via": via}

    def _message(self, end: bool = False, **first) -> dict:
        kind = ("reading_hall" if self.here == "H" else "room" if self.here in self.topics else
                "locked_door" if self.here in self.beyond else "junction")
        exits = sorted((number, length) for (place, number), (_, _, length) in self.ends.items()
                       if place == self.here)
        position = {"kind": kind, "id": self.here,
                    "exits": [self._exit(number, length) for number, length in exits]}
        if kind == "room":
            position["topic"] = self.topics[self.here]
            position["volumes"] = list(self.shelves[self.here])
        setlist = []
        for id in self.open:  # an item's text comes only in the message that poses it
            item = {"id": id, "attempts_remaining": 1}
            if id in self.new:
                item["text"] = self.texts[id]
            setlist.append(item)
        self.new = set()
        finished = not any(id.startswith("question") for id in self.open)
        stopped = self.spent["steps"] >= MAX_STEPS
        message = {**first, "trolley": {"position": position, "carrying": self.carrying, "capacity": 5},
                   "reading_hall": {"volumes": self.hall}, "setlist": setlist, "spent": dict(self.spent),
                   "done": finished or end or stopped}
        if message["done"]:
            message["reason"] = "finished" if finished else "ended" if end else "stopped"
        return message

    def _exit(self, number: int, length: int) -> dict:
        beyond = self.ends[self.here, number][0]
        exit = {"exit": number, "length": length,
                "sign": "Reading hall" if beyond == "H" else self.topics.get(beyond, "Junction")}
        gate = self.doors.get((self.here, number))
        if gate and gate not in self.opened:
            exit["locked"] = True
        return exit


class Reader(Musicologist):
    """Answers a question once the volume that holds its answer is on the reading hall's shelves, as
    if it had read it there. rate is the Musicologist's own. asked: the questions it was asked."""

    def __init__(self, questions: dict[str, tuple[str, str, str]]) -> None:
        super().__init__()
        self.questions = questions
        self.asked = []

    def propose(self, item, store, query, feedback):
        self.asked.append(item["id"])
        _, answer, volume = self.questions[item["id"]]
        if volume in store.observation["reading_hall"]["volumes"]:
            return Proposal(answer, [volume], 0.9, "Musicologist")
        return None


class WrongPlayer:
    def propose(self, item, store, query, feedback):
        return Proposal([[1]], [], 0.0, "Player")


def three_rooms(titles: dict[str, str] | None = None) -> Overture:
    """H -3- A, H -4- junction J -5- B, H -2- C. question-1 is answered in A, question-2 in B."""
    return Overture([("H", 1, "A", 1, 3), ("H", 2, "J", 1, 4), ("J", 2, "B", 1, 5), ("H", 3, "C", 1, 2)],
                    {"A": ("Signal Processing", ["v-1", "v-2"]), "B": ("Colour Displays", ["v-3"]),
                     "C": ("Sampling", ["v-4", "v-5"])},
                    QUESTIONS, titles=titles)


def behind_a_door() -> tuple[Overture, dict]:
    """H -2- A -6- B, with the door of gate-1 on A's exit 2. The question is answered in B."""
    questions = {"question-1": QUESTIONS["question-2"]}
    arena = Overture([("H", 1, "A", 1, 2), ("A", 2, "B", 1, 6)],
                     {"A": ("Signal Processing", ["v-1"]), "B": ("Colour Displays", ["v-3"])},
                     questions, doors={("A", 2): "gate-1"})
    return arena, questions


def round_a_door(questions: dict, in_a: list[str] | None = None) -> Overture:
    """H -4- junction J -3- B -2- A -4- J, and H -2- C. As gate-1 on the practice Overture, B's exit 2
    leads straight into A, but A's exit 2 is locked and ends at the door. question-1 is answered in A,
    question-2 in B, question-3 in C. in_a: the volumes on A's shelves, v-1 if not given."""
    return Overture([("H", 1, "J", 1, 4), ("J", 2, "B", 1, 3), ("B", 2, "A", 2, 2), ("A", 1, "J", 3, 4),
                     ("H", 2, "C", 1, 2)],
                    {"A": ("Signal Processing", in_a or ["v-1"]), "B": ("Colour Displays", ["v-3"]),
                     "C": ("Sampling", ["v-4"])},
                    questions, doors={("A", 2): "gate-1"})


def play(arena: Overture, questions: dict, player: object = None, take: str = "rooms") -> Conductor:
    conductor = Conductor(arena, improviser=Improviser(), musicologist=Reader(questions),
                          player=player or Player(), take=take)
    conductor.play()
    return conductor


def test_only_the_rooms_the_questions_need_are_entered(monkeypatch):
    # In the hall question-2 fits no topic in view (option 1). Beyond the junction, Colour Displays does.
    chat = replies('{"question-1": [3], "question-2": [1]}', '{"question-1": [4], "question-2": [2]}')
    monkeypatch.setattr(llm, "chat", chat)
    arena = three_rooms()
    play(arena, QUESTIONS)
    last = arena.observation
    assert last["reason"] == "finished"
    assert arena.results == {"question-1": "correct", "question-2": "correct"}
    # The junction first: it is worth both questions, as neither is settled, 2 for 4 against A's 1 for
    # 3. Then B, 5 away, before A, 7 away. Nothing in C is needed.
    assert arena.entered == ["H", "J", "B", "J", "H", "A", "H"]
    assert last["spent"]["distance"] == 24
    assert "1. a room not in view yet\n2. Sampling\n3. Signal Processing\n" in chat.prompts[0]
    # Rated again only when new topics come into view.
    assert len(chat.prompts) == 2 and "2. Colour Displays\n" in chat.prompts[1]


def test_the_player_opens_a_door_and_the_trolley_goes_through(monkeypatch):
    chat = replies('{"question-1": [1]}', '{"question-1": [2]}')
    monkeypatch.setattr(llm, "chat", chat)
    arena, questions = behind_a_door()
    conductor = play(arena, questions)
    assert arena.results == {"gate-1": "correct", "question-1": "correct"}
    # Through the door at no cost, and back by the corridor it opened: the map joined the door and B,
    # so the way back was planned, not left to the Conductor's nearest exit.
    assert arena.entered == ["H", "A", "gate-1", "B", "A", "H"] and conductor.fetch_defaults == 0
    assert arena.observation["spent"]["distance"] == 16
    assert len(chat.prompts) == 2  # the two ratings: the Player solves a sudoku without the model


def test_after_a_failed_puzzle_the_door_stays_shut_and_the_run_still_finishes(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [1]}', '{"question-1": [2]}'))
    arena, questions = behind_a_door()
    conductor = play(arena, questions, player=WrongPlayer())
    assert arena.observation["reason"] == "finished"
    assert arena.results == {"gate-1": "incorrect", "question-1": "skipped"}
    assert arena.entered == ["H", "A", "gate-1", "A", "H"] and conductor.fetch_defaults == 0
    assert conductor.answerers["question"].asked == []  # its room was never reached


def test_a_known_way_through_a_locked_door_is_taken_and_the_player_opens_it(monkeypatch):
    chat = replies('{"question-1": [1], "question-2": [1]}',  # in the hall: only Sampling is in view
                   '{"question-1": [4], "question-2": [2]}')  # at J
    monkeypatch.setattr(llm, "chat", chat)
    arena = round_a_door(QUESTIONS)
    conductor = play(arena, QUESTIONS)
    assert arena.results == {"gate-1": "correct", "question-1": "correct", "question-2": "correct"}
    # From A the only known way home leads back through the door, as a solved puzzle costs no distance.
    assert arena.entered == ["H", "J", "B", "A", "gate-1", "B", "J", "H"]
    assert conductor.fetch_defaults == 0 and arena.observation["spent"]["distance"] == 18


def test_after_a_failed_puzzle_on_the_way_the_trolley_explores_on(monkeypatch):
    chat = replies('{"question-1": [1], "question-2": [1]}', '{"question-1": [4], "question-2": [2]}')
    monkeypatch.setattr(llm, "chat", chat)
    arena = round_a_door(QUESTIONS)
    conductor = play(arena, QUESTIONS, player=WrongPlayer())
    assert arena.observation["reason"] == "finished"
    assert arena.results == {"gate-1": "incorrect", "question-1": "correct", "question-2": "correct"}
    # The door stays locked, so no known way leads home from it: back into A and on by A's untried exit,
    # not back to the door.
    assert arena.entered == ["H", "J", "B", "A", "gate-1", "A", "J", "H"]
    assert conductor.fetch_defaults == 0 and arena.observation["spent"]["distance"] == 21


def test_a_full_trolley_walks_a_goal_exit_signed_junction_first_when_it_stands_there(monkeypatch):
    questions = {**QUESTIONS, "question-3": ("At which rate is the audio sampled?", "44.1 kHz", "v-4")}
    chat = replies('{"question-1": [1], "question-2": [1], "question-3": [2]}',  # in the hall
                   '{"question-1": [4], "question-2": [2], "question-3": [3]}')  # at J
    monkeypatch.setattr(llm, "chat", chat)
    arena = round_a_door(questions, in_a=["v-1", "v-2", "v-5", "v-6"])
    play(arena, questions)
    assert arena.results == {"question-1": "correct", "question-2": "correct", "question-3": "correct"}
    # Full in A, where the goal is A's exit to the junction, worth question-3. It is walked first, for
    # only its own length: home that way is 8, back through the door 9.
    assert arena.entered == ["H", "J", "B", "A", "J", "H", "C", "H"]
    assert arena.observation["spent"]["distance"] == 21


def test_a_full_trolley_goes_home_before_a_goal_exit_that_leads_into_a_room(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [3], "question-2": [2]}'))
    arena = Overture([("H", 1, "A", 1, 2), ("A", 2, "B", 1, 3), ("B", 2, "H", 2, 4)],
                     {"A": ("Signal Processing", ["v-1", "v-2", "v-5", "v-6", "v-7"]),
                      "B": ("Colour Displays", ["v-3"])}, QUESTIONS)
    play(arena, QUESTIONS)
    assert arena.results == {"question-1": "correct", "question-2": "correct"}
    # Full in A, where the goal is A's exit to B, signed Colour Displays. Home first, then back to B by
    # the goal: 13. Walked first, the goal would lead into B with no room for v-3, and the trolley would
    # have to come back for it: 17.
    assert arena.entered == ["H", "A", "H", "A", "B", "H"]
    assert arena.observation["spent"]["distance"] == 13


def test_after_a_failed_puzzle_costs_leave_out_the_exits_no_known_way_reaches():
    arena, store = round_a_door(QUESTIONS), SharedStore()
    store.observe(arena.observation, sent=None)
    walks = [{"action": "walk", "exit": number} for number in (1, 2, 2, 2)]  # to J, B, A, the door
    for action in [*walks, {"action": "answer", "to": "gate-1", "answer": [[1]]}]:  # a wrong grid
        store.observe(arena.step(action), sent=action)
    # Shut in with A: the hall's exit 2 is out of reach until A's exit 1 is walked.
    assert Improviser().costs(store, [("A", 1), ("H", 2)]) == {("A", 1): 6}


def test_an_untried_exit_signed_reading_hall_is_walked_if_shorter_than_the_known_way(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [3], "question-2": [2]}'))
    arena = Overture([("H", 1, "A", 1, 2), ("A", 2, "B", 1, 3), ("B", 2, "H", 2, 4)],
                     {"A": ("Signal Processing", ["v-1"]), "B": ("Colour Displays", ["v-3"])}, QUESTIONS)
    play(arena, QUESTIONS)
    assert arena.results == {"question-1": "correct", "question-2": "correct"}
    # Home from B by its exit signed Reading hall, 4 long. The known way, back through A, is 5.
    assert arena.entered == ["H", "A", "B", "H"] and arena.observation["spent"]["distance"] == 9


def test_with_take_titles_only_the_volumes_picked_by_title_are_fetched(monkeypatch):
    chat = replies('{"question-1": [2]}', '{"question-1": [2]}')
    monkeypatch.setattr(llm, "chat", chat)
    questions = {"question-1": QUESTIONS["question-1"]}
    titles = {"v-1": "Filter design", "v-2": "Sampling theory", "v-3": "Wavelets"}
    arena = Overture([("H", 1, "A", 1, 2)], {"A": ("Signal Processing", ["v-1", "v-2", "v-3"])},
                     questions, titles=titles)
    play(arena, questions, take="titles")
    assert arena.results == {"question-1": "correct"}
    assert arena.hall == ["v-1"] and arena.shelves["A"] == ["v-2", "v-3"]
    assert ("1. none of these titles\n2. Filter design\n3. Sampling theory\n4. Wavelets\n"
            in chat.prompts[1])


def test_a_question_fitted_to_the_wrong_room_in_view_is_found_beyond_the_junction(monkeypatch):
    # As on the practice Overture, where the rating fitted every question to a topic in view: here the
    # colour question gets the other question's topic. A, worth 2 for 3, comes before the junction,
    # worth 2 for 4.
    chat = replies('{"question-1": [3], "question-2": [3]}',  # in the hall
                   '{"question-1": [2], "question-2": [1]}',  # A's titles: none for question-2
                   '{"question-1": [4], "question-2": [2]}',  # at the junction: Colour Displays
                   '{"question-2": [2]}')  # B's titles, for the question not settled
    monkeypatch.setattr(llm, "chat", chat)
    arena = three_rooms({"v-1": "Filter design", "v-2": "Sampling theory", "v-3": "Colour displays"})
    play(arena, QUESTIONS, take="titles")
    assert arena.results == {"question-1": "correct", "question-2": "correct"}
    # A rejects question-2, which makes the junction worth a walk: v-1 goes home on the way there.
    assert arena.entered == ["H", "A", "H", "J", "B", "J", "H"]
    assert arena.observation["spent"]["distance"] == 24
    assert arena.hall == ["v-1", "v-3"] and arena.shelves["A"] == ["v-2"]
    assert "question-1: " not in chat.prompts[3]


def test_a_better_topic_coming_into_view_moves_a_question_already_settled(monkeypatch):
    # As question 4 of the practice Overture: rated to the best topic in view, settled by a title that
    # only resembles the one it needs, and Transcription and Chords shows only from inside that room.
    toolbox = ("Which tasks does the general transcription toolbox provide models for?",
               "chord recognition, beat tracking", "v-2")
    questions = {"question-4": toolbox}
    chat = replies('{"question-4": [2]}',  # in the hall: Music Datasets and Tools, the only topic
                   '{"question-4": [2]}',  # A's titles: the feature library
                   '{"question-4": [3, 2]}',  # in A: Transcription and Chords first
                   '{"question-4": [2]}')  # B's titles
    monkeypatch.setattr(llm, "chat", chat)
    rooms = {"A": ("Music Datasets and Tools", ["v-1"]), "B": ("Transcription and Chords", ["v-2"])}
    titles = {"v-1": "MIRFLEX: a feature library", "v-2": "Omnizart: a toolbox"}
    arena = Overture([("H", 1, "A", 1, 2), ("A", 2, "B", 1, 3)], rooms, questions, titles=titles)
    play(arena, questions, take="titles")
    assert arena.results == {"question-4": "correct"}
    assert arena.entered == ["H", "A", "B", "A", "H"]
    assert arena.hall == ["v-2"] and arena.shelves["A"] == ["v-1"]  # the feature library stays


def test_a_room_that_rejects_a_question_sends_it_to_the_next_topic_rated_to_it(monkeypatch):
    chat = replies('{"question-1": [3, 2]}',  # Signal Processing, then Colour Displays
                   '{"question-1": [1]}',  # none of A's titles
                   '{"question-1": [2]}')  # B's
    monkeypatch.setattr(llm, "chat", chat)
    questions = {"question-1": QUESTIONS["question-2"]}
    arena = Overture([("H", 1, "A", 1, 2), ("H", 2, "B", 1, 3)],
                     {"A": ("Signal Processing", ["v-1"]), "B": ("Colour Displays", ["v-3"])},
                     questions, titles={"v-1": "Filter design", "v-3": "Colour displays"})
    play(arena, questions, take="titles")
    assert arena.results == {"question-1": "correct"}
    assert arena.entered == ["H", "A", "H", "B", "H"] and arena.shelves["A"] == ["v-1"]


def test_a_question_no_rated_room_holds_goes_where_a_title_was_picked_for_it(monkeypatch):
    # As question 3 of the practice Overture: rated to Signal Processing, answered by a title in another
    # room. A rejects it, so no room is left for it, and B, any place not seen yet, is entered.
    lower_bound = ("Which lower bound can be computed in linear time?", "LB_Keogh", "v-5")
    questions = {"question-1": QUESTIONS["question-1"], "question-3": lower_bound}
    chat = replies('{"question-1": [3], "question-3": [3]}',
                   '{"question-1": [2], "question-3": [1]}',  # A
                   '{"question-3": [2, 5, 3, 4]}')  # B: the three best are kept
    monkeypatch.setattr(llm, "chat", chat)
    titles = {"v-1": "Filter design", "v-5": "Dynamic time warping", "v-6": "Edit distance",
              "v-7": "Levenshtein distance", "v-8": "Sequence alignment", "v-9": "Viterbi algorithm"}
    arena = Overture([("H", 1, "A", 1, 2), ("H", 2, "B", 1, 3)],
                     {"A": ("Signal Processing", ["v-1"]),
                      "B": ("Alignment", ["v-5", "v-6", "v-7", "v-8", "v-9"])},
                     questions, titles=titles)
    play(arena, questions, take="titles")
    assert arena.results == {"question-1": "correct", "question-3": "correct"}
    assert arena.entered == ["H", "A", "H", "B", "H"]
    assert sorted(arena.hall) == ["v-1", "v-5", "v-6", "v-8"] and arena.shelves["B"] == ["v-7", "v-9"]


def test_a_failed_rating_of_titles_keeps_the_whole_shelf(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [2]}', "Sorry, I can't tell."))
    questions = {"question-1": QUESTIONS["question-1"]}
    arena = Overture([("H", 1, "A", 1, 2)], {"A": ("Signal Processing", ["v-1", "v-2", "v-3"])},
                     questions, titles={"v-1": "Filter design", "v-2": "Sampling theory"})
    play(arena, questions, take="titles")
    assert arena.results == {"question-1": "correct"} and arena.hall == ["v-1", "v-2", "v-3"]


def test_a_question_nothing_was_found_for_is_skipped_without_asking_the_musicologist(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [2], "question-2": [1]}'))
    arena = Overture([("H", 1, "A", 1, 2)], {"A": ("Signal Processing", ["v-1"])}, QUESTIONS)
    conductor = play(arena, QUESTIONS)
    assert arena.results == {"question-1": "correct", "question-2": "skipped"}
    assert set(conductor.answerers["question"].asked) == {"question-1"}


def test_rate_keeps_only_the_numbers_of_options_listed(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [2, 3, "1", 0, true, 1], "question-2": 2}'))
    rated = Musicologist().rate({"question-1": "...", "question-2": "...", "question-3": "..."},
                                ["Sampling", "Signal Processing"], "the topics of the rooms in view")
    assert rated == {"question-1": [1, 0], "question-2": [], "question-3": []}


def test_after_a_failed_puzzle_the_room_beyond_it_is_sought_another_way(monkeypatch):
    # H -2- A, A's exit 2 locked on the way to B, A -20- C -2- B. No sign seen names a way round.
    chat = replies('{"question-1": [1]}', '{"question-1": [2]}')  # in the hall, then in A
    monkeypatch.setattr(llm, "chat", chat)
    questions = {"question-1": QUESTIONS["question-2"]}
    arena = Overture([("H", 1, "A", 1, 2), ("A", 2, "B", 1, 9), ("A", 3, "C", 1, 20),
                      ("C", 2, "B", 2, 2)],
                     {"A": ("Signal Processing", ["v-1"]), "B": ("Colour Displays", ["v-3"]),
                      "C": ("Sampling", ["v-4"])},
                     questions, doors={("A", 2): "gate-1"})
    conductor = play(arena, questions, player=WrongPlayer())
    assert arena.results == {"gate-1": "incorrect", "question-1": "correct"}
    # Once the door stays shut, every place not seen yet is worth looking at: C, whose exit 2 is signed
    # Colour Displays.
    assert arena.entered == ["H", "A", "gate-1", "A", "C", "B", "C", "A", "H"]
    assert conductor.fetch_defaults == 0 and arena.observation["spent"]["distance"] == 66
    assert len(chat.prompts) == 2
