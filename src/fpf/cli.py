"""The `fpf` command. On its own it starts the app and opens it in the browser."""

from __future__ import annotations

import contextlib
import json
import locale
import logging
import os
import socket
import threading
import time
import webbrowser
from collections.abc import Iterable, Iterator
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated, Any

import typer

from fpf import __version__, i18n, paths
from fpf.db import APP_SCHEMA, Db
from fpf.settings import load_settings, local_secret
from fpf.sources import places

PORT = 8765

cli = typer.Typer(add_completion=False, pretty_exceptions_enable=False, help=__doc__)


def main() -> None:
    cli()


def start_logging() -> None:
    handler = RotatingFileHandler(paths.log_file(), maxBytes=2_000_000, backupCount=2, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    logging.getLogger("fpf").setLevel(logging.INFO)


def open_db() -> Db:
    return Db(paths.home() / "app.db", APP_SCHEMA)


def language(app: Db) -> str:
    """The choice made in the app, otherwise the language of the computer."""
    names = [os.environ.get(n, "") for n in ("LC_ALL", "LC_MESSAGES", "LANG")] + [locale.getlocale()[0] or ""]
    system = next((n.lower() for n in names if n), "")
    return load_settings(app).language or ("sv" if system.startswith(("sv", "swedish")) else "en")


def say(text: str, error: bool = False) -> None:
    typer.echo(text, err=error)


@contextlib.contextmanager
def alone() -> Iterator[Db]:
    """The app's data, when no other process is working with it. Otherwise says so and ends."""
    with paths.only_one() as free, open_db() as app:
        if not free:
            say(i18n.text(language(app), "cli.busy"), error=True)
            raise typer.Exit(1)
        start_logging()
        yield app


# The app -----------------------------------------------------------------------------------------------------


@cli.callback(invoke_without_command=True)
def start(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(help="Port on this computer. Another one is used if it is taken.")] = PORT,
    browser: Annotated[bool, typer.Option(help="Open the browser.")] = True,
    version: Annotated[bool, typer.Option("--version", help="Show the version and exit.")] = False,
) -> None:
    """Find, validate and rank recurring problems that people describe in online forums.

    Without a command the app starts and opens in your browser.
    """
    if version:
        say(__version__)
        raise typer.Exit
    paths.take_over()
    if ctx.invoked_subcommand is None:
        with paths.only_one() as free, open_db() as app:
            if free:
                serve(app, port, browser)
            else:
                link = address(app.get("port", port))
                say(f"{i18n.text(language(app), 'cli.already')}\n\n  {link}\n")
                show(link, browser)


def address(port: int) -> str:
    return f"http://127.0.0.1:{port}/open?code={local_secret('open_code')}"


def show(link: str, browser: bool) -> None:
    if browser:
        with contextlib.suppress(webbrowser.Error):
            webbrowser.open(link)


