"""Claude client and one helper for structured (schema-validated) answers.

Credentials come from the environment: ANTHROPIC_API_KEY, or an `ant auth login`
profile on a developer machine. Nothing here stores bills or prompts.
"""

from __future__ import annotations

import os
from typing import Any

import anthropic
from pydantic import BaseModel

MODEL = os.environ.get("MANTIS_MODEL", "claude-opus-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"

class LLMError(RuntimeError):
    """The model couldn't produce an answer we can use."""


_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(timeout=300.0)
    return _client


def structured[T: BaseModel](
    *,
    schema: type[T],
    system: str,
    content: list[dict[str, Any]],
    effort: str = "medium",
    max_tokens: int = 16000,
) -> T:
    """Ask Claude for an answer that must validate against `schema`.

    `fallbacks: "default"` lets the API re-run a declined request on Anthropic's
    recommended fallback model instead of returning a refusal.
    """
    try:
        response = client().beta.messages.parse(
            model=MODEL,
            max_tokens=max_tokens,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": effort},
            system=system,
            messages=[{"role": "user", "content": content}],
            output_format=schema,
        )
    except TypeError as e:
        # Raised before any request when no credentials are configured at all.
        if "authentication" not in str(e).lower():
            raise
        raise LLMError(
            "No Claude API key is configured. Add ANTHROPIC_API_KEY to .env and restart the API."
        ) from e
    except anthropic.AuthenticationError as e:
        raise LLMError("Claude API credentials are missing or invalid.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Claude API is rate limited right now. Try again shortly.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Couldn't reach the Claude API.") from e

    if response.stop_reason == "refusal":
        raise LLMError("The model declined to process this document.")
    if response.stop_reason == "max_tokens":
        raise LLMError("The answer was cut off (document too long).")
    if response.parsed_output is None:
        raise LLMError("The model's answer didn't match the expected format.")
    return response.parsed_output
