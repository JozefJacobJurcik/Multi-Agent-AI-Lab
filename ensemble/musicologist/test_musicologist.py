from types import SimpleNamespace

import llm
from core.conductor import Conductor
from core.test_conductor import ANSWER_1972, DESK, QUESTION, READ, SPENT, FakeArena, last
from musicologist.baselines import PromptMusicologist
from musicologist.musicologist import Musicologist

READ_V1 = '{"query": "read", "volume": "v-1", "section": 1}'
SAYS_1972 = '{"action": "answer", "answer": "1972", "supporting": ["v-1"]}'
SEARCH_SECOND_RIVERS = '{"tool": "bm25_search", "query": "When did Second Rivers come out?"}'
BROWSE = {"query": "browse",
          "reply": {"volumes": [{"index": 1, "id": "v-2", "title": "Chroma feature", "characters": 900},
                                {"index": 2, "id": "v-1", "title": "Second Rivers", "characters": 31}]},
          "charged": 0, "spent": {"steps": 0, "distance": 0, "characters": 0}}


def replies(*texts: str):
    """A stand-in for llm.chat that gives these replies in turn and keeps the prompts it was sent."""
    queue = list(texts)

    def chat(messages, **options):
        chat.prompts.append(messages[-1]["content"])
        choice = SimpleNamespace(message=SimpleNamespace(content=queue.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], usage=None)

    chat.prompts = []
    return chat


