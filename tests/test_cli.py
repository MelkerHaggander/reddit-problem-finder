"""The `fpf` command, from start to finish and with mistakes."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
from functools import partial

import httpx
import pytest
from typer.testing import CliRunner

from fpf import __version__, engine, i18n, paths
from fpf.cli import cli, open_db
from fpf.embed import HashEmbedder
from fpf.llm.providers import ProviderError
from tests.helpers import FORUM, LEMMY, Model, choosing, demo_internet, demo_records, ready_for_files

AREA = "Administrative work among nurses"


@pytest.fixture
def fpf(monkeypatch):
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")

    def call(*words, keys=""):
        return CliRunner().invoke(cli, [str(w) for w in words], input=keys)

    return call


@pytest.fixture
def material(tmp_path):
    path = tmp_path / "nursing.jsonl"
    path.write_text("\n".join(map(json.dumps, demo_records())), encoding="utf-8")
    return path


def test_version(fpf):
    assert fpf("--version").output.strip() == __version__


def test_demo_saves_three_reports(fpf, tmp_path):
    result = fpf("analyze", "--demo", "--out", tmp_path / "out")
    assert result.exit_code == 0, result.output
    for step in ("plan", "detect", "report"):
        assert i18n.text("en", f"step.{step}") in result.output
    files = sorted(p.suffix for p in (tmp_path / "out").iterdir())
    assert files == [".json", ".md", ".pdf"]
    report = json.loads(next((tmp_path / "out").glob("*.json")).read_text(encoding="utf-8"))
    assert report["demo"] is True and len(report["problems"]) == 10


def test_import_and_analyse_with_a_model(fpf, material, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert fpf("import", material).exit_code == 1  # Nobody said yes to the question about rights.
    result = fpf("import", material, "--i-have-the-rights")
    assert result.exit_code == 0 and "41\u00a0posts and 54\u00a0comments" in result.output

    result = fpf("import", material, "--i-have-the-rights", "--forum", "r/newgrads")
    assert result.exit_code == 0 and "6\u00a0posts and 2\u00a0comments" in result.output
    result = fpf("import", material, "--i-have-the-rights", "--forum", "???")
    assert result.exit_code == 1 and i18n.text("en", "error.bad_name_in_file") in result.output

    # The yes to sending texts to the provider is only given in the app.
    result = fpf("analyze", "--area", "nursing", "--out", tmp_path)
    assert result.exit_code == 1 and i18n.text("en", "error.no_consent") in result.output


def test_analysis_that_stops_can_go_on(fpf, material, tmp_path, monkeypatch):
    with open_db() as app:
        ready_for_files(app)
    model = Model()
    parts = {"adapters": lambda settings, keys: lambda provider: model, "embedder": HashEmbedder()}
    monkeypatch.setattr(engine, "Engine", partial(engine.Engine, **parts, sleep=lambda seconds: None))
    assert fpf("import", material, "--i-have-the-rights").exit_code == 0
    # The simulated model only knows the plan for the demo's own area.
    words = ("--area", AREA, "--set", "top_n=3", "--data", "nursing.jsonl")
    model.fail_at("deep", 2, ProviderError("credit", "empty"))
    result = fpf("analyze", *words, "--out", tmp_path / "a")
    assert result.exit_code == 2, result.output
    assert i18n.text("en", "pause.credit.title") in result.output
    run_id = re.search(r"--resume (\w+)", result.output).group(1)
    assert "INCOMPLETE" in next((tmp_path / "a").glob("*.md")).read_text(encoding="utf-8")
    model.calm()
    result = fpf("analyze", "--resume", run_id, "--out", tmp_path / "b")
    assert result.exit_code == 0, result.output
    assert "INCOMPLETE" not in next((tmp_path / "b").glob("*.md")).read_text(encoding="utf-8")


def test_forums_on_the_web(fpf, tmp_path, monkeypatch):
    with open_db() as app:
        ready_for_files(app)
    net = demo_internet()
    parts = {"adapters": lambda settings, keys: lambda provider: choosing(LEMMY), "embedder": HashEmbedder()}
    monkeypatch.setattr(engine, "Engine", partial(engine.Engine, **parts, web=net.web))
    result = fpf("analyze", "--area", AREA, "--source", "lemmy", "--forum", FORUM, "--out", tmp_path)
    assert result.exit_code == 0, result.output
    # The source that was asked for, and the forum that was named although its source was not.
    assert {r.url.host for r in net.asked} == {"lemmy.world", FORUM}
    report = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert {s["name"] for s in report["method"]["subreddits"] if s["read"]} == {LEMMY, FORUM}


@pytest.mark.parametrize(
    ("words", "key"),
    [
        (["import", "gone.jsonl", "--i-have-the-rights"], "error.path_missing"),
        (["analyze"], "error.area_missing"),
        (["analyze", "--problem", "short"], "error.problem_missing"),
        (["analyze", "--area", "nursing"], "error.no_key"),
        (["analyze", "--area", "nursing", "--set", "source=files"], "error.no_data"),
        (["analyze", "--area", "nursing", "--source", "reddit"], "error.no_reddit_key"),
        (["analyze", "--area", "nursing", "--forum", "???"], "error.bad_subreddit"),
        (["analyze", "--resume", "abc"], "cli.unknown_run"),
    ],
)
def test_mistakes_are_explained(fpf, words, key):
    result = fpf(*words)
    assert result.exit_code == 1 and i18n.text("en", key) in result.output
    assert "Traceback" not in result.output


def test_unknown_names_list_what_exists(fpf):
    result = fpf("analyze", "--area", "nursing", "--set", "colour=red")
    assert result.exit_code == 1 and "colour" in result.output and "depth" in result.output
    result = fpf("analyze", "--area", "nursing", "--data", "nothing")
    assert result.exit_code == 1 and "nothing" in result.output
    result = fpf("analyze", "--area", "nursing", "--source", "flashback")
    assert result.exit_code == 1 and "flashback" in result.output and "hackernews, lemmy" in result.output


def test_two_at_once_are_refused(fpf):
    with paths.only_one() as free:
        assert free
        # The lock belongs to the process, so the second one must be another process.
        env = {**os.environ, "LC_ALL": "en_US.UTF-8"}
        words = [sys.executable, "-m", "fpf.cli", "analyze", "--demo"]
        out = subprocess.run(words, capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 1 and i18n.text("en", "cli.busy") in out.stderr


@pytest.mark.skipif(os.name != "posix", reason="signals")
def test_the_app_starts_answers_and_stops(tmp_path):
    env = {**os.environ, "LC_ALL": "en_US.UTF-8", "PYTHONUNBUFFERED": "1"}
    words = [sys.executable, "-m", "fpf.cli", "--no-browser", "--port", "0"]
    app = subprocess.Popen(words, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        link = next(line.strip() for line in app.stdout if "http://" in line)
        base = link.split("/open")[0]
        with httpx.Client(follow_redirects=True, trust_env=False, timeout=20) as browser:
            assert browser.get(f"{base}/").status_code == 403
            assert browser.get(link).status_code == 200
            page = browser.post(f"{base}/demo", headers={"origin": base}).url
            assert re.search(r"/analyses/[0-9a-f]{12}$", str(page))
        # A second start finds the first one and shows the same address.
        again = subprocess.run(words, capture_output=True, text=True, env=env, timeout=60)
        assert again.returncode == 0 and link in again.stdout
    finally:
        app.send_signal(signal.SIGINT)
        _, errors = app.communicate(timeout=30)
    assert app.returncode == 0 and errors == ""
