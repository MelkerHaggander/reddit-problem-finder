"""The commands that measure models and check the installation."""

from __future__ import annotations

import time

import pytest

from fpf import benchmark as bench
from fpf import doctor
from fpf.embed import HashEmbedder
from fpf.llm.gateway import Paused
from fpf.llm.simulated import SimulatedAdapter
from fpf.settings import KeyStore, Settings
from fpf.sources import places
from tests import fake_forums as fake


def test_the_labelled_texts():
    every = bench.domains()
    assert [len(d.items) for d in every] == [29, 21, 25, 23, 21, 22, 24, 24, 95]
    assert all(i.key for d in every for i in d.items if i.label == "P")
    assert not any(i.key for d in every for i in d.items if i.label not in "PC")
    # Severity is only labelled in the demo discussions.
    assert sum(bool(i.severity) for i in every[-1].items) == sum(i.label == "P" for i in every[-1].items)


def test_a_reader_that_knows_every_answer_gets_full_marks(app_db):
    """The simulated model has the key to the demo texts, so every measure must reach its top there."""
    settings = Settings()
    told = []
    result = bench.run(
        app_db, settings, lambda provider: SimulatedAdapter(), 1.0, bench.pick_domains(["nursing"]), HashEmbedder(),
        told=lambda d: told.append(d.name),
    )  # fmt: skip
    assert told == ["nursing"]
    assert (result["texts"], result["problems"]) == (95, 63)
    for name in ("precision", "recall", "recall_direct", "recall_indirect", "opposite_found", "quotes_verbatim",
                 "severity_found", "severity_supported", "severity_same_level", "severity_within_one"):  # fmt: skip
        assert result[name] == 1.0, name
    assert result["grouping_f1"] > 0.95
    assert bench.earlier() == [result]
    assert app_db.value("SELECT COUNT(*) FROM llm_cache") == 0


def test_a_reader_that_knows_nothing_gets_none(app_db):
    chosen = bench.pick_domains(["freelance"])
    result = bench.run(app_db, Settings(), lambda provider: SimulatedAdapter(), 1.0, chosen, HashEmbedder())
    assert result["recall"] == 0.0 and result["precision"] is None and result["grouping_f1"] is None


def test_pairs():
    # Two problems with three and two texts. One text of the first ended up with the second.
    placed = [("a", 1), ("a", 1), ("a", 2), ("b", 2), ("b", 2)]
    assert bench.pairs(placed) == {"pairs_right": 2, "pairs_together": 4, "pairs_same": 4}
    assert bench.balance(0.5, 0.5) == 0.5 and bench.balance(0.0, 0.0) == 0.0 and bench.balance(None, 1.0) is None


def test_stops_at_the_budget(app_db):
    with pytest.raises(Paused) as stop:
        bench.run(
            app_db, Settings(), lambda p: SimulatedAdapter(), 0.0001, bench.pick_domains(["nursing"]), HashEmbedder()
        )
    assert stop.value.reason == "budget"
    assert app_db.value("SELECT COUNT(*) FROM llm_usage") == 0


def test_unknown_domain():
    with pytest.raises(KeyError):
        bench.pick_domains(["nursing, nothing"])
    assert len(bench.pick_domains([])) == 9


def every_source() -> fake.Internet:
    known = next(iter(places.catalogue()["forums"]))
    return fake.Internet(fake.HackerNews([]), fake.Lemmy({}), fake.Discourse(known, []), fake.GitHub({}))


def test_doctor_without_anything(app_db, monkeypatch):
    monkeypatch.setattr(doctor, "is_downloaded", lambda kind: False)
    found = list(doctor.checks(app_db, Settings(), KeyStore(), "en", web=every_source().web()))
    assert [state for state, _ in found] == ["ok", "ok", "ok", "bad", "note", "note", "ok", "ok", "ok", "ok", "note"]
    assert "key missing" in found[3][1] and "Reddit is not connected" in found[-1][1]


def test_doctor_tells_which_source_does_not_answer(app_db, monkeypatch):
    monkeypatch.setattr(doctor, "is_downloaded", lambda kind: False)
    KeyStore().set("github_key", "a-key-that-has-ended")

    def sources(net, **settings):
        return list(doctor.checks(app_db, Settings(**settings), KeyStore(), "en", web=net.web()))[6:]

    net = every_source()
    del net.sites["lemmy.world"]
    net.trouble["api.github.com"] = [(401, {})]
    found = sources(net, sources_off=["discourse"])
    assert found[:4] == [
        ("ok", "Hacker News: can be reached."),
        ("note", "Lemmy could not be read: did not answer."),
        ("note", "Independent forums: switched off in the settings."),
        ("note", "GitHub could not be read: the key is missing or was not accepted."),
    ]
    # Then nothing can be read, and that is worth more than a note.
    assert [state for state, _ in sources(fake.Internet())] == ["bad"] * 4 + ["note"]


def test_doctor_tells_why_a_key_fails(app_db, monkeypatch):
    from fpf.llm.providers import ProviderError

    class Adapter:
        def check_key(self):
            raise ProviderError("credit", "no money")

        def close(self):
            pass

    monkeypatch.setattr(doctor, "is_downloaded", lambda kind: True)
    monkeypatch.setattr(doctor, "get_embedder", lambda kind: HashEmbedder())
    monkeypatch.setattr(doctor, "adapter_factory", lambda settings, keys: lambda provider: Adapter())
    settings = Settings(consents={"anthropic": time.time()})
    found = list(doctor.checks(app_db, settings, KeyStore(), "sv", web=every_source().web()))
    assert found[3] == ("bad", "Anthropic (Claude): Nyckeln är rätt, men kontot saknar pengar.")
