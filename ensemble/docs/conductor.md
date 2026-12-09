# Conductor: interface

How the Conductor plays a run, and what it needs from each specialist. Design: M1 §2.2. Terms as in [CONTEXT.md](../CONTEXT.md). Code: `core/conductor.py`, `core/checks.py`, `core/specialists.py`. Tests: `core/test_conductor.py`, `core/test_checks.py`, `evaluation/test_overture.py`.

## A run

`main.py` plays the self-test itself and hands the base quests and the Overture to the Conductor.

| Quest | Each turn, the Conductor |
|---|---|
| N | asks the Improviser for its next action |
| R, G | takes the first open item, asks the Musicologist (a question) or the Player (a puzzle) for a proposal, then answers or skips |
| O | at a locked door with its puzzle open, asks the Player. Otherwise, while something is left to fetch or explore, asks the Improviser to `fetch`. Then answers the questions as in R, and skips those no volume was found for |

### The Overture

Each turn, in this order (M1 §2.2):

1. At a locked door whose puzzle is open, the Player answers it, as in G. Solved, the trolley goes through in the same step. A door locks its corridor from one side only. Paths may lead through a door not opened yet, as its puzzle costs no distance. A failed or skipped puzzle leaves its door locked for the rest of the run and is not posed again, and no path leads through that door after it.
2. **Picks**, with `take="titles"`: the first time the trolley stands in a room while some question is not settled, the Musicologist's `rate` matches those questions to the titles there, from a free `browse`. The first option, "none of these titles", rejects the room for a question. Logged as `picked {...} in <room>`.
3. **Rating**: when new topics come into view, on the signs and of the rooms seen, the Musicologist's `rate` matches every open question to them. The first option, "a room not in view yet", is for a question no topic shown clearly fits. A question keeps up to three topics (`MOST`), best first. Its room is the first of them that has not rejected it, else a room where a title was picked for it, else none. Logged as `ranked {...}`.
4. **Goal**: the untried exit with the most worth per distance, the distances from `Improviser.costs`, which leaves out the exits no known way reaches. An exit is worth the number of questions whose room its sign names, a junction the number of questions not settled. With neither, while a question is not settled, any place not seen yet is worth 1, so that the room beyond a door whose puzzle failed is sought another way. The goal is kept until it is walked. Logged as `goal`, with its worth and distance.
5. **Left to fetch**: in each room seen, what the questions whose room it is need: with `take="rooms"` every volume there, with `take="titles"` (the default) the volumes picked there for them.
6. While there is a goal, something left to fetch or the trolley is away from the hall, the Improviser's `fetch` moves the trolley. Then the questions are answered one by one, as in R. A question that is not settled is skipped without asking the Musicologist: no volume was found for it, and searching would only spend tokens. The run is never ended: an `end` would forfeit every open question.

A question is **settled** once the trolley has entered its room and, with `take="titles"`, rated the titles there. A rating that gives no option to any question has failed, as `rate` gives the same when it cannot read the reply: the topics keep their last ranking, and a room keeps its whole shelf.

`evaluation/measure_overture.py` plays the practice Overture with both takes and gives each run's score.

## Your specialist

Write a class with your role's method from `core/specialists.py`; no base class is needed. Hand an instance to the Conductor in `main.py`:

```python
Conductor(arena, improviser=Improviser(), musicologist=Musicologist(), player=Player()).play()
```

| Role | Method | Returns |
|---|---|---|
| Improviser | `next_action(store, feedback)` | a `walk`, `take` or `end` action as in README §4, or `None` |
| Improviser | `fetch(store, left, goal, feedback)` | the Overture: a `walk` or `take` towards the `goal` exit, else bringing `left` (volume ids by room) to the reading hall. A full trolley walks the goal exit first when it stands there and the exit is signed Junction. With no known way to a place, as after a failed puzzle, towards the cheapest untried exit (rule 3). `None` after a refusal |
| Improviser | `costs(store, exits)` | the Overture: for each exit `(place, exit)` a known way reaches, the distance from the trolley through it |
| Musicologist | `propose(item, store, query, feedback)` | a `Proposal` with the answer and its `supporting` volumes, or `None` |
| Musicologist | `rate(questions, options, what)` | the Overture: for each question id, the positions in `options` that may hold its answer, best first |
| Player | `propose(item, store, query, feedback)` | a `Proposal` with the grid as `answer` and `supporting=[]`, or `None` to skip |

- `item` is the setlist entry in full, with its `text`.
- Never use the arena yourself. `query("read", volume="v-4326", section=3)` sends a query, files the reply in the store and returns it. Look in the store first: every `examine` and `read` is charged again.
- `feedback` is `None` on the first ask. If what you return fails a check, you are asked once more, with the reason. In the Night Round and the Overture the Improviser is also asked once after the arena refuses its action, with the arena's reason (`the arena refused the last action: no_exit`).
- Return `None` when you have nothing to offer. If your method raises, its traceback goes into the team log and the Conductor falls back.
- `store.last_action` is the action actually sent last: after a default, the Conductor's, not yours.
- During long work, file your best answer so far with `store.propose(item["id"], proposal)`. If you then fail, the Conductor sends it.
- Call the model only through `llm.chat`, which counts the tokens.

## Checks and defaults

| When | The Conductor |
|---|---|
| the arena would refuse the action (`checks.refusal`, README §8, and in the Overture a puzzle answered away from its door, `not_at_door`) | asks once more, with the reason |
| an answer to a question has more than twelve words, no supporting volume, a supporting volume nothing was read of, or a part (split at `", "`) that is not in the supporting volumes' text (`checks.doubt`) | asks once more, with the reason |
| the second proposal fails too, or the specialist returns `None`, raises or is missing | sends the last proposal in the store if it is well-formed, else skips |
| the Improviser's second action fails too, or it returns `None`, raises or is missing | walks the nearest exit. After three of these in a row, ends the run. In the Overture, after three in all, stops fetching and answers the questions |
| the arena refuses an answer that passed the checks | does not try it again: skips that item |
| the arena refuses the Improviser's action | asks it once more, with the arena's reason; if the arena refuses that action too, walks the nearest exit |

The Conductor checks only a grid's form. The Player's solvers keep to the puzzle's rule, and a grid from the model, the Player's fallback, is checked for nothing more. A model call is stopped after 240 seconds and retried once (`llm/`), so one call stays below the arena's ten minutes of silence. In graded runs each model call counts as hearing from the team; in practice runs only messages to the arena do, so a turn with several calls may need `--silence` (README §2).

## The decision log

One line per action in `traces/team-<ticket>.log`, from the logger `conductor`:

```
decision {"by": "Musicologist", "why": "passed the checks", "action": {…}, "outcome": {…}, "tokens": 1840, "spent": {"steps": 1, "distance": 0, "characters": 612}}
```

`by` is the part that decided, and `why` is the check's result or the reason for a default. `tokens` and `spent` count everything since the previous action, so they include the model calls and queries that led to this one.

## Testing without the arena

`core/test_conductor.py` plays scripted runs against a `FakeArena`: it hands out the arena's messages in order and records what was sent. Test your specialist the same way.
