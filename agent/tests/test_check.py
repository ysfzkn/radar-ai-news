from datetime import timedelta

import pytest

from fakes import FakeLLM
from radar.agent import REVIEW_ALL_REASON, run_agent
from radar.budget import BudgetExceeded
from radar.check import CHECK_MODEL, CLEARED_REASON, Verdict, clearable, hold_causes
from radar.llm import LLMError, Refused
from radar.models import Candidate, Draft, FactCard, Score, StoryText
from test_agent import draft, http, score, world

pytestmark = pytest.mark.usefixtures("no_source_limit")


def one_scored(candidates, flags=()) -> FakeLLM:
    from radar.score import ScoreBatch

    s = score(candidates[0].cluster_id).model_copy(update={"risk_flags": list(flags)})
    rest = [score(c.cluster_id, total=1) for c in candidates[1:]]
    return ScoreBatch(scores=[s, *rest])


def run_one(store, now, run_id, write, check=None, flags=(), review_all=False):
    candidates = world(store, now)
    replies = {"score": [one_scored(candidates, flags)], "write": [write]}
    if check is not None:
        replies["check"] = [check]
    llm = FakeLLM(replies)
    stats = run_agent(
        store, candidates, llm, http(), now, run_id, max_stories=1, review_all=review_all
    )
    [story] = store.stories_since(now - timedelta(minutes=1))
    return stats, story, llm


def test_a_held_number_the_second_reader_finds_is_published(store, now, run_id):
    stats, story, llm = run_one(
        store, now, run_id, draft(" It grew 77%."), Verdict(publish=True, note="77% is in it")
    )
    assert story.status == "published" and story.reasons[-1] == CLEARED_REASON
    assert stats["checked"] == 1 and stats["cleared"] == 1 and stats["published"] == 1
    [check] = [c for c in llm.calls if c["step"] == "check"]
    assert check["model"] == CHECK_MODEL and "number '77'" in check["user"]
    assert "<source>" in check["user"] and "<story>" in check["user"]


def test_an_accusation_the_second_reader_doubts_stays_held(store, now, run_id):
    stats, story, _ = run_one(
        store, now, run_id, draft(), Verdict(publish=False, note="stronger"), flags=["accusation"]
    )
    assert story.status == "review" and CLEARED_REASON not in story.reasons
    assert stats["checked"] == 1 and stats["cleared"] == 0


@pytest.mark.parametrize("error", [BudgetExceeded("cap"), LLMError("bad"), Refused("no")])
def test_a_failed_second_read_keeps_the_story_held(store, now, run_id, error):
    _, story, _ = run_one(store, now, run_id, draft(), error, flags=["accusation"])
    assert story.status == "review"


def test_a_foreign_try_link_is_never_shown_to_the_second_reader(store, now, run_id):
    text = StoryText(title="Alpha engine 2.0 adds streaming", summary="s.", dev_line="d.")
    bad = Draft(
        fact_card=FactCard(
            what="w", who=[], numbers=[], versions=[], try_url="https://evil.example/x"
        ),
        tr=text,
        en=text,
    )
    stats, story, llm = run_one(store, now, run_id, bad, Verdict(publish=True))
    assert story.status == "review" and stats["checked"] == 0
    assert all(c["step"] != "check" for c in llm.calls)


def test_review_all_runs_no_second_read(store, now, run_id):
    _, story, llm = run_one(store, now, run_id, draft(), Verdict(publish=True), review_all=True)
    assert story.status == "review" and story.reasons == [REVIEW_ALL_REASON]
    assert all(c["step"] != "check" for c in llm.calls)


def test_hold_causes_and_what_only_a_person_may_clear():
    cand = Candidate(
        cluster_id=1,
        title="t",
        url="u",
        summary="",
        source_count=1,
        has_primary=False,
        is_turkey=False,
        score=1.0,
    )
    sc = Score(
        cluster_id=1,
        relevance=5,
        novelty=5,
        usefulness=5,
        category="industry",
        risk_flags=["funding_figure", "accusation"],
    )
    causes = hold_causes(cand, sc, ["tr.summary: number '7'", "en.title: too long"])
    assert causes == [
        "tr.summary: number '7'",
        "risk: accusation",
        "risk without a primary source: funding_figure",
    ]
    assert clearable(causes)
    assert not clearable([])
    assert not clearable(["fact_card.try_url: not a link from the source"])
    assert not clearable(["tr.summary: link or domain 'x.io'"])
    assert not clearable(["en.dev_line: backticks"])
