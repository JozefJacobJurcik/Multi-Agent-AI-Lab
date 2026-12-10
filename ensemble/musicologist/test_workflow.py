import llm
from core.conductor import Conductor
from core.test_conductor import ANSWER_1972, DESK, READ, last, FakeArena
from musicologist.test_musicologist import BROWSE, EXAMINE, SAYS_1972, replies
from musicologist.workflow import WorkflowMusicologist


def test_code_finds_and_reads_the_section_and_the_model_answers_in_one_call(monkeypatch):
    chat = replies(SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert arena.sent == [{"query": "browse"}, {"query": "examine", "volume": "v-1"},
                          {"query": "read", "volume": "v-1", "section": 1}, ANSWER_1972]
    assert len(chat.prompts) == 1
    assert "Second Rivers came out in 1972." in chat.prompts[0]


def test_if_the_first_volume_does_not_answer_the_next_one_is_read_and_only_then_guessed(monkeypatch):
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-1", "title": "Second Rivers and other albums", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": null}', '{"volumes": ["v-1"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert len(chat.prompts) == 3
    assert '{"answer": null}' in chat.prompts[0] and "best guess" in chat.prompts[2]
    assert "Recorded on tour." in chat.prompts[2] and "came out in 1972" in chat.prompts[2]


def test_a_reply_that_says_it_found_nothing_is_asked_again_for_a_guess(monkeypatch):
    # in round 3, 13 of 16 last replies said "not found" although the prompt asked for a guess
    # the model picks no other volume, so the one read is the last
    chat = replies('{"answer": null}', '{"volumes": []}',
                   '{"answer": "not found in provided text", "supporting": ["v-1"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert arena.sent[-1] == ANSWER_1972
    assert "not found in provided text" in chat.prompts[3]


def test_a_reply_that_says_it_found_nothing_before_the_last_volume_reads_the_next_one(monkeypatch):
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-1", "title": "Second Rivers and other albums", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": "not mentioned in the provided text"}', '{"volumes": ["v-1"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert arena.sent[-1] == ANSWER_1972 and len(chat.prompts) == 3


def test_if_the_first_volume_does_not_answer_the_model_picks_the_next_from_all_titles(monkeypatch):
    # BM25 often finds a volume, only the wrong one; a title may use other words than the question
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-9", "title": "Tour diary", "characters": 40},
        {"index": 3, "id": "v-1", "title": "Discography", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": null}', '{"volumes": ["v-1"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert {"query": "examine", "volume": "v-1"} in arena.sent and arena.sent[-1] == ANSWER_1972
    assert "v-1: Discography" in chat.prompts[1] and "best guess" in chat.prompts[2]


def test_an_apology_is_no_answer_and_is_asked_again_for_a_guess(monkeypatch):
    # round 7, question 2/5: "I am sorry, ... do not contain this information." went out as the answer
    chat = replies('{"answer": null}', '{"volumes": []}',
                   '{"answer": "I am sorry, but the provided sections do not contain this information."}',
                   SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert arena.sent[-1] == ANSWER_1972 and "is no answer" in chat.prompts[3]


def test_if_the_model_picks_no_new_volume_the_next_bm25_hit_is_read(monkeypatch):
    # round 7, question 2/5: the model named only the volume already read, so no second one was read
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-1", "title": "Second Rivers and other albums", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": null}', '{"volumes": ["v-2"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert {"query": "examine", "volume": "v-1"} in arena.sent and arena.sent[-1] == ANSWER_1972


def test_the_volumes_already_read_are_left_out_of_the_titles_the_model_picks_from(monkeypatch):
    # told "none of these: v-2", the model named v-2 again; a negation is easily overread
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-1", "title": "Discography", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": null}', '{"volumes": ["v-1"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist()).play()
    assert "v-1: Discography" in chat.prompts[1] and "v-2" not in chat.prompts[1]


def test_with_checks_a_year_question_and_one_year_in_the_section_is_answered_by_code(monkeypatch):
    # M1: the workflow calls the model only when the checks in code are unclear
    chat = replies()
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(checks=True)).play()
    assert arena.sent[-1] == ANSWER_1972 and chat.prompts == []


def test_with_second_a_volume_that_does_not_answer_gets_a_second_section_read_first(monkeypatch):
    # the workflow read one section per volume; the answer may be in another section of the same one
    first = {"query": "read", "reply": {"volume": "v-1", "section": 1, "text": "Recorded on tour."},
             "charged": 17, "spent": READ["spent"]}
    second = {"query": "read", "reply": {"volume": "v-1", "section": 2, "text": "Second Rivers came out in 1972."},
              "charged": 31, "spent": READ["spent"]}
    chat = replies('{"answer": null}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, first, second, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(second=True)).play()
    assert {"query": "read", "volume": "v-1", "section": 2} in arena.sent and arena.sent[-1] == ANSWER_1972


def test_with_sections_the_model_picks_the_section_when_no_heading_shares_a_word(monkeypatch):
    # round 9: 13 of 15 sections the workflow read were section 1, as BM25 found no heading
    reception = {"query": "read", "charged": 31, "spent": READ["spent"],
                 "reply": {"volume": "v-1", "section": 2, "text": "Second Rivers came out in 1972."}}
    chat = replies('{"section": 2}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, reception, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(sections=True)).play()
    assert {"query": "read", "volume": "v-1", "section": 2} in arena.sent and arena.sent[-1] == ANSWER_1972
    assert "2: Reception" in chat.prompts[0]


def test_insufficient_information_is_no_answer_either():
    # round 9: "Insufficient information" went out as an answer
    from musicologist.musicologist import NOTHING
    assert NOTHING.search("Insufficient information")


def test_with_more_candidates_a_fourth_volume_is_read_before_the_guess(monkeypatch):
    # round 15: after three volumes the workflow skipped 4 of 24 questions, at 3k to 6k tokens each
    def examine(id):
        return {**EXAMINE, "reply": {**EXAMINE["reply"], "id": id}}

    def read(id):
        return {"query": "read", "reply": {"volume": id, "section": 1, "text": "Recorded on tour."},
                "charged": 17, "spent": READ["spent"]}

    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-8", "title": "Tour diary", "characters": 17},
        {"index": 3, "id": "v-9", "title": "Studio notes", "characters": 17},
        {"index": 4, "id": "v-1", "title": "Discography", "characters": 31}]}}
    chat = replies('{"answer": null}', '{"volumes": ["v-8", "v-9", "v-1"]}', '{"answer": null}',
                   '{"answer": null}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine("v-2"), read("v-2"), examine("v-8"), read("v-8"),
                      examine("v-9"), read("v-9"), EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(candidates=4)).play()
    assert {"query": "examine", "volume": "v-1"} in arena.sent and arena.sent[-1] == ANSWER_1972
    assert "at most 3" in chat.prompts[1] and "best guess" in chat.prompts[4]


def test_with_fill_bm25_adds_volumes_when_the_model_picks_too_few(monkeypatch):
    # holdout: the model picked one volume or none, so workflow-more read two, not five
    def examine(id):
        return {**EXAMINE, "reply": {**EXAMINE["reply"], "id": id}}

    def read(id):
        return {"query": "read", "reply": {"volume": id, "section": 1, "text": "Recorded on tour."},
                "charged": 17, "spent": READ["spent"]}

    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-8", "title": "Tour diary", "characters": 17},
        {"index": 3, "id": "v-9", "title": "Studio notes", "characters": 17},
        {"index": 4, "id": "v-1", "title": "Rivers discography", "characters": 31}]}}
    chat = replies('{"answer": null}', '{"volumes": ["v-8"]}', '{"answer": null}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine("v-2"), read("v-2"), examine("v-8"), read("v-8"),
                      EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(candidates=4, fill=True)).play()
    assert {"query": "examine", "volume": "v-1"} in arena.sent and arena.sent[-1] == ANSWER_1972
    assert "best guess" in chat.prompts[3]


def test_with_no_skip_a_second_refusal_gets_one_last_call_that_only_asks_for_the_guess(monkeypatch):
    # round 15: after the ask again the model still said "not mentioned", and the question was skipped
    chat = replies('{"answer": null}', '{"volumes": []}', '{"answer": "not found", "supporting": []}',
                   "not mentioned", "1972")
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, EXAMINE, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(no_skip=True)).play()
    assert arena.sent[-1] == ANSWER_1972
    assert "Second Rivers came out" not in chat.prompts[4]


def test_with_sections_a_volume_with_one_section_needs_no_call_to_pick_it(monkeypatch):
    # round 15: many volumes had only "Abstract (full)", and the model was asked to pick from one
    abstract = {**EXAMINE, "reply": {**EXAMINE["reply"],
                                     "sections": [{"n": 1, "heading": "Abstract (full)", "characters": 31}]}}
    chat = replies(SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, BROWSE, abstract, READ, last("question-1", "correct"))
    Conductor(arena, musicologist=WorkflowMusicologist(sections=True)).play()
    assert arena.sent[-1] == ANSWER_1972 and len(chat.prompts) == 1


def test_in_the_overture_the_workflow_rates_the_options_as_the_musicologist_does(monkeypatch):
    # the Conductor asks the Musicologist to rate rooms and titles in the Overture; main.py plays it too
    monkeypatch.setattr(llm, "chat", replies('{"question-1": [2]}'))
    rated = WorkflowMusicologist().rate({"question-1": "When did Second Rivers come out?"},
                                        ["Chroma feature", "Second Rivers"], "the titles in one room")
    assert rated == {"question-1": [1]}


def test_with_retry_the_second_ask_reads_volumes_not_read_yet_and_shows_the_refusal(monkeypatch):
    # round 17: asked again after a failed check, the workflow read the same volumes once more
    from types import SimpleNamespace
    from core.test_conductor import QUESTION
    browse = {**BROWSE, "reply": {"volumes": [
        {"index": 1, "id": "v-2", "title": "Second Rivers", "characters": 17},
        {"index": 2, "id": "v-1", "title": "Second Rivers and other albums", "characters": 31}]}}
    live = {"query": "read", "reply": {"volume": "v-2", "section": 1, "text": "Recorded on tour."},
            "charged": 17, "spent": READ["spent"]}
    examine_live = {**EXAMINE, "reply": {**EXAMINE["reply"], "id": "v-2"}}
    chat = replies('{"answer": null}', '{"answer": "1969", "supporting": ["v-2"]}', SAYS_1972)
    monkeypatch.setattr(llm, "chat", chat)
    arena = FakeArena(DESK, browse, examine_live, live, EXAMINE, READ)
    musicologist, store = WorkflowMusicologist(retry=True, candidates=1), SimpleNamespace(observation=None)
    first = musicologist.propose(QUESTION, store, arena.query, None)
    refusal = "not in the text of the supporting volumes: 1969"
    second = musicologist.propose(QUESTION, store, arena.query, refusal)
    assert (first.answer, second.answer) == ("1969", "1972")
    assert {"query": "read", "volume": "v-1", "section": 1} in arena.sent
    assert refusal in chat.prompts[2]
