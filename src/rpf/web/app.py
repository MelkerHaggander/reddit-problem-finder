"""The web interface. Runs on the user's own computer and answers only the browser that was let in."""

from __future__ import annotations

import logging
import re
import secrets
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs, quote

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, StrictUndefined, pass_context
from jinja2.runtime import Context
from markupsafe import Markup, escape
from starlette.datastructures import FormData, Headers, MutableHeaders
from starlette.requests import ClientDisconnect

from rpf import __version__, i18n
from rpf.engine import Engine, adapter_factory, missing_for
from rpf.importer import Importer, incoming
from rpf.llm.gateway import Paused
from rpf.llm.providers import ProviderError
from rpf.models import Report
from rpf.paths import home, log_file
from rpf.report import figures
from rpf.report.words import OVERALL, Words, address, source_line, split_quote
from rpf.settings import (
    GITHUB_KEY,
    REDDIT_ID,
    REDDIT_SECRET,
    Settings,
    load_settings,
    local_secret,
    save_settings,
)
from rpf.sources import places
from rpf.sources.demo import demo_request
from rpf.sources.forums import usable
from rpf.web import forms, views

log = logging.getLogger("rpf")

HERE = Path(__file__).parent
COOKIE = "rpf_ui"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
RUN_ID = re.compile(r"[0-9a-f]{12}")
SECURITY_HEADERS = {
    # Nothing is loaded from other sites, and nothing inline is run.
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # Links to the forums do not tell where the reader came from. Posts within the app keep their origin.
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
}


class Guard:
    """Lets in only the user's own browser: right host name, right cookie, and no posts from other sites."""

    def __init__(self, app: Any, port: int, code: str):
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.code = code
        self.cookie = local_secret("ui_token")

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return

        async def with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        refused = self._refuse(scope)
        await (refused or self.app)(scope, receive, with_headers)

    def _refuse(self, scope: Any) -> Response | None:
        headers = Headers(scope=scope)
        path = scope["path"]
        # A foreign page can point its own host name at this computer. The name gives it away.
        if headers.get("host", "").lower() not in self.hosts:
            return Response("Wrong host name", 421, media_type="text/plain")
        if path == "/open":
            return self._let_in(parse_qs(scope["query_string"].decode("latin-1")).get("code", [""])[0])
        if path == "/alive" or path.startswith("/static/"):
            return None
        if not secrets.compare_digest(Request(scope).cookies.get(COOKIE, "").encode(), self.cookie.encode()):
            return _closed_door()
        if scope["method"] not in SAFE_METHODS:
            origin, site = headers.get("origin"), headers.get("sec-fetch-site")
            same = origin is not None and origin.lower() in {f"http://{h}" for h in self.hosts}
            if not same or site not in (None, "same-origin"):
                return Response("Request from another site", 403, media_type="text/plain")
        return None

    def _let_in(self, code: str) -> Response:
        if not secrets.compare_digest(code.encode(), self.code.encode()):
            return _closed_door()
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, self.cookie, max_age=365 * 86400, httponly=True, samesite="strict")
        return response


def _closed_door() -> Response:
    return HTMLResponse((HERE / "templates" / "closed.html").read_text(encoding="utf-8"), 403)


@pass_context
def _plain(context: Context, value: Any) -> Any:
    """A number as the user would type it: 2.5, or 2,5 in Swedish."""
    if not isinstance(value, float):
        return value
    text = f"{value:g}"
    return text.replace(".", ",") if context["lang"] == "sv" else text


def _prose(text: str) -> Markup:
    """Running text in which a date is never broken over two lines."""
    return Markup(re.sub(r"\d{4}-\d\d-\d\d", r'<span class="nowrap">\g<0></span>', str(escape(text))))


async def _form(request: Request) -> FormData:
    return await request.form(max_files=0, max_fields=2000)


Form = Annotated[FormData, Depends(_form)]


