"""Known providers and models: prices, limits and data terms. Loaded from resources/models.yaml."""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field

from rpf.paths import resource

Role = Literal["bulk", "strong"]


class Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")
    name: str
    price_in: float = Field(alias="in", ge=0)
    price_out: float = Field(alias="out", ge=0)
    price_cached: float | None = Field(None, alias="cached", ge=0)
    context: int = Field(gt=0)
    max_out: int = Field(gt=0)
    long_above: int | None = None
    long_in: float | None = None
    long_out: float | None = None
    effort: bool = True
    refusal_fallback: bool = False

    def cost(self, tokens_in: int, tokens_out: int, cached: int = 0, written: int = 0) -> float:
        """Price in USD. `tokens_in` includes the parts read from (cached) and written to the prompt cache."""
        price_in, price_out = self.price_in, self.price_out
        if self.long_above and tokens_in > self.long_above:
            price_in, price_out = self.long_in or price_in, self.long_out or price_out
        price_cached = price_in if self.price_cached is None else min(self.price_cached, price_in)
        fresh = max(tokens_in - cached, 0)
        # Claude bills a cache write at 1.25 times the input price. Other providers report no writes.
        total = fresh * price_in + cached * price_cached + 0.25 * written * price_in + tokens_out * price_out
        return total / 1_000_000


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rpm: int | None = None
    rpd: int | None = None
    tpm: int | None = None
    tpd: int | None = None


class Provider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: Literal["anthropic", "openai", "simulated"]
    base_url: str = ""
    key_env: str = ""
    key_url: str = ""
    terms_url: str = ""
    price_url: str = ""
    # A free address that only answers a valid key. Empty when the provider is not known to have one.
    check_path: str = ""
    trains: Literal["no", "free_tier", "depends", "unknown"] = "unknown"
    free_start: bool = False
    data_note: dict[str, str] = {}
    token_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    openrouter_routing: bool = False
    limits: Limits = Limits()
    bulk: str = ""
    strong: str = ""
    models: dict[str, Model]


class Registry(BaseModel):
    checked: str
    providers: dict[str, Provider]

    def model(self, provider: str, model: str) -> Model:
        try:
            return self.providers[provider].models[model]
        except KeyError:
            raise KeyError(f"Unknown model {provider}:{model}") from None


@lru_cache(maxsize=1)
def builtin_registry() -> Registry:
    with resource("models.yaml").open(encoding="utf-8") as fh:
        return Registry.model_validate(yaml.safe_load(fh))


def check_external_url(url: str) -> str:
    """Accept only addresses outside this computer and its local network.

    The app must never run language models locally, and a key must not be sent over plain http.
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        raise ValueError("url_not_https")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")) or "." not in host:
        raise ValueError("url_not_external")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ValueError("url_not_external")
    if parts.username or parts.password:
        raise ValueError("url_has_credentials")
    return url.strip().rstrip("/")
