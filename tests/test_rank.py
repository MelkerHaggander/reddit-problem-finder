"""Frequency, severity, trend and order. Plain arithmetic with known answers."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
import yaml
from scipy.stats import kendalltau, spearmanr

from rpf.llm.simulated import SEVERITY
from rpf.paths import resource
from rpf.pipeline import rank as r


def row(n=1, author="a", thread="t1", kind="problem", holder="self", severity=None, sub="s", created=0, **data):
    known = {"consequence": None, "emotion": "neutral", "severity": severity or {}, **data}
    return {
        "id": n, "n": n, "kind": kind, "holder": holder, "explicit": 1, "author": author, "thread": thread,
        "sub": sub, "created": created, "data": json.dumps(known),
    }  # fmt: skip


BASE = {"read": 100, "read_by_sub": {"s": 60, "z": 40}, "read_by_month": {}}


def test_ten_mentions_by_one_person_are_one_person():
    m = r.measure([row(n, "a", f"t{n}") for n in range(1, 11)], BASE)
    assert (m["authors"], m["mentions"], m["discussions"]) == (1, 10, 10)
    m = r.measure([row(n, f"a{n}", "t1") for n in range(1, 11)], BASE)
    assert (m["authors"], m["mentions"], m["discussions"]) == (10, 10, 1)


def test_unknown_authors_count_once_per_discussion():
    m = r.measure([row(1, "", "t1"), row(2, "", "t1"), row(3, "", "t2")], BASE)
    assert m["authors"] == 2 and not m["authors_known"]


def test_hearsay_in_general_is_shown_but_not_counted():
    m = r.measure([row(1, "a"), row(2, "b", holder="general"), row(3, "c", kind="opposite")], BASE)
    assert (m["authors"], m["general"], m["opposite"], m["mentions"]) == (1, 1, 1, 2)


def test_the_size_of_a_subreddit_is_taken_into_account():
    m = r.measure([row(1, "a"), row(2, "b"), row(3, "c", sub="z"), row(4, "d", sub="z")], BASE)
    assert [(s["name"], s["people"], s["per_100"]) for s in m["subreddits"]] == [("s", 2, 3.3), ("z", 2, 5.0)]


def test_a_large_site_does_not_decide_what_is_common():
    """Twenty people each time. Ten times as many texts were read on the large site as on the small one."""
    read = {"large": 2000, "small": 200}
    # (11 / 2110 + 11 / 310) / 2 * 2200, and (21 / 2110 + 1 / 310) / 2 * 2200.
    assert r.balanced(20, {"large": 10, "small": 10}, read) == 44.8
    assert r.balanced(20, {"large": 20}, read) == 14.5
    # As common on both sites, or only one site: nothing to adjust.
    assert r.balanced(22, {"large": 20, "small": 2}, read) == 22
    assert r.balanced(7, {"large": 7}, {"large": 300, "small": 0}) == 7
    assert r.balanced(0, {}, read) == 0


def test_a_person_in_two_forums_on_one_site_is_one_person_there():
    base = {
        "read": 300, "read_by_month": {}, "read_by_sub": {"cars@x": 100, "vent@x": 100, "forum": 100},
        "sites": {"cars@x": "x", "vent@x": "x", "forum": "forum"},
    }  # fmt: skip
    twice = r.measure(
        [row(1, "a", "t1", sub="cars@x"), row(2, "a", "t2", sub="vent@x"), row(3, "b", sub="forum")], base
    )
    once = r.measure([row(1, "a", "t1", sub="cars@x"), row(3, "b", sub="forum")], base)
    assert twice["authors"] == once["authors"] == 2
    assert twice["balanced"] == once["balanced"] == r.balanced(2, {"x": 1, "forum": 1}, {"x": 200, "forum": 100})


@pytest.mark.parametrize("read", [{"a": 10_000, "b": 3}, {"a": 5000, "b": 400, "c": 40, "d": 1}, {"a": 50, "b": 50}])
def test_a_lone_voice_on_a_small_site_stays_one_voice(read):
    for site in read:
        assert 0.8 <= r.balanced(1, {site: 1}, read) <= 1.5


def test_the_adjusted_count_is_closer_to_the_truth():
    """Problems that are known to be common to a certain degree, and differently common on each site."""
    draw = np.random.default_rng(7)
    for sizes in ([2000, 300, 60, 25], [1200, 100]):
        read = dict(enumerate(sizes))
        wrong = {"people": 0.0, "adjusted": 0.0}
        for _ in range(1500):
            rates = draw.gamma(1.2, 0.012) * draw.gamma(2.0, 0.5, len(sizes))
            found = dict(enumerate(draw.poisson(rates * sizes).tolist()))
            people, truth = sum(found.values()), math.log1p(rates.mean() * sum(sizes))
            if people:
                wrong["people"] += abs(math.log1p(people) - truth)
                wrong["adjusted"] += abs(math.log1p(r.balanced(people, found, read)) - truth)
        assert wrong["adjusted"] < 0.85 * wrong["people"]


def test_a_person_who_says_it_twice_counts_with_the_worst_level():
    twice = r.measure([row(1, "a", severity={"time": 1}), row(2, "a", severity={"time": 3})], BASE)
    once = r.measure([row(1, "a", severity={"time": 3})], BASE)
    assert twice["severity"] == once["severity"]


def drawn(rows):
    return [[level for _, level in pod] for pod in r.pods(rows)]


def test_the_picture_has_every_person_once():
    """One dot for each person and one capsule for each discussion, with the hardest hit first."""
    rows = [
        row(1, "a", "t1", severity={"time": 1}), row(2, "a", "t1", severity={"harm": 3}), row(3, "b", "t1"),
        row(4, "c", "t2", severity={"money": 2, "recurrence": 3}), row(5, "d", "t2", holder="general"),
        row(6, "e", "t2", kind="opposite"),
    ]  # fmt: skip
    assert drawn(rows) == [[3, 0], [2]]
    # Anger, and that it happens every day, is not a loss.
    assert drawn([row(1, "a", severity={"frustration": 3, "recurrence": 3})]) == [[0]]


def test_a_person_in_several_discussions_is_drawn_where_the_picture_needs_them():
    rows = [row(1, "a", "t1"), row(2, "b", "t1"), row(3, "a", "t2"), row(4, "", "t3"), row(5, "", "t3")]
    m = r.measure(rows, BASE)
    assert drawn(rows) == [[0], [0], [0]] and (m["authors"], m["discussions"]) == (3, 3)
    # One person alone in two discussions is still one person.
    assert drawn([row(1, "a", "t1"), row(2, "a", "t2")]) == [[0]]


# Severity ----------------------------------------------------------------------------------------------------


def judged():
    rows = yaml.safe_load(resource("benchmark/severity.yaml").read_text(encoding="utf-8"))
    return [
        (s["judged"], [{SEVERITY[p[0]]: int(p[1]) for p in person.split()} for person in s["people"]]) for s in rows
    ]


def test_severity_agrees_with_the_hand_judged_examples():
    scores = [r.severity(people)["score"] for _, people in judged()]
    levels = [level for level, _ in judged()]
    assert spearmanr(scores, levels)[0] > 0.95
    assert kendalltau(scores, levels)[0] > 0.85
    # The words were fitted on the same examples, so this only guards against changes by mistake.
    word = {1: "low", 2: "low", 3: "moderate", 4: "high", 5: "very_high"}
    assert sum(r.severity_word(s) == word[level] for s, level in zip(scores, levels, strict=True)) >= 24


def test_an_angry_tone_is_not_severity():
    angry = r.severity([{"frustration": 3}] * 10)["score"]
    calm = r.severity([{"harm": 3, "recurrence": 2}] * 10)["score"]
    assert angry < 40 < 60 < calm


def test_missing_facts_are_marked_and_not_filled_in():
    result = r.severity([{"time": 2}, {}])
    parts = {p["dim"]: p for p in result["parts"]}
    assert parts["time"] == {"dim": "time", "level": 2.0, "people": 1, "levels": [0, 1, 0]}
    assert parts["money"] == {"dim": "money", "level": None, "people": 0, "levels": [0, 0, 0]}
    assert result["known"] == round(1 / 9, 2)


def test_one_loud_voice_among_many_weighs_less():
    one = r.severity([{"harm": 3}] + [{"time": 1}] * 9)["score"]
    many = r.severity([{"harm": 3}] * 5 + [{"time": 1}] * 5)["score"]
    assert one < many


# Frequency, spread and evidence ------------------------------------------------------------------------------


def test_frequency_grows_slower_the_higher_it_is():
    steps = [r.frequency(n, 30) for n in (0, 1, 3, 6, 15, 30)]
    assert steps == sorted(steps) and steps[0] == 0 and steps[-1] == 100
    assert steps[3] - steps[2] == pytest.approx(steps[5] - steps[4], abs=3)
    # In a large material the most common problem sets the scale.
    assert r.frequency(30, 300) < 100 == r.frequency(300, 300)


@pytest.mark.parametrize(
    ("people", "discussions", "level"),
    [(2, 9, "insufficient"), (3, 1, "weak"), (5, 3, "moderate"), (10, 4, "moderate"), (10, 5, "strong")],
)
def test_evidence_needs_people_and_discussions(people, discussions, level):
    assert r.evidence_level(people, discussions, 3) == level


def test_little_evidence_cannot_top_the_list():
    def item(number, people, severity):
        return {
            "id": number, "authors": people, "discussions": people, "subreddits": [{}], "severity": severity,
            "consequences_score": 100,
        }  # fmt: skip

    items = [item(1, 2, 100), item(2, 12, 45), item(3, 4, 50)]
    r.add_scores(items, "general", "combined", 3, 2)
    ordered = sorted(items, key=r.order)
    assert [i["id"] for i in ordered] == [2, 3, 1]
    assert ordered[-1]["evidence_level"] == "insufficient"
    # The score is the sum of its parts, so it can be explained.
    assert all(i["score"] == pytest.approx(sum(i["parts"].values()), abs=0.1) for i in items)


def test_the_purpose_changes_the_order():
    common = {
        "id": 1,
        "authors": 30,
        "discussions": 20,
        "subreddits": [{}] * 3,
        "severity": 40,
        "consequences_score": 10,
    }
    grave = {"id": 2, "authors": 10, "discussions": 8, "subreddits": [{}], "severity": 75, "consequences_score": 70}
    first = {}
    for profile in r.PURPOSE_WEIGHTS:
        items = [dict(common), dict(grave)]
        r.add_scores(items, profile, "combined", 3, 3)
        first[profile] = min(items, key=r.order)["id"]
    assert first["business"] == 2 and first["understanding"] == 1
    assert all(sum(w.values()) == pytest.approx(1) for w in r.PURPOSE_WEIGHTS.values())


# Change over time --------------------------------------------------------------------------------------------


MONTHS = [f"2026-{m:02d}" for m in range(1, 9)]


def test_trend_compares_shares_and_not_counts():
    # Three times as many texts from the later months, but the same share.
    read = dict(zip(MONTHS, [40] * 4 + [120] * 4, strict=True))
    same = r.trend({m: read[m] // 10 for m in MONTHS}, read)
    assert same["status"] == "no_clear_change" and same["first"] == same["second"] == 0.1
    assert r.trend(dict(zip(MONTHS, [1] * 4 + [30] * 4, strict=True)), read)["status"] == "rising"
    assert r.trend(dict(zip(MONTHS, [12] * 4 + [3] * 4, strict=True)), read)["status"] == "falling"


def test_trend_is_unknown_when_there_is_too_little():
    read = dict.fromkeys(MONTHS, 40)
    assert r.trend({"2026-01": 2, "2026-08": 5}, read)["status"] == "unknown"
    assert r.trend({"2026-01": 20, "2026-02": 5}, {"2026-01": 40, "2026-02": 40})["status"] == "unknown"


# The verdict of a validation ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("people", "against", "discussions", "code"),
    [
        (12, 2, 6, "supported"), (12, 5, 6, "mixed"), (12, 12, 6, "mixed"), (5, 0, 4, "some_support"),
        (12, 0, 2, "some_support"), (2, 0, 2, "insufficient"), (0, 0, 0, "insufficient"), (1, 4, 4, "contradicted"),
    ],
)  # fmt: skip
def test_verdict_follows_fixed_rules(people, against, discussions, code):
    assert r.verdict({"authors": people, "opposite": against, "discussions": discussions}, 3) == code
