"""`rpf doctor`: is everything in place? Each check tells what is wrong and what to do about it."""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from rpf import __version__, i18n, paths
from rpf.db import Db
from rpf.embed import MODELS, ModelUnavailable, get_embedder, is_downloaded
from rpf.engine import adapter_factory
from rpf.llm.gateway import Paused
from rpf.llm.providers import ProviderError
from rpf.settings import REDDIT_ID, REDDIT_SECRET, KeyStore, Settings
from rpf.sources import forums, places
from rpf.sources.reader import Reader
from rpf.sources.web import Closed, Down, Web

# ok, note: works but worth knowing, bad: must be fixed before an analysis can run
State = Literal["ok", "note", "bad"]
MB = 1024 * 1024


def checks(
    app: Db, settings: Settings, keys: KeyStore, lang: str, download: bool = False, web: Web | None = None
) -> Iterator[tuple[State, str]]:
    t = i18n.translator(lang)
    yield "ok", t("doctor.version", app=__version__, python=platform.python_version(), system=platform.system())
    yield _folder(t)
    fine = app.value("PRAGMA quick_check") == "ok"
    yield ("ok", t("doctor.database")) if fine else ("bad", t("doctor.database.damaged", path=app.path))
    yield _key(settings, keys, t)
    yield from _sentence_models(t, download)
    with contextlib.closing(web or Web(tries=1)) as way_out:
        yield from _sources(app, settings, keys, lang, way_out)


def _folder(t: Callable[..., str]) -> tuple[State, str]:
    home = paths.home()
    free = shutil.disk_usage(home).free // MB
    if not os.access(home, os.W_OK):
        return "bad", t("doctor.folder.closed", path=home)
    size = f"{free / 1024:.0f} GB" if free > 1024 else f"{free} MB"
    if free < 1024:
        return "bad" if free < 200 else "note", t("doctor.folder.full", path=home, free=size)
    return "ok", t("doctor.folder", path=home, free=size)


def _key(settings: Settings, keys: KeyStore, t: Callable[..., str]) -> tuple[State, str]:
    ref = settings.model_ref("bulk")
    name = ref.provider.name
    try:
        adapter = adapter_factory(settings, keys)(ref.provider_id)
    except Paused:
        return "bad", t("doctor.key.missing", provider=name)
    try:
        result = "ok" if adapter.check_key() else "unknown"
    except ProviderError as exc:
        result = exc.kind if i18n.has(f"settings.tested.{exc.kind}") else "server"
    finally:
        adapter.close()
    state: State = "ok" if result == "ok" else "note" if result == "unknown" else "bad"
    return state, f"{name}: {t(f'settings.tested.{result}')}"


def _sentence_models(t: Callable[..., str], download: bool) -> Iterator[tuple[State, str]]:
    for kind, source in MODELS.items():
        use = t(f"doctor.use.{kind}")
        if not download and not is_downloaded(kind):
            yield "note", t("doctor.model.later", use=use, size=source.size_mb)
            continue
        try:
            get_embedder(kind)
        except ModelUnavailable as exc:
            yield "bad", t(f"doctor.model.no_{exc.reason}", use=use)
        else:
            yield "ok", t("doctor.model", use=use, name=source.name)


def _sources(app: Db, settings: Settings, keys: KeyStore, lang: str, web: Web) -> Iterator[tuple[State, str]]:
    """One small call to each source, all at the same time."""
    t = i18n.translator(lang)

    def reddit() -> Reader:
        from rpf.sources.reddit_api import RedditReader

        return RedditReader(keys.get(REDDIT_ID) or "", keys.get(REDDIT_SECRET) or "")

    readers = forums.open_sources(app, forums.usable(settings, keys), keys, web, reddit).readers

    def trouble(source: str) -> str:
        try:
            readers[source].check()
        except (Closed, Down, Paused) as exc:
            return forums.REASONS.get(exc.reason, exc.reason)
        return ""

    with ThreadPoolExecutor(len(places.SOURCES)) as pool:
        found = dict(zip(readers, pool.map(trouble, readers), strict=True))
    # An analysis does without a source that is down, as long as there is another.
    state: State = "note" if "" in found.values() else "bad"
    for source in places.SOURCES:
        name = places.catalogue()["sources"][source]["name"][lang]
        if source not in found:
            off = source in settings.sources_off
            yield "note", t("doctor.source.off", name=name) if off else t("doctor.reddit.none")
        elif reason := found[source]:
            yield state, t("doctor.source.no", name=name, reason=t(f"reason.{reason}"))
        else:
            yield "ok", t("doctor.source", name=name)
