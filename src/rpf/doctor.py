"""`rpf doctor`: is everything in place? Each check tells what is wrong and what to do about it."""

from __future__ import annotations

import os
import platform
import shutil
from collections.abc import Callable, Iterator
from typing import Literal

from rpf import __version__, i18n, paths
from rpf.db import Db
from rpf.embed import MODELS, ModelUnavailable, get_embedder, is_downloaded
from rpf.engine import adapter_factory
from rpf.llm.gateway import Paused
from rpf.llm.providers import ProviderError
from rpf.settings import REDDIT_ID, REDDIT_SECRET, KeyStore, Settings

# ok, note: works but worth knowing, bad: must be fixed before an analysis can run
State = Literal["ok", "note", "bad"]
MB = 1024 * 1024


def checks(
    app: Db, settings: Settings, keys: KeyStore, lang: str, download: bool = False
) -> Iterator[tuple[State, str]]:
    t = i18n.translator(lang)
    yield "ok", t("doctor.version", app=__version__, python=platform.python_version(), system=platform.system())
    yield _folder(t)
    fine = app.value("PRAGMA quick_check") == "ok"
    yield ("ok", t("doctor.database")) if fine else ("bad", t("doctor.database.damaged", path=app.path))
    yield _key(settings, keys, t)
    yield from _sentence_models(t, download)
    yield _reddit(settings, keys, t)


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
    for kind in ("sentence", "sentence-multi"):
        name, size = MODELS[kind]
        if not is_downloaded(kind):
            if not download:
                yield "note", t("doctor.model.later", use=t(f"doctor.use.{kind}"), size=size)
                continue
            try:
                get_embedder(kind)
            except ModelUnavailable:
                yield "bad", t("doctor.model.failed", use=t(f"doctor.use.{kind}"))
                continue
        yield "ok", t("doctor.model", use=t(f"doctor.use.{kind}"), name=name)


def _reddit(settings: Settings, keys: KeyStore, t: Callable[..., str]) -> tuple[State, str]:
    client_id, secret = keys.get(REDDIT_ID), keys.get(REDDIT_SECRET)
    if not client_id or not secret:
        return "note", t("doctor.reddit.none")
    from rpf.sources.reddit_api import RedditReader

    try:
        RedditReader(client_id, secret).check_key()
    except Paused as stop:
        return "bad", f"{t(f'pause.{stop.reason}.title')}. {t(f'pause.{stop.reason}.text')}"
    return "ok", t("doctor.reddit")
