from types import SimpleNamespace

import llm
from core.conductor import Conductor
from core.test_conductor import ANSWER_1972, DESK, QUESTION, READ, SPENT, FakeArena, last
from musicologist.baselines import PromptMusicologist
from musicologist.measure import Only, score
from musicologist.musicologist import ANSWER_NOW, Musicologist

READ_V1 = '{"query": "read", "volume": "v-1", "section": 1}'
SAYS_1972 = '{"action": "answer", "answer": "1972", "supporting": ["v-1"]}'
SEARCH_SECOND_RIVERS = '{"tool": "bm25_search", "query": "When did Second Rivers come out?"}'
BROWSE = {"query": "browse",
          "reply": {"volumes": [{"index": 1, "id": "v-2", "title": "Chroma feature", "characters": 900},
                                {"index": 2, "id": "v-1", "title": "Second Rivers", "characters": 31}]},
          "charged": 0, "spent": {"steps": 0, "distance": 0, "characters": 0}}
EXAMINE = {"query": "examine",
           "reply": {"id": "v-1", "title": "Second Rivers", "abstract": "An album.",
                     "sections": [{"n": 1, "heading": "Release", "characters": 31},
                                  {"n": 2, "heading": "Reception", "characters": 400}]},
           "charged": 9, "spent": {"steps": 0, "distance": 0, "characters": 9}}


def replies(*texts: str):
    """A stand-in for llm.chat that gives these replies in turn and keeps the prompts it was sent."""
    queue = list(texts)

    def chat(messages, **options):
        chat.prompts.append(messages[-1]["content"])
        choice = SimpleNamespace(message=SimpleNamespace(content=queue.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], usage=None)

    chat.prompts = []
    return chat


def test_without_memory_a_new_question_does_not_see_what_was_already_read(monkeypatch):
    second = {"id": "question-2", "text": "In which year did Second Rivers come out?", "attempts_remaining": 1}
    desk = {**DESK, "setlist": [QUESTION, second]}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, SAYS_1972, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(desk, BROWSE, READ, after_first, last("question-2", "correct"))
    Conductor(arena, musicologist=Musicologist(memory=False)).play()
    assert "Second Rivers came out in 1972." not in chat.prompts[2]


def test_the_model_finds_the_volume_with_bm25_search_then_reads_and_answers(monkeypatch):
    chat = replies(SEARCH_SECOND_RIVERS, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search",))).play()
    # bm25_search runs in code: the arena sees only the browse, the read and the answer
    assert arena.sent == [{"query": "browse"}, {"query": "read", "volume": "v-1", "section": 1},
                          ANSWER_1972]
    assert '"received": ["v-1"]' in chat.prompts[1]


def test_without_search_the_model_is_not_offered_bm25_search(monkeypatch):
    chat = replies(READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=())).play()
    assert "bm25_search" not in chat.prompts[0]


def test_find_in_toc_gives_the_sections_of_an_examined_volume_whose_headings_fit(monkeypatch):
    examine = '{"query": "examine", "volume": "v-1"}'
    find = '{"tool": "find_in_toc", "volume": "v-1", "query": "release date"}'
    chat = replies(examine, find, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("find_in_toc",))).play()
    assert "find_in_toc" in chat.prompts[0]
    assert '"received": [1]' in chat.prompts[2]


def test_find_years_gives_the_years_in_a_section_already_read(monkeypatch):
    find = '{"tool": "find_years", "volume": "v-1", "section": 1}'
    chat = replies(READ_V1, find, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("find_years",))).play()
    assert "find_years" in chat.prompts[0]
    assert '"received": ["1972"]' in chat.prompts[2]


def test_the_model_sees_only_the_reply_of_a_query_not_what_was_charged(monkeypatch):
    chat = replies(READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert "Second Rivers came out in 1972." in chat.prompts[1]
    assert '"charged"' not in chat.prompts[1] and '"spent"' not in chat.prompts[1]


def test_without_titles_in_the_prompt_the_model_can_ask_for_all_of_them(monkeypatch):
    chat = replies('{"tool": "all_titles"}', READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("all_titles",), titles=False)).play()
    assert "Chroma feature" not in chat.prompts[0]
    assert "v-2: Chroma feature" in chat.prompts[1]