def listen(port: int) -> socket.socket:
    """Take the wanted port, or any free one. Only this computer can connect."""
    for wanted in (port, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "posix":
            # Allows a restart right after closing. On Windows the same option would let others take the port.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", wanted))
            sock.listen(64)
            return sock
        except OSError:
            sock.close()
            if wanted == 0:
                raise
    raise AssertionError


def serve(app: Db, port: int, browser: bool) -> None:
    import uvicorn

    from fpf.engine import Engine
    from fpf.web.app import create_app

    start_logging()
    sock = listen(port)
    port = sock.getsockname()[1]
    app.set("port", port)
    web = create_app(Engine(app), port, local_secret("open_code"))
    config = uvicorn.Config(
        web, log_config=None, access_log=False, server_header=False, proxy_headers=False, timeout_graceful_shutdown=2
    )
    link, t = address(port), i18n.translator(language(app))
    say(f"{t('cli.open')}\n\n  {link}\n\n{t('cli.stop')}")
    # The socket already listens, so the browser waits until the server answers.
    threading.Thread(target=show, args=(link, browser), daemon=True).start()
    with contextlib.suppress(KeyboardInterrupt):
        uvicorn.Server(config).run(sockets=[sock])


# The same work without a browser -------------------------------------------------------------------------------


@cli.command("import")
def import_(
    files: Annotated[list[Path], typer.Argument(help="JSON Lines, JSON or CSV. May be packed as .zst or .gz.")],
    forum: Annotated[
        list[str] | None,
        typer.Option("--forum", "--sub", help="Only this forum in the files, as it is named there. Can be repeated."),
    ] = None,
    rights: Annotated[
        bool, typer.Option("--i-have-the-rights", help="Confirm that you may use the files for analysis.")
    ] = False,
) -> None:
    """Read files with texts from a forum, for example an export, so that they can be analysed."""
    from fpf.importer import Importer

    with alone() as app:
        t = i18n.translator(lang := language(app))
        if not rights and not typer.confirm(t("cli.rights")):
            raise typer.Exit(1)
        if missing := [str(f) for f in files if not f.is_file()]:
            say(f"{t('error.path_missing')} {', '.join(missing)}", error=True)
            raise typer.Exit(1)
        only = [places.in_file(name) for name in forum or []]
        if not all(only):
            say(t("error.bad_name_in_file"), error=True)
            raise typer.Exit(1)
        importer = Importer(app)
        dataset_id = importer.start([(f, f.name) for f in files], only)
        importer.wait(dataset_id)
        row = app.one("SELECT status, stats, notice FROM datasets WHERE id=?", (dataset_id,))
        if row["status"] != "ready":
            say(t(f"import.{row['notice']}"), error=True)
            raise typer.Exit(1)
        counts = {k: i18n.count(lang, k, json.loads(row["stats"])[k]) for k in ("posts", "comments")}
        say(t("cli.imported", id=dataset_id, **counts))


@cli.command()
def analyze(
    problem: Annotated[str, typer.Option(help="Investigate this problem.")] = "",
    area: Annotated[str, typer.Option(help="Find problems in this industry or area.")] = "",
    audience: Annotated[str, typer.Option(help="Who the analysis is about.")] = "",
    source: Annotated[
        list[str] | None, typer.Option(help=f"Read only this source: {', '.join(places.SOURCES)}. Can be repeated.")
    ] = None,
    forum: Annotated[
        list[str] | None, typer.Option(help="Read this forum too, such as forum.manager.io. Can be repeated.")
    ] = None,
    data: Annotated[
        list[str] | None,
        typer.Option(help="Read this imported material instead of forums on the web. Id or name. Can be repeated."),
    ] = None,
    set_: Annotated[
        list[str] | None,
        typer.Option("--set", help="Any other field as name=value, for example --set depth=quick --set top_n=5."),
    ] = None,
    budget: Annotated[float | None, typer.Option(help="Highest AI cost in USD.")] = None,
    demo: Annotated[bool, typer.Option(help="Use made-up example texts. Free, needs no key.")] = False,
    resume: Annotated[str, typer.Option(help="Continue the analysis with this id.")] = "",
    out: Annotated[Path, typer.Option(help="Folder for the report as PDF, Markdown and JSON.")] = Path("."),
) -> None:
    """Run an analysis and save the report."""
    from fpf.engine import Engine, missing_for
    from fpf.sources.demo import demo_request
    from fpf.web import views
    from fpf.web.app import WRITERS, file_name

    with alone() as app, contextlib.closing(Engine(app)) as engine:
        t = i18n.translator(lang := language(app))
        if resume:
            if not engine.status(resume):
                say(t("cli.unknown_run"), error=True)
                raise typer.Exit(1)
            run_id = resume
            if budget:
                engine.set_budget(run_id, budget)
        else:
            if demo:
                request = demo_request("validate" if problem else "discover", lang)  # type: ignore[arg-type]
            else:
                typed = {
                    "problem": problem, "area": area, "audience": audience, "budget_usd": budget,
                    "sources": ",".join(source or []), "include_subs": ",".join(forum or []),
                }  # fmt: skip
                request = _request(app, lang, {k: v for k, v in typed.items() if v}, data, set_ or [])
            if codes := missing_for(app, request, engine.keys):
                say("\n".join(t(f"error.{c}") for c in codes), error=True)
                raise typer.Exit(1)
            run_id = engine.create(request)
        engine.start(run_id)
        try:
            state = _follow(engine, run_id, lang)
        except KeyboardInterrupt:
            engine.cancel(run_id)
            engine.wait(run_id)
            state = views.progress(engine, run_id, lang) or {}
        say(f"{t('progress.cost')}: {state['cost']}")
        if state["notice"]:
            say(f"\n{state['notice']['title']}. {state['notice']['text']}\n{t('cli.resume', id=run_id)}", error=True)
        if report := engine.report(run_id):
            out.mkdir(parents=True, exist_ok=True)
            say(t("cli.saved"))
            for kind, (_, write) in WRITERS.items():
                content = write(report)
                target = out / file_name(report, kind)
                target.write_bytes(content.encode() if isinstance(content, str) else content)
                say(f"  {target}")
        if state["status"] != "done":
            raise typer.Exit(2)


def _request(app: Db, lang: str, typed: dict[str, Any], data: list[str] | None, extra: list[str]) -> Any:
    from fpf.models import AnalysisRequest
    from fpf.web import forms

    t = i18n.translator(lang)
    for pair in extra:
        name, _, value = pair.partition("=")
        if name not in AnalysisRequest.model_fields or name == "datasets":
            names = ", ".join(n for n in AnalysisRequest.model_fields if n != "datasets")
            say(t("cli.unknown_field", name=name, names=names), error=True)
            raise typer.Exit(1)
        typed[name] = value
    for name in places.split(typed.get("sources", "")):
        if name.lower() not in places.SOURCES:
            say(t("cli.unknown_source", name=name, names=", ".join(places.SOURCES)), error=True)
            raise typer.Exit(1)
    ready = {
        r["id"]: r["name"] for r in app.query("SELECT id, name FROM datasets WHERE status='ready' AND kind='files'")
    }
    for wanted in data or []:
        if wanted not in ready and wanted not in ready.values():
            say(t("cli.unknown_data", name=wanted, names=", ".join(f"{k} ({v})" for k, v in ready.items())), error=True)
            raise typer.Exit(1)
    chosen = [k for k, v in ready.items() if not data or k in data or v in data]
    if data:
        typed["source"] = "files"
    base = {**forms.defaults(app, load_settings(app), lang), "datasets": chosen}
    base["mode"] = "validate" if typed.get("problem") else "discover"
    request, _, errors = forms.read_request(typed, base)
    if request is None:
        say("\n".join(f"{name}: {t(f'error.{code}')}" for name, code in errors.items()), error=True)
        raise typer.Exit(1)
    return request


def _follow(engine: Any, run_id: str, lang: str) -> dict[str, Any]:
    """Print each step when it is done, until the analysis stops."""
    from fpf.web import views

    shown: set[str] = set()
    while True:
        state = views.progress(engine, run_id, lang)
        for step in state["steps"]:
            if step["state"] == "done" and step["name"] not in shown:
                shown.add(step["name"])
                about = (": ".join(filter(None, part.values())) for part in step["about"])
                say(" ".join(f"{part.rstrip('.')}." for part in (step["label"], step["found"], *about) if part))
        if not state["active"]:
            return state
        time.sleep(0.3)


# Measuring and checking ----------------------------------------------------------------------------------------


@cli.command()
def benchmark(
    provider: Annotated[str, typer.Option(help="Measure this provider instead of the one in the settings.")] = "",
    bulk: Annotated[str, typer.Option(help="Id of the model that reads the texts.")] = "",
    strong: Annotated[str, typer.Option(help="Id of the model that groups the problems.")] = "",
    budget: Annotated[float, typer.Option(help="Highest cost in USD.")] = 1.0,
    only: Annotated[list[str] | None, typer.Option(help="Only this set of texts. Can be repeated.")] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Start without asking.")] = False,
) -> None:
    """Measure how well AI models find and group problems, on made-up texts with known answers. Costs a little."""
    from fpf import benchmark as bench
    from fpf.engine import adapter_factory
    from fpf.llm.gateway import Paused
    from fpf.settings import KeyStore
    from fpf.web.views import usd

    with alone() as app:
        t = i18n.translator(lang := language(app))

        def refuse(code: str, name: str, names: Iterable[str]) -> typer.Exit:
            say(t(f"benchmark.{code}", name=name, names=", ".join(names)), error=True)
            return typer.Exit(1)

        settings = load_settings(app)
        providers = settings.registry().providers
        if provider and provider not in providers:
            raise refuse("unknown_provider", provider, providers)
        wanted = {"provider": provider, "bulk_model": bulk, "strong_model": strong}
        settings = settings.model_copy(update={k: v for k, v in wanted.items() if v})
        reader, thinker = settings.model_ref("bulk"), settings.model_ref("strong")
        for name in filter(None, (bulk, strong)):
            if name not in reader.provider.models:
                raise refuse("unknown_model", name, reader.provider.models)
        try:
            chosen = bench.pick_domains(only or [])
        except KeyError as exc:
            raise refuse("unknown_domain", exc.args[0], [d.name for d in bench.domains()]) from None
        say(
            t(
                "benchmark.intro", provider=reader.provider.name, bulk=reader.model.name, strong=thinker.model.name,
                texts=sum(len(d.items) for d in chosen), budget=usd(lang, budget),
                cost=usd(lang, bench.expected_cost(app, settings, chosen)),
            )
        )  # fmt: skip
        if not yes and not typer.confirm(t("benchmark.go")):
            raise typer.Exit(1)
        try:
            result = bench.run(
                app, settings, adapter_factory(settings, KeyStore()), budget, chosen,
                told=lambda domain: say(t("benchmark.reading", name=domain.name)),
            )  # fmt: skip
        except Paused as stop:
            details = {k: v for k, v in stop.details.items() if v is not None}
            title, text = (i18n.text(lang, f"pause.{stop.reason}.{p}", **details) for p in ("title", "text"))
            say(t("benchmark.stopped", title=title, text=text), error=True)
            raise typer.Exit(2) from None
        same = [r for r in bench.earlier() if r["domains"] == result["domains"]]
        latest = {(r["bulk"], r["strong"]): r for r in same}
        latest.pop((result["bulk"], result["strong"]))
        say("\n" + _side_by_side([result, *list(latest.values())[-3:]], lang))
        say(f"\n{t('benchmark.note')}\n{t('benchmark.saved', path=paths.home() / 'benchmarks')}")


def _side_by_side(results: list[dict[str, Any]], lang: str) -> str:
    """One column per measurement, the new one first."""
    from fpf.web.views import usd

    t = i18n.translator(lang)

    def show(name: str, result: dict[str, Any]) -> str:
        if name == "models":
            return f"{result['bulk']} + {result['strong']}"
        if name == "reading_cost":
            return usd(lang, 1000 * result[name] / result["texts"])
        value = result[name]
        if name == "cost":
            return usd(lang, value)
        if value is None:
            return "?"
        return f"{value} s" if name == "seconds" else i18n.percent(lang, value)

    names = (
        "models", "recall", "recall_direct", "recall_indirect", "precision", "opposite_found", "quotes_verbatim",
        "grouping_f1", "grouping_precision", "grouping_recall", "severity_found", "severity_same_level",
        "severity_within_one", "cost", "reading_cost", "seconds",
    )  # fmt: skip
    rows = [[t(f"benchmark.{name}"), *(show(name, r) for r in results)] for name in names]
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("   ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)).rstrip() for row in rows)


@cli.command()
def doctor(
    download: Annotated[bool, typer.Option(help="Download the local sentence models now, about 170 MB.")] = False,
) -> None:
    """Check the installation, the keys and the local models. Costs nothing."""
    from fpf.doctor import checks
    from fpf.settings import KeyStore

    with open_db() as app:
        t = i18n.translator(lang := language(app))
        wrong = False
        for state, text in checks(app, load_settings(app), KeyStore(), lang, download):
            say(f"{t(f'doctor.{state}'):<5} {text}")
            wrong = wrong or state == "bad"
    if wrong:
        raise typer.Exit(1)


if __name__ == "__main__":
    main()
