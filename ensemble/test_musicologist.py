from types import SimpleNamespace

import llm
from conductor import Conductor
from musicologist import Musicologist, PromptMusicologist
from test_conductor import ANSWER_1972, DESK, READ, FakeArena, last

READ_V1 = '{"query": "read", "volume": "v-1", "section": 1}'
SAYS_1972 = '{"action": "answer", "answer": "1972", "supporting": ["v-1"]}'


def replies(*texts: str):
    """A stand-in for llm.chat that gives these replies in turn and keeps the prompts it was sent."""
    queue = list(texts)

    def chat(messages, **options):
        chat.prompts.append(messages[-1]["content"])
        choice = SimpleNamespace(message=SimpleNamespace(content=queue.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], usage=None)

    chat.prompts = []
    return chat


def test_every_question_gets_an_answer_instead_of_a_skip():
    arena = FakeArena(DESK, last("question-1", "wrong"))
    Conductor(arena, musicologist=Musicologist()).play()
    sent = arena.sent[-1]
    assert sent["action"] == "answer" and sent["to"] == "question-1"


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
