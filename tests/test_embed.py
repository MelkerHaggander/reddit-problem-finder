"""Downloading and using the sentence models."""

from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import replace

import httpx
import numpy as np
import pytest

from fpf import doctor, embed, paths
from fpf.embed import MODELS, WORKERS, ModelUnavailable, SentenceModel, is_downloaded
from fpf.settings import KeyStore, Settings
from tests.fake_forums import Internet

FILES = {"model_quantized.onnx": b"not a real model", "tokenizer.json": b"{}"}


@pytest.fixture
def asked(monkeypatch):
    """A pretend file server with two small files. Returns the addresses it was asked for."""
    addresses: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        addresses.append(str(request.url))
        return httpx.Response(200, content=FILES[request.url.path.rsplit("/", 1)[1]])

    monkeypatch.setattr(embed, "_client", lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    return addresses


def sums(model: bytes, tokenizer: bytes) -> dict[str, str]:
    return {"model": hashlib.sha256(model).hexdigest(), "tokenizer": hashlib.sha256(tokenizer).hexdigest()}


def test_an_exact_version_is_fetched_once(asked):
    source = replace(MODELS["sentence"], **sums(*FILES.values()))
    embed._download(source)
    embed._download(source)
    assert len(asked) == 2
    assert all(url.startswith(f"https://huggingface.co/{source.repo}/resolve/{source.version}/") for url in asked)
    assert [p.read_bytes() for p in embed._files(source)] == list(FILES.values())


def test_a_file_that_is_not_the_expected_one_is_refused(asked):
    assert not is_downloaded("sentence")
    with pytest.raises(ModelUnavailable, match="not the expected file") as refused:
        SentenceModel("sentence")
    assert refused.value.reason == "download"
    assert not is_downloaded("sentence")
    assert not [p for p in (paths.home() / "models").rglob("*") if p.is_file()]


def test_a_damaged_model_is_fetched_again(asked, monkeypatch):
    monkeypatch.setitem(MODELS, "sentence", replace(MODELS["sentence"], **sums(*FILES.values())))
    for times in (1, 2):
        with pytest.raises(ModelUnavailable) as broken:
            SentenceModel("sentence")
        assert broken.value.reason == "start" and len(asked) == 2 * times


def test_a_computer_that_cannot_run_the_model_downloads_nothing(asked, monkeypatch, app_db):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)  # as when Windows lacks the Visual C++ runtime
    with pytest.raises(ModelUnavailable) as stopped:
        SentenceModel("sentence")
    assert stopped.value.reason == "start" and not asked
    found = doctor.checks(app_db, Settings(), KeyStore(), "sv", download=True, web=Internet().web())
    told = [text for state, text in found if "jämför" in text]
    assert len(told) == 2 and all("Visual C++" in text for text in told)


@pytest.mark.parametrize("reply", [httpx.Response(503), httpx.ConnectError("no internet")])
def test_no_internet_is_told_and_not_a_crash(monkeypatch, reply):
    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(embed, "_client", lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(ModelUnavailable):
        SentenceModel("sentence")


FOLDER = os.environ.get("FPF_TEST_MODELS")


@pytest.mark.internet
@pytest.mark.skipif(not FOLDER, reason="downloads 170 MB, set FPF_TEST_MODELS to a folder for them to run it")
@pytest.mark.parametrize("kind", MODELS)
def test_the_real_models(kind, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV, str(FOLDER))
    model = SentenceModel(kind)
    double = "I write everything twice, first on paper and then in the computer."
    texts = [double, "We have to enter the same data in two places.", "The canteen has a new menu this week."]
    if kind == "sentence-multi":
        texts.append("Vi måste skriva in samma uppgifter på två ställen.")
    vectors = model.embed(texts)
    likeness = vectors @ vectors.T
    assert np.allclose(np.diag(likeness), 1, atol=1e-5)
    assert all(likeness[0, i] > likeness[0, 2] + 0.15 for i in range(1, len(texts)) if i != 2)
    # A vector depends on its own text only, however many are made at the same time.
    many = model.embed([f"{t} {n}" for n in range(5 * WORKERS) for t in texts] + texts)
    assert (many[-len(texts) :] == vectors).all()
    assert model.embed([]).shape[0] == 0 and model.embed([""]).shape[0] == 1
