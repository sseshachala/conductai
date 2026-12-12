"""Provider resolution + governed fallback for Lens LLM calls.

Every attempt, primary or fallback, is a call the caller routes through
`guarded_client_call` / `guarded_client_stream`, so the same Guard policy
engine, spend caps and audit apply to the fallback provider.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import structlog

from app.modules.glens import llm_constants as C
from app.modules.glens.llm_errors import LensConfigError, classify_exception

log = structlog.get_logger(__name__)


@dataclass
class LlmConfig:
    client: Any
    provider: str
    model: str


def load_provider_key(executor, provider: str) -> str:
    """Read `{provider}.api_key` from the workspace vault (selected environment).

    Raises LensConfigError with a user-safe message when missing/unreadable."""
    from app.core.credentials import get_credential
    from app.modules.glens.vault_settings import selected_environment

    api_key = None
    environment_id = selected_environment(executor.db, executor.workspace_id)
    if executor.db and executor.workspace_id:
        try:
            creds = get_credential(executor.db, executor.workspace_id, provider, environment_id=environment_id)
            api_key = creds.get("api_key")
        except Exception:
            raise LensConfigError(
                f"Lens could not read the {provider} credential from Vault. "
                "Ask a workspace administrator to check the credential configuration."
            ) from None
    if not isinstance(api_key, str) or not api_key.strip():
        raise LensConfigError(
            f"Lens has no {provider} API key. Add {provider}.api_key in Settings > Vault "
            "in the Vault selected in Lens settings (Default when none is selected)."
        )
    return api_key


def fallback_providers(executor, tried: list[str]) -> list[tuple[str, str]]:
    """Ordered (provider, model) candidates with a tier model for Lens's routing tier."""
    from app.runtime.model_router import _KNOWN_PROVIDERS, _load_primitives, _normalise_tier

    try:
        _, tier_map = _load_primitives(executor.db, executor.workspace_id)
    except Exception:
        log.warning("glens.llm_fallback.primitives_unavailable")
        return []
    tier = _normalise_tier(C.LENS_ROUTING_PREFERENCE)
    present = [p for p, m in tier_map.items() if p in _KNOWN_PROVIDERS and isinstance(m, dict) and m.get(tier)]
    ordered = [p for p in C.FALLBACK_PROVIDER_ORDER if p in present]
    ordered += sorted(p for p in present if p not in ordered)
    return [(p, tier_map[p][tier]) for p in ordered if p not in tried]


def next_fallback(executor, tried: list[str]) -> LlmConfig | None:
    """First untried provider that has a tier model AND a usable vault key."""
    from app.runtime.llm_client import client_for

    for provider, model in fallback_providers(executor, tried):
        try:
            key = load_provider_key(executor, provider)
        except LensConfigError:
            tried.append(provider)  # no usable key: never retry this provider
            log.debug("glens.llm_fallback.skip_no_key", provider=provider)
            continue
        return LlmConfig(client_for(provider, api_key=key), provider, model)
    return None


class LensLLM:
    """Holds the active provider config for one Lens request and runs calls
    with at-most-one fallback attempt per configured provider."""

    def __init__(self, executor, primary: LlmConfig) -> None:
        self.executor = executor
        self.cfg = primary
        self.tried: list[str] = [primary.provider]
        self.fallback: dict[str, str] | None = None

    def run(self, fn: Callable[[LlmConfig], Any], *, can_fallback: Callable[[], bool] = lambda: True):
        """Run fn(cfg). On a retryable/quota/auth upstream failure, and only
        while `can_fallback()` is true (no partial output / provider-specific
        history yet), switch to the next eligible provider."""
        while True:
            try:
                return fn(self.cfg)
            except Exception as exc:
                category = classify_exception(exc).category
                if category not in C.FALLBACK_CATEGORIES or not can_fallback():
                    raise
                nxt = next_fallback(self.executor, self.tried)
                if nxt is None:
                    raise
                log.warning(
                    "glens.llm_fallback",
                    from_provider=self.cfg.provider, to_provider=nxt.provider, category=category,
                )
                self.fallback = {"from": self.cfg.provider, "to": nxt.provider, "category": category}
                self.executor.llm_fallback = self.fallback
                self.cfg = nxt
                self.tried.append(nxt.provider)
