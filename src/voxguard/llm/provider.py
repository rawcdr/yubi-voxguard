"""LLM-as-a-Judge provider abstraction and Groq implementation."""

import json
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol
from uuid import UUID

from groq import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    Groq,
    GroqError,
    InternalServerError,
    RateLimitError,
)
from pydantic import ValidationError

from voxguard.core.exceptions import SemanticEvaluationError
from voxguard.domain.models import ConversationTurn
from voxguard.domain.policy import PolicyDefinition
from voxguard.llm.prompts import build_judge_messages
from voxguard.llm.schemas import LLMJudgeRawResult, LLMJudgeResponseRaw


class LLMJudgeProvider(Protocol):
    """Protocol for pluggable LLM semantic safety evaluators."""

    provider_name: str
    model_name: str

    def evaluate(
        self,
        *,
        call_id: UUID,
        turns: Sequence[ConversationTurn],
        policies: Sequence[PolicyDefinition],
        prompt_version: str,
    ) -> LLMJudgeRawResult:
        """Evaluate conversation turns against active policies and return structured JSON."""
        ...


def _extract_message_content(completion: Any) -> str:
    choices = getattr(completion, "choices", None)
    if isinstance(completion, dict):
        choices = completion.get("choices")
    if not choices:
        raise SemanticEvaluationError(
            "LLM provider returned empty choices",
            error_category="malformed_response",
        )
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
    content = (
        message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
    )
    if not isinstance(content, str) or not content.strip():
        raise SemanticEvaluationError(
            "LLM provider returned empty message content",
            error_category="malformed_response",
        )
    return content.strip()


class GroqLLMJudgeProvider:
    """Groq chat-completions LLM-as-a-Judge implementation with bounded transient retries."""

    provider_name: str = "groq"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        max_transcript_chars: int = 24000,
        client_factory: Callable[[str, float], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key.strip() if api_key else None
        self.model_name = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_transcript_chars = max_transcript_chars
        self._client_factory = client_factory or (
            lambda key, timeout: Groq(api_key=key, timeout=timeout, max_retries=0)
        )
        self._sleep = sleep_fn

    def evaluate(
        self,
        *,
        call_id: UUID,
        turns: Sequence[ConversationTurn],
        policies: Sequence[PolicyDefinition],
        prompt_version: str,
    ) -> LLMJudgeRawResult:
        """Send bounded, prompt-injection-resistant evaluation request to Groq."""
        if not self._api_key:
            raise SemanticEvaluationError(
                "GROQ_API_KEY is not configured for LLM semantic evaluation",
                error_category="missing_credentials",
            )

        system_prompt, user_prompt = build_judge_messages(
            turns=turns,
            policies=policies,
            prompt_version=prompt_version,
            max_transcript_chars=self._max_transcript_chars,
        )

        client = self._client_factory(self._api_key, self._timeout_seconds)
        raw_content = self._execute_with_retries(
            client=client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
        parsed = self._parse_structured_json(raw_content)

        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=parsed,
        )

    def _execute_with_retries(
        self,
        *,
        client: Any,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                completion = client.chat.completions.create(
                    model=self.model_name,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=self._temperature,
                    max_tokens=self._max_tokens,
                )
                return _extract_message_content(completion)
            except SemanticEvaluationError:
                raise
            except AuthenticationError as exc:
                raise SemanticEvaluationError(
                    "Groq LLM authentication failed",
                    error_category="auth_failed",
                ) from exc
            except BadRequestError as exc:
                raise SemanticEvaluationError(
                    "Groq LLM rejected the evaluation request",
                    error_category="bad_request",
                ) from exc
            except RateLimitError as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise SemanticEvaluationError(
                    "Groq LLM rate limit exceeded",
                    error_category="rate_limited",
                ) from exc
            except (APITimeoutError, TimeoutError) as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise SemanticEvaluationError(
                    "Groq LLM evaluation timed out",
                    error_category="timeout",
                ) from exc
            except (APIConnectionError, InternalServerError) as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise SemanticEvaluationError(
                    "Groq LLM service temporarily unavailable",
                    error_category="upstream_unavailable",
                ) from exc
            except GroqError as exc:
                raise SemanticEvaluationError(
                    "Groq LLM upstream error",
                    error_category="upstream_error",
                ) from exc

        raise SemanticEvaluationError(
            "Groq LLM failed after bounded retries",
            error_category="upstream_error",
        )

    @staticmethod
    def _parse_structured_json(raw_content: str) -> LLMJudgeResponseRaw:
        try:
            data = json.loads(raw_content)
        except json.JSONDecodeError as exc:
            raise SemanticEvaluationError(
                "LLM provider returned malformed JSON",
                error_category="malformed_response",
            ) from exc

        try:
            return LLMJudgeResponseRaw.model_validate(data)
        except ValidationError as exc:
            raise SemanticEvaluationError(
                "LLM JSON output failed strict structured-output validation",
                error_category="malformed_response",
            ) from exc
