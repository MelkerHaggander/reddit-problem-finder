"""User settings and secrets. Keys are kept in the system's key store, or in a private file if there is none."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from fpf import paths
from fpf.db import Db
from fpf.llm.gateway import ModelRef
from fpf.llm.registry import Limits, Model, Provider, Registry, Role, builtin_registry, check_external_url

KEYRING_SERVICE = "forum-problem-finder"
# The name that keys were saved under until version 1.3.0.
OLD_SERVICE = "reddit-problem-finder"
REDDIT_ID, REDDIT_SECRET, GITHUB_KEY = "reddit_client_id", "reddit_client_secret", "github_key"
ENV_NAMES = {REDDIT_ID: "REDDIT_CLIENT_ID", REDDIT_SECRET: "REDDIT_CLIENT_SECRET", GITHUB_KEY: "FPF_GITHUB_KEY"}


class CustomProvider(BaseModel):
    """Any other external API that speaks the OpenAI format."""

    name: str = Field(min_length=1, max_length=60)
    base_url: str
    model_id: str = Field(min_length=1, max_length=120)
    price_in: float = Field(ge=0, le=1000)
    price_out: float = Field(ge=0, le=1000)
    context: int = Field(128000, ge=8000, le=10_000_000)
    max_out: int = Field(16000, ge=2000, le=1_000_000)
    limits: Limits = Limits()

    @field_validator("base_url")
    @classmethod
    def _external(cls, value: str) -> str:
        return check_external_url(value)

    def provider(self) -> Provider:
        model = Model(name=self.model_id, price_in=self.price_in, price_out=self.price_out,
                      context=self.context, max_out=self.max_out)  # fmt: skip
        return Provider(
            name=self.name, kind="openai", base_url=self.base_url, limits=self.limits,
            bulk=self.model_id, strong=self.model_id, models={self.model_id: model},
        )  # fmt: skip


class Settings(BaseModel):
    language: Literal["sv", "en"] | None = None
    provider: str = "anthropic"
    bulk_model: str = ""
    strong_model: str = ""
    budget_usd: float = Field(2.0, ge=0, le=1000)
    parallel_calls: int = Field(4, ge=1, le=16)
    keep_texts: bool = False
    api_cache_days: int = Field(2, ge=0, le=30)
    limits: dict[str, Limits] = {}
    custom: CustomProvider | None = None
    use_ant_login: bool = False
    # Provider id -> time when the user accepted that text excerpts are sent there.
    consents: dict[str, float] = {}
    reddit_rights_confirmed: float | None = None
    # Sources that the user has switched off.
    sources_off: list[str] = []

    def registry(self) -> Registry:
        providers = dict(builtin_registry().providers)
        if self.custom:
            providers["custom"] = self.custom.provider()
        for provider_id, limits in self.limits.items():
            if provider_id in providers:
                providers[provider_id] = providers[provider_id].model_copy(update={"limits": limits})
        return Registry(checked=builtin_registry().checked, providers=providers)

    def model_ref(self, role: Role) -> ModelRef:
        registry = self.registry()
        provider_id = self.provider if self.provider in registry.providers else "anthropic"
        provider = registry.providers[provider_id]
        wanted = self.bulk_model if role == "bulk" else self.strong_model
        model_id = wanted if wanted in provider.models else (provider.bulk if role == "bulk" else provider.strong)
        return ModelRef(provider_id, model_id, provider, provider.models[model_id])


def load_settings(app: Db) -> Settings:
    return Settings.model_validate(app.get("settings", {}))


def save_settings(app: Db, settings: Settings) -> None:
    app.set("settings", settings.model_dump())


class KeyStore:
    """Looks in this order: environment variable, the system's key store, private file."""

    def __init__(self, folder: Path | None = None, use_keyring: bool = True):
        self._file = (folder or paths.home() / "secrets") / "keys.json"
        self._keyring = None
        if use_keyring and os.environ.get("FPF_NO_KEYRING", "") != "1":
            with contextlib.suppress(Exception):
                import keyring
                from keyring.backends.fail import Keyring as NoBackend

                if not isinstance(keyring.get_keyring(), NoBackend):
                    self._keyring = keyring

    @staticmethod
    def env_name(name: str) -> str:
        if name in ENV_NAMES:
            return ENV_NAMES[name]
        provider = builtin_registry().providers.get(name)
        return provider.key_env if provider else "FPF_CUSTOM_API_KEY"

    def _read_file(self) -> dict[str, str]:
        try:
            return json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def find(self, name: str) -> tuple[str | None, str]:
        """Returns the key and where it was found: env, keyring, file or an empty string."""
        if value := os.environ.get(self.env_name(name), "").strip():
            return value, "env"
        if self._keyring:
            with contextlib.suppress(Exception):
                if value := self._keyring.get_password(KEYRING_SERVICE, name) or self._take_over(name):
                    return value, "keyring"
        if value := self._read_file().get(name):
            return value, "file"
        return None, ""

    def _take_over(self, name: str) -> str | None:
        """A key that was saved under the app's old name gets the new one."""
        if value := self._keyring.get_password(OLD_SERVICE, name):
            with contextlib.suppress(Exception):
                self._keyring.set_password(KEYRING_SERVICE, name, value)
                self._keyring.delete_password(OLD_SERVICE, name)
        return value

    def get(self, name: str) -> str | None:
        return self.find(name)[0]

    def set(self, name: str, value: str) -> str:
        """Save a key and return where it ended up."""
        value = value.strip()
        if self._keyring:
            with contextlib.suppress(Exception):
                self._keyring.set_password(KEYRING_SERVICE, name, value)
                self._drop_from_file(name)
                return "keyring"
        keys = self._read_file()
        keys[name] = value
        paths.write_private(self._file, json.dumps(keys))
        return "file"

    def delete(self, name: str) -> None:
        if self._keyring:
            for service in (KEYRING_SERVICE, OLD_SERVICE):
                with contextlib.suppress(Exception):
                    self._keyring.delete_password(service, name)
        self._drop_from_file(name)

    def _drop_from_file(self, name: str) -> None:
        keys = self._read_file()
        if keys.pop(name, None) is not None:
            paths.write_private(self._file, json.dumps(keys))


_making_secret = threading.Lock()


def local_secret(name: str) -> str:
    """A random value created once and kept on this computer: the salt for author codes, the UI token."""
    path = paths.home() / "secrets" / name
    # Several sources are read at once, and they must all get the same value.
    with _making_secret:
        with contextlib.suppress(OSError):
            if value := path.read_text(encoding="utf-8").strip():
                return value
        value = secrets.token_urlsafe(32)
        paths.write_private(path, value)
        return value