def create_app(engine: Engine, port: int, code: str) -> FastAPI:
    importer = Importer(engine.app)
    db, keys = engine.app, engine.keys

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.close()

    app = FastAPI(title="Reddit Problem Finder", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Guard, port=port, code=code)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    templates = Environment(
        loader=FileSystemLoader(HERE / "templates"), autoescape=True, undefined=StrictUndefined,
        trim_blocks=True, lstrip_blocks=True,
    )  # fmt: skip
    templates.filters.update(plain=_plain, prose=_prose)
    templates.globals.update(
        version=__version__,
        split_quote=split_quote,
        address=address,
        source_line=source_line,
        fig=figures,
        OVERALL=OVERALL,
    )

    # Helpers -----------------------------------------------------------------------------------------------

    def language(request: Request) -> str:
        chosen = load_settings(db).language
        if chosen:
            return chosen
        # The browser's list comes in order of preference.
        wanted = [part.strip()[:2].lower() for part in request.headers.get("accept-language", "").split(",")]
        return next((w for w in wanted if w in i18n.LANGS), "en")

    def page(request: Request, name: str, status: int = 200, **values: Any) -> HTMLResponse:
        lang = language(request)
        running = db.value("SELECT COUNT(*) FROM runs WHERE status IN ('queued','running')", default=0)
        path = request.url.path
        if request.method == "POST":  # A form with an error. The menu needs the page that the form belongs to.
            path = {"analyses": "/", "settings": "/settings", "data": "/data"}.get(path.split("/")[1], "/")
        html = templates.get_template(name).render(
            lang=lang, t=i18n.translator(lang), running=running, path=path, **values
        )
        return HTMLResponse(html, status)

    def go(url: str) -> RedirectResponse:
        return RedirectResponse(url, 303)

    def not_found(request: Request) -> HTMLResponse:
        return page(request, "missing.html", 404)

    @app.exception_handler(404)
    def _missing(request: Request, _: Exception) -> Response:
        return not_found(request)

    @app.exception_handler(500)
    def _broken(request: Request, exc: Exception) -> Response:
        log.error("Page failed: %s", request.url.path, exc_info=exc)
        return page(request, "broken.html", 500, log_file=str(log_file()))

    # New analysis ------------------------------------------------------------------------------------------

    def price(settings: Settings, values: dict[str, Any], lang: str) -> dict[str, Any] | None:
        # The subject is not needed for the price, and is often still empty when the first price is shown.
        filled = {"problem": "The price of an analysis", "area": "Any area"}
        wanted, _, _ = forms.read_request(filled, {**values, "include_subs": "", "sub_mode": "auto"})
        return views.cost_estimate(db, settings, wanted, lang) if wanted else None

    def form_page(request: Request, values: dict[str, Any], errors: dict[str, str], status: int = 200) -> HTMLResponse:
        settings, lang = load_settings(db), language(request)
        ref = settings.model_ref("bulk")
        # An earlier analysis may have read a source that is off now. No choice at all means every source.
        values = {**values, "sources": [s for s in values["sources"] if s in usable(settings, keys)]}
        return page(
            request, "new.html", status, v=values, errors=errors, datasets=views.datasets(db, lang),
            cost=price(settings, values, lang), sources=views.sources(settings, keys, lang),
            source_names=views.source_names(settings, keys, lang),
            provider={"id": ref.provider_id, "name": ref.provider.name, "terms": ref.provider.terms_url,
                      "note": ref.provider.data_note.get(lang, "")},
            has_key=bool(keys.get(ref.provider_id))
            or (ref.provider.kind == "anthropic" and settings.use_ant_login),
            has_consent=ref.provider_id in settings.consents,
            first_time=not db.value("SELECT COUNT(*) FROM runs", default=0), example_people=views.EXAMPLE_PEOPLE,
        )  # fmt: skip

    @app.get("/", response_class=HTMLResponse)
    def new(request: Request) -> Response:
        values = forms.defaults(db, load_settings(db), language(request))
        earlier = request.query_params.get("from", "")
        if RUN_ID.fullmatch(earlier) and (source := engine.request(earlier)):
            values.update(forms.from_request(source))
        if request.query_params.get("mode") in ("validate", "discover"):
            values["mode"] = request.query_params["mode"]
        return form_page(request, values, {})

    @app.post("/analyses")
    def create(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        base = forms.defaults(db, settings, language(request))
        wanted, values, errors = forms.read_request(form, base)
        provider_id = settings.model_ref("bulk").provider_id
        if form.get("consent") == provider_id:
            settings.consents[provider_id] = time.time()
            save_settings(db, settings)
        if wanted is None:
            return form_page(request, values, errors, 422)
        for code in missing_for(db, wanted, keys):
            errors.setdefault(forms.FIELD_OF[code], code)
        if errors:
            return form_page(request, values, errors, 422)
        run_id = engine.create(wanted)
        engine.start(run_id)
        return go(f"/analyses/{run_id}")

    @app.post("/estimate", response_class=HTMLResponse)
    def estimate(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        _, values, _ = forms.read_request(form, forms.defaults(db, settings, language(request)))
        return page(request, "_estimate.html", cost=price(settings, values, language(request)))

    @app.post("/demo")
    def demo(request: Request, form: Form) -> Response:
        mode = "validate" if form.get("mode") == "validate" else "discover"
        run_id = engine.create(demo_request(mode, language(request)))
        engine.start(run_id)
        return go(f"/analyses/{run_id}")

    # Analyses ----------------------------------------------------------------------------------------------

    @app.get("/analyses", response_class=HTMLResponse)
    def runs(request: Request) -> Response:
        lang = language(request)
        return page(request, "runs.html", runs=views.runs(db, lang), spent=views.spending(db, lang))

    @app.get("/analyses/{run_id}", response_class=HTMLResponse)
    def run(request: Request, run_id: str) -> Response:
        state = views.progress(engine, run_id, language(request))
        if state is None:
            return not_found(request)
        report = None if state["active"] else engine.report(run_id)
        if report is None:
            return page(request, "run.html", run=state, log_file=str(log_file()))
        return page(
            request, "report.html", run=state, r=report, w=Words(report), log_file=str(log_file()),
            has_more=bool(report.more or report.weak),
        )  # fmt: skip

    @app.get("/analyses/{run_id}/progress", response_class=HTMLResponse)
    def progress(request: Request, run_id: str) -> Response:
        state = views.progress(engine, run_id, language(request))
        if state is None:
            return not_found(request)
        response = page(request, "_progress.html", run=state)
        # Tells the script to load the whole page again, now that there is a report or a message to show.
        response.headers["X-Active"] = "1" if state["active"] else "0"
        return response

    @app.post("/analyses/{run_id}/stop")
    def stop(run_id: str) -> Response:
        engine.cancel(run_id)
        return go(f"/analyses/{run_id}")

    @app.post("/analyses/{run_id}/resume")
    def resume(run_id: str, form: Form) -> Response:
        if raw := forms.number(str(form.get("budget_usd", ""))):
            try:
                engine.set_budget(run_id, float(raw))
            except ValueError:
                return go(f"/analyses/{run_id}")
        engine.start(run_id)
        return go(f"/analyses/{run_id}")

    @app.post("/analyses/{run_id}/delete")
    def delete(run_id: str) -> Response:
        engine.delete(run_id)
        return go("/analyses")

    @app.get("/analyses/{run_id}/report.{kind}")
    def download(request: Request, run_id: str, kind: str) -> Response:
        report = engine.report(run_id) if RUN_ID.fullmatch(run_id) else None
        if report is None or kind not in WRITERS:
            return not_found(request)
        media, write = WRITERS[kind]
        name = file_name(report, kind)
        disposition = f"attachment; filename=\"report.{kind}\"; filename*=UTF-8''{quote(name)}"
        return Response(write(report), media_type=media, headers={"Content-Disposition": disposition})

    # Material ----------------------------------------------------------------------------------------------

    @app.get("/data", response_class=HTMLResponse)
    def data(request: Request) -> Response:
        return data_page(request, {})

    def data_page(
        request: Request, errors: dict[str, str], status: int = 200, typed: FormData | None = None
    ) -> HTMLResponse:
        found = views.datasets(db, language(request))
        return page(
            request, "data.html", status, datasets=found, errors=errors, typed=typed or {},
            importing=any(d["status"] == "importing" for d in found),
        )  # fmt: skip

    @app.get("/data/list", response_class=HTMLResponse)
    def data_list(request: Request) -> Response:
        found = views.datasets(db, language(request))
        response = page(request, "_datasets.html", datasets=found)
        response.headers["X-Active"] = "1" if any(d["status"] == "importing" for d in found) else "0"
        return response

    @app.post("/data/upload")
    async def upload(request: Request) -> Response:
        """Take one file straight to disk. The body is the file itself, so its size does not matter for memory."""
        lang = language(request)
        size = int(request.headers.get("content-length") or 0)
        folder = incoming()
        if size > shutil.disk_usage(folder).free * 0.4:
            # The copy and the imported data must both fit.
            return JSONResponse({"error": i18n.text(lang, "import.disk_full")}, 507)
        name = uuid.uuid4().hex
        target = folder / name
        try:
            with target.open("wb") as out:
                async for chunk in request.stream():
                    out.write(chunk)
        except (OSError, ClientDisconnect):
            target.unlink(missing_ok=True)
            return JSONResponse({"error": i18n.text(lang, "import.upload_broken")}, 500)
        return JSONResponse({"id": name})

    @app.post("/data/import")
    def start_import(request: Request, form: Form) -> Response:
        errors: dict[str, str] = {}
        files: list[tuple[Path, str]] = []
        own = bool(form.get("upload"))
        if own:
            for entry in form.getlist("upload"):
                file_id, _, name = str(entry).partition(":")
                path = incoming() / file_id
                if re.fullmatch(r"[0-9a-f]{32}", file_id) and path.exists():
                    files.append((path, name[:200] or "file"))
        else:
            for line in str(form.get("paths", "")).splitlines():
                if line.strip():
                    path = Path(line.strip().strip("\"'")).expanduser()
                    files.append((path, path.name))
                    if not path.is_file():
                        errors["paths"] = "path_missing"
        if not files:
            errors["paths"] = "no_file"
        if not form.get("rights"):
            errors["rights"] = "rights_missing"
        # The files name their forums the way Reddit does.
        subs = [places.subreddit(name) for name in places.split(str(form.get("subs", "")))]
        if not all(subs):
            errors["subs"] = "bad_name_in_file"
        if errors:
            return data_page(request, errors, 422, form)
        importer.start(files, subs, own)
        return go("/data")

    @app.post("/data/{dataset_id}/delete")
    def delete_data(dataset_id: str) -> Response:
        if db.one("SELECT 1 FROM datasets WHERE id=? AND kind='files'", (dataset_id,)):
            importer.delete(dataset_id)
        return go("/data")

    # Settings ----------------------------------------------------------------------------------------------

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request) -> Response:
        return show_settings(request, load_settings(db), {})

    def show_settings(
        request: Request, settings: Settings, errors: dict[str, str], status: int = 200, typed: FormData | None = None
    ) -> HTMLResponse:
        lang = language(request)
        saved, tested = request.query_params.get("saved", ""), request.query_params.get("tested", "")
        return page(
            request, "settings.html", status, s=settings, errors=errors, typed=typed or {}, saved=saved, tested=tested,
            providers=views.providers(db, settings, keys, lang), sources=views.source_settings(settings, keys, lang),
            checked=settings.registry().checked, folder=str(home()),
        )  # fmt: skip

    def refuse(request: Request, settings: Settings, field: str, code: str, form: FormData) -> HTMLResponse:
        return show_settings(request, settings, {field: code}, 422, form)

    @app.post("/settings/ai")
    def save_ai(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        chosen = str(form.get("provider", ""))
        provider = settings.registry().providers.get(chosen)
        if provider is None:
            return refuse(request, settings, "provider", "bad_value", form)
        settings.provider = chosen
        for role in ("bulk", "strong"):
            wanted = str(form.get(f"{role}_{chosen}", ""))
            setattr(settings, f"{role}_model", wanted if wanted in provider.models else "")
        if provider.kind == "anthropic":
            settings.use_ant_login = bool(form.get("use_ant_login"))
        if form.get(f"consent_{chosen}"):
            settings.consents.setdefault(chosen, time.time())
        else:
            settings.consents.pop(chosen, None)
        save_settings(db, settings)
        if key := str(form.get(f"key_{chosen}", "")).strip():
            if re.search(r"\s", key) or len(key) < 8:
                return refuse(request, settings, f"key_{chosen}", "bad_key", form)
            keys.set(chosen, key)
        return test_key(chosen) if form.get("test") else go("/settings?saved=ai#ai")

    def test_key(provider_id: str) -> Response:
        """Ask the provider if the key is valid. Costs nothing."""
        settings = load_settings(db)
        try:
            adapter = adapter_factory(settings, keys)(provider_id)
            try:
                result = "ok" if adapter.check_key() else "unknown"
            finally:
                adapter.close()
        except Paused:
            result = "no_key"
        except ProviderError as exc:
            result = exc.kind if exc.kind in ("auth", "credit", "permission", "network", "timeout") else "server"
        return go(f"/settings?tested={result}#ai")

    @app.post("/settings/key/delete")
    def delete_key(form: Form) -> Response:
        name = str(form.get("name", ""))
        part = "sources" if name in (GITHUB_KEY, REDDIT_ID, REDDIT_SECRET) else "ai"
        if part == "sources" or name in load_settings(db).registry().providers:
            keys.delete(name)
        return go(f"/settings?saved={part}#{part}")

    @app.post("/settings/limits")
    def save_limits(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        try:
            budget = float(forms.number(str(form.get("budget_usd", ""))))
            calls = int(forms.number(str(form.get("parallel_calls", ""))))
            changed = Settings.model_validate({**settings.model_dump(), "budget_usd": budget, "parallel_calls": calls})
            limits = forms.read_limits(form)
        except ValueError:
            return refuse(request, settings, "limits", "bad_limit", form)
        if budget <= 0:
            return refuse(request, settings, "limits", "bad_limit", form)
        provider_id = settings.model_ref("bulk").provider_id
        builtin = Settings(custom=settings.custom).registry().providers[provider_id].limits
        changed.limits.pop(provider_id, None)
        if limits != builtin:
            changed.limits[provider_id] = limits
        save_settings(db, changed)
        return go("/settings?saved=limits#limits")

    @app.post("/settings/custom")
    def save_custom(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        try:
            settings.custom = forms.read_custom(form)
        except ValueError as exc:
            return refuse(request, settings, "custom", str(exc), form)
        if settings.custom is None and settings.provider == "custom":
            settings.provider = "anthropic"
        # A new address is a new recipient, so an earlier consent does not cover it.
        settings.consents.pop("custom", None)
        save_settings(db, settings)
        return go("/settings?saved=custom#custom")

    @app.post("/settings/sources")
    def save_sources(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        # Reddit's switch cannot be used until Reddit is connected. Then what was chosen before still holds.
        shown, on = form.getlist("shown"), form.getlist("on")
        off = [s for s in places.SOURCES if (s not in on if s in shown else s in settings.sources_off)]
        settings.sources_off = off
        settings.reddit_rights_confirmed = (
            (settings.reddit_rights_confirmed or time.time()) if form.get("rights") else None
        )
        save_settings(db, settings)
        for name, field in ((GITHUB_KEY, "github_key"), (REDDIT_ID, "client_id"), (REDDIT_SECRET, "client_secret")):
            if value := str(form.get(field, "")).strip():
                if re.search(r"\s", value) or len(value) < 8:
                    return refuse(request, settings, field, "bad_key", form)
                keys.set(name, value)
        return go("/settings?saved=sources#sources")

    @app.post("/settings/privacy")
    def save_privacy(request: Request, form: Form) -> Response:
        settings = load_settings(db)
        days = forms.number(str(form.get("api_cache_days", "")))
        if not days.isdigit() or int(days) > 30:
            return refuse(request, settings, "privacy", "bad_days", form)
        settings.api_cache_days, settings.keep_texts = int(days), bool(form.get("keep_texts"))
        save_settings(db, settings)
        return go("/settings?saved=privacy#privacy")

    @app.post("/language")
    def set_language(form: Form) -> Response:
        settings = load_settings(db)
        if form.get("language") in i18n.LANGS:
            settings.language = form["language"]  # type: ignore[assignment]
            save_settings(db, settings)
        back = str(form.get("back", "/"))
        # Only an address within the app.
        return go(back if re.fullmatch(r"/(?!/)[A-Za-z0-9/_-]*", back) else "/")

    @app.get("/alive")
    def alive() -> Response:
        return JSONResponse({"app": "reddit-problem-finder", "version": __version__})

    app.state.importer = importer
    return app


def _pdf(report: Report) -> bytes:
    from rpf.report.pdf import pdf

    return pdf(report)


def _markdown(report: Report) -> str:
    from rpf.report.markdown import markdown

    return markdown(report)


WRITERS = {
    "pdf": ("application/pdf", _pdf),
    "md": ("text/markdown; charset=utf-8", _markdown),
    "json": ("application/json", lambda report: report.model_dump_json(indent=1)),
}


def file_name(report: Report, kind: str) -> str:
    """The title and the date, without characters that file systems refuse."""
    title = re.sub(r"[^\w -]", "", report.title).strip()[:80] or "report"
    mark = "DEMO " if report.demo else ""
    return f"{mark}{title} {report.created[:10]}.{kind}"