def test_a_search_that_finds_no_title_is_tried_again_with_other_words_for_it(monkeypatch):
    chat = replies('{"tool": "bm25_search", "query": "debut record"}', "second rivers album",
                   READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search",), expand=True)).play()
    assert "debut record" in chat.prompts[1]  # one short call for other words
    assert '"received": ["v-1"]' in chat.prompts[2]


def test_with_thoughts_the_model_writes_one_before_each_step_and_sees_it_again(monkeypatch):
    chat = replies("I need the year it came out.\n" + READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(think=True)).play()
    assert "one short sentence" in chat.prompts[0]
    assert '"thought": "I need the year it came out."' in chat.prompts[1]


def test_after_a_search_that_finds_no_title_every_title_is_shown_for_one_step_only(monkeypatch):
    chat = replies('{"tool": "bm25_search", "query": "octaves"}', READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search", "all_titles"), titles=False)).play()
    assert "v-2: Chroma feature" not in chat.prompts[0]
    assert "v-2: Chroma feature" in chat.prompts[1]  # the step after the empty search
    assert "v-2: Chroma feature" not in chat.prompts[2]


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
    chat = replies(*[SEARCH_SECOND_RIVERS] * 9, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert arena.sent[-1] == ANSWER_1972
    assert "Answer now" in chat.prompts[10] and "Answer now" not in chat.prompts[9]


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


def test_a_section_longer_than_the_memory_holds_is_not_shown_again(monkeypatch):
    # it would go with every model call of the next question
    second = {"id": "question-2", "text": "In which year did Second Rivers come out?", "attempts_remaining": 1}
    long_read = {**READ, "reply": {**READ["reply"], "text": "Second Rivers came out in 1972. " + "x" * 6000}}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, SAYS_1972, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, long_read, after_first,
                      last("question-2", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert "Second Rivers came out in 1972." not in chat.prompts[2]


def test_with_passages_a_new_question_sees_only_the_five_sentences_that_fit_it(monkeypatch):
    second = {"id": "question-2", "text": "In which year did Second Rivers come out?", "attempts_remaining": 1}
    text = "The band toured Europe. " * 5 + "Second Rivers came out in 1972. " + "It sold well. " * 4
    read = {**READ, "reply": {**READ["reply"], "text": text}}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, SAYS_1972, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, read, after_first,
                      last("question-2", "correct"))
    Conductor(arena, musicologist=Musicologist(passages=True)).play()
    assert "Second Rivers came out in 1972." in chat.prompts[2]
    assert "The band toured Europe." not in chat.prompts[2]


def test_with_pick_the_model_chooses_which_sections_already_read_a_new_question_sees(monkeypatch):
    # it sees a short line per section; only the sections it picks go into the run
    second = {"id": "question-2", "text": "Where was Second Rivers recorded?", "attempts_remaining": 1}
    read_v1_2 = '{"query": "read", "volume": "v-1", "section": 2}'
    oslo = {**READ, "reply": {"volume": "v-1", "section": 2, "text": "It was recorded in Oslo. Then mixed."}}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, read_v1_2, SAYS_1972, '{"sections": [2]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, READ, oslo, after_first,
                      last("question-2", "correct"))
    Conductor(arena, musicologist=Musicologist(pick=True)).play()
    assert "1. v-1, section 1: Second Rivers came out in 1972." in chat.prompts[3]
    assert "Then mixed." not in chat.prompts[3]
    assert "It was recorded in Oslo. Then mixed." in chat.prompts[4]
    assert "came out in 1972" not in chat.prompts[4]


def test_a_repeated_step_is_not_sent_again_and_the_model_is_told_so(monkeypatch):
    chat = replies(READ_V1, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    # the second read would be charged again: the arena sees it once
    assert arena.sent == [{"query": "browse"}, {"query": "read", "volume": "v-1", "section": 1},
                          ANSWER_1972]
    assert "You did this before" in chat.prompts[2]


def test_a_repeated_step_does_not_show_its_result_a_second_time(monkeypatch):
    # the result is already in the run so far; showing it again makes the prompt grow with each repeat
    chat = replies(READ_V1, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert chat.prompts[2].count("Second Rivers came out in 1972.") == 1


def test_a_step_repeated_from_an_earlier_question_shows_its_result(monkeypatch):
    # the earlier question's run is not in this prompt, so the result is not above
    second = {"id": "question-2", "text": "Who wrote Moon Songs?", "attempts_remaining": 1}
    after_first = {"outcome": {"answer": {"to": "question-1", "result": "correct"}}, "setlist": [second],
                   "spent": SPENT, "done": False}
    chat = replies(READ_V1, SAYS_1972, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena({**DESK, "setlist": [QUESTION, second]}, BROWSE, READ, after_first,
                      last("question-2", "wrong"))
    Conductor(arena, musicologist=Musicologist(memory=False)).play()
    assert "Second Rivers came out in 1972." in chat.prompts[3]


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


def test_a_search_that_finds_no_title_tells_the_model_so(monkeypatch):
    search_nothing = '{"tool": "bm25_search", "query": "artist album genre"}'
    chat = replies(search_nothing, READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search",))).play()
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
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search",))).play()
    # the same search as before, but now a title fits: it is run again, not answered from memory
    assert '"received": ["v-3"]' in chat.prompts[4]


def test_the_score_is_computed_as_in_the_scoring_document():
    # the example of scoring.pdf §2: floor 5,660, 9,000 characters read, 12,000 tokens,
    # three questions right with full support credit
    right = {"kind": "question", "state": "correct", "supporting_credit": 1.0}
    end = {"summary": {"items": [right, right, right]}, "spent": {"characters": 9000}}
    scoring = {"weights": {"characters_per_1000": 0.02, "tokens_per_1000": 0.05},
               "floors": {"R": {"1": {"3": 5660}}}}
    assert score(end, 12000, scoring, instance=1) == 5.33


def test_only_the_chosen_questions_are_played_the_others_are_skipped_without_a_model_call(monkeypatch):
    chat = replies(READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, last("question-1", "skipped"))
    Conductor(arena, musicologist=Only(Musicologist(), {"question-2"})).play()
    assert arena.sent == [{"action": "skip", "to": "question-1"}] and chat.prompts == []


def test_with_stopwords_a_search_ignores_words_like_the(monkeypatch):
    # every title with "the" would match; long texts hold such words more often
    browse = {**BROWSE, "reply": {"volumes": [{"index": 1, "id": "v-2", "title": "The Band", "characters": 9},
                                              {"index": 2, "id": "v-1", "title": "Rivers", "characters": 31}]}}
    chat = replies('{"tool": "bm25_search", "query": "the rivers"}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("bm25_search",), stopwords=True)).play()
    assert '"received": ["v-1"]' in chat.prompts[1]


def test_a_query_sent_as_a_tool_is_not_dropped_silently_the_model_is_told_the_right_form(monkeypatch):
    # in round 3 the model sent {"tool": "examine", ...} twenty times and never heard back
    chat = replies('{"tool": "examine", "volume": "v-1"}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert "examine is not a tool; send" in chat.prompts[1]
    assert '\\"query\\": \\"examine\\"' in chat.prompts[1]


def test_with_titles_once_the_titles_are_in_the_first_prompt_of_a_question_only(monkeypatch):
    # the history goes with every call; the titles would be charged again each time
    chat = replies(READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("all_titles",), titles=False, once=True)).play()
    assert "v-2: Chroma feature" in chat.prompts[0]
    assert "v-2: Chroma feature" not in chat.prompts[1]


def test_with_last_thought_only_the_newest_thought_goes_with_the_next_call(monkeypatch):
    # each thought kept would be charged again with every later call
    chat = replies("I need the year it came out.\n" + READ_V1,
                   "Maybe the second section says more.\n" + '{"query": "read", "volume": "v-1", "section": 2}',
                   SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(think=True, last_thought=True)).play()
    assert "I need the year it came out." not in chat.prompts[2]
    assert "Maybe the second section says more." in chat.prompts[2]



def test_a_reply_that_says_it_cannot_find_the_answer_is_asked_again_for_a_guess(monkeypatch):
    # round 7: five answers like "I cannot find this information" were sent, each sure to score 0
    chat = replies('{"action": "answer", "answer": "I cannot find this information.", "supporting": ["v-1"]}',
                   SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist()).play()
    assert "is no answer" in chat.prompts[1] and arena.sent[-1] == ANSWER_1972


def test_with_titles_until_read_the_titles_go_once_a_section_has_been_read(monkeypatch):
    # the titles were 35 % of each prompt; once a volume is read they rarely help
    chat = replies(READ_V1, SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(tools=("all_titles",), titles=False, until_read=True)).play()
    assert "v-2: Chroma feature" in chat.prompts[0]
    assert "v-2: Chroma feature" not in chat.prompts[1]


def test_the_rules_ask_for_as_few_words_as_possible(monkeypatch):
    # round 11: "4.9% in ROC-AUC and AP" was wrong where "4.9%" was right
    chat = replies(SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    Conductor(FakeArena(DESK, BROWSE, last("question-1", "correct")), musicologist=Musicologist()).play()
    assert "as few words as possible (a number, a name)" in chat.prompts[0]


def test_with_a_token_cap_the_model_must_answer_once_the_question_has_used_it(monkeypatch):
    # rounds 9 to 12: 44 of 59 wrong answers had used more than 15,000 tokens; one wrong question ate 40 %
    chat = replies(READ_V1, SAYS_1972)

    def counted(messages, **options):
        llm.tokens += 60
        return chat(messages, **options)

    monkeypatch.setattr(llm, "chat", counted)
    arena = FakeArena(DESK, BROWSE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=Musicologist(cap=50)).play()
    assert ANSWER_NOW not in chat.prompts[0] and ANSWER_NOW in chat.prompts[1]