def test_the_model_finds_the_volume_with_bm25_search_then_reads_and_answers(monkeypatch):
    chat = replies(SEARCH_SECOND_RIVERS, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    # bm25_search runs in code: the arena sees only the browse, the read and the answer
    assert arena.sent == [{"query": "browse"}, {"query": "read", "volume": "v-1", "section": 1},
                          ANSWER_1972]
    assert '"received": ["v-1"]' in chat.prompts[1]


def test_prompt_baseline_reads_what_the_model_asks_for_then_sends_its_answer(monkeypatch):
    monkeypatch.setattr(llm, "chat", replies(READ_V1, SAYS_1972))
    arena = FakeArena(DESK, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=PromptMusicologist()).play()
    assert arena.sent == [{"query": "read", "volume": "v-1", "section": 1}, ANSWER_1972]


def test_after_its_limit_of_calls_the_model_is_told_to_answer_now(monkeypatch):
    chat = replies(*[READ_V1] * 10, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, *[READ] * 10, last("question-1", "correct"))
    Conductor(arena, musicologist=PromptMusicologist()).play()
    assert arena.sent[-1] == ANSWER_1972 and len(arena.sent) == 11
    assert "Answer now" in chat.prompts[10] and "Answer now" not in chat.prompts[9]


def test_a_doubted_answer_comes_back_with_the_reason_and_what_was_read(monkeypatch):
    says_1973 = '{"action": "answer", "answer": "1973", "supporting": ["v-1"]}'
    chat = replies(READ_V1, says_1973, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=PromptMusicologist()).play()
    assert arena.sent == [{"query": "read", "volume": "v-1", "section": 1}, ANSWER_1972]
    assert "not in the text of the supporting volumes: 1973" in chat.prompts[2]
    assert "Second Rivers came out in 1972." in chat.prompts[2]


def test_once_its_budget_of_characters_is_read_the_model_is_told_to_answer_now(monkeypatch):
    long_read = {**READ, "charged": 12_000}
    chat = replies(READ_V1, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, long_read, long_read, last("question-1", "correct"))
    Conductor(arena, musicologist=PromptMusicologist()).play()
    assert arena.sent[-1] == ANSWER_1972 and len(arena.sent) == 3
    assert "Answer now" in chat.prompts[2] and "Answer now" not in chat.prompts[1]


def test_the_musicologist_is_told_to_answer_now_once_its_budget_of_characters_is_read(monkeypatch):
    long_read = {**READ, "charged": 12_000}
    read_v1_2 = '{"query": "read", "volume": "v-1", "section": 2}'
    chat = replies(READ_V1, read_v1_2, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, long_read, long_read, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert arena.sent[-1] == ANSWER_1972 and len(arena.sent) == 4
    assert "Answer now" in chat.prompts[2] and "Answer now" not in chat.prompts[1]


def test_the_musicologist_is_told_to_answer_now_after_its_limit_of_calls(monkeypatch):
    # bm25_search is free, so only the limit of calls stops a model that searches forever
    chat = replies(*[SEARCH_SECOND_RIVERS] * 19, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert arena.sent[-1] == ANSWER_1972
    assert "Answer now" in chat.prompts[20] and "Answer now" not in chat.prompts[19]


def test_a_doubted_answer_comes_back_to_the_musicologist_with_the_reason_and_what_was_read(monkeypatch):
    says_1973 = '{"action": "answer", "answer": "1973", "supporting": ["v-1"]}'
    chat = replies(READ_V1, says_1973, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    # the second ask goes on where the first stopped: no second browse, nothing read twice
    assert arena.sent == [{"query": "browse"}, {"query": "read", "volume": "v-1", "section": 1},
                          ANSWER_1972]
    assert "not in the text of the supporting volumes: 1973" in chat.prompts[2]
    assert "Second Rivers came out in 1972." in chat.prompts[2]


def test_for_a_new_question_the_musicologist_sees_what_it_has_already_read(monkeypatch):
    second = {"id": "question-2", "text": "In which year did Second Rivers come out?", "attempts_remaining": 1}
    desk = {**DESK, "setlist": [QUESTION, second]}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, SAYS_1972, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(desk, BROWSE, READ, after_first, last("question-2", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    # read once for the first question, then answered from it for the second: no second read
    assert [sent.get("query") for sent in arena.sent] == ["browse", "read", None, None]
    assert "Second Rivers came out in 1972." in chat.prompts[2]


def test_a_repeated_step_is_not_sent_again_and_the_model_is_told_so(monkeypatch):
    chat = replies(READ_V1, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    # the second read would be charged again: the arena sees it once
    assert arena.sent == [{"query": "browse"}, {"query": "read", "volume": "v-1", "section": 1},
                          ANSWER_1972]
    assert "You did this before" in chat.prompts[2]


def test_when_volumes_reach_the_reading_hall_the_musicologist_sees_their_titles(monkeypatch):
    # in the Overture the trolley brings volumes to the reading hall during the run
    second = {"id": "question-2", "text": "Who wrote Moon Songs?", "attempts_remaining": 1}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "reading_hall": {"volumes": ["v-1", "v-3"]}, "spent": SPENT, "done": False}
    browse_again = {**BROWSE, "reply": {"volumes": BROWSE["reply"]["volumes"]
                                        + [{"index": 3, "id": "v-3", "title": "Moon Songs", "characters": 40}]}}
    chat = replies(READ_V1, SAYS_1972, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, READ, after_first, browse_again,
                      last("question-2", "wrong"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert [sent.get("query") for sent in arena.sent] == ["browse", "read", None, "browse", None]
    assert "v-3: Moon Songs" in chat.prompts[2]


def test_a_search_that_finds_no_title_tells_the_model_to_choose_from_the_titles_itself(monkeypatch):
    search_nothing = '{"tool": "bm25_search", "query": "artist album genre"}'
    chat = replies(search_nothing, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert "No title shares these words" in chat.prompts[1]


def test_after_new_volumes_reach_the_reading_hall_a_search_runs_again(monkeypatch):
    search_moon = '{"tool": "bm25_search", "query": "Moon Songs"}'
    second = {"id": "question-2", "text": "Who wrote Moon Songs?", "attempts_remaining": 1}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "reading_hall": {"volumes": ["v-1", "v-3"]}, "spent": SPENT, "done": False}
    browse_again = {**BROWSE, "reply": {"volumes": BROWSE["reply"]["volumes"]
                                        + [{"index": 3, "id": "v-3", "title": "Moon Songs", "characters": 40}]}}
    chat = replies(search_moon, READ_V1, SAYS_1972, search_moon, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, READ, after_first, browse_again,
                      last("question-2", "wrong"))
    Conductor(arena, musicologist=Musicologist()).play()
    # the same search as before, but now a title fits: it is run again, not answered from memory
    assert '"received": ["v-3"]' in chat.prompts[4]
