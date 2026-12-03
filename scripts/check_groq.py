"""Groq API connectivity, model availability, and minimal LLM inference check."""

import sys
import time

from groq import AuthenticationError, Groq, GroqError

from voxguard.core.config import get_settings


def main() -> int:
    """Validate Groq auth, model IDs, and minimal inference on configured LLM."""
    settings = get_settings()
    if not settings.has_groq_api_key or settings.groq_api_key is None:
        print("GROQ_API_KEY is not set; skipping Groq API connectivity check.")
        return 0

    client = Groq(api_key=settings.groq_api_key.get_secret_value())
    try:
        models_page = client.models.list()
    except AuthenticationError as exc:
        print(f"Groq authentication failed: {exc}")
        return 1
    except GroqError as exc:
        print(f"Groq API error during model listing: {exc}")
        return 1

    available_ids = {model.id for model in models_page.data if model.id}
    expected_models = (settings.groq_llm_model, settings.groq_stt_model)
    missing = [model_id for model_id in expected_models if model_id not in available_ids]

    print(f"Groq authentication succeeded ({len(available_ids)} models returned).")
    for model_id in expected_models:
        status = "AVAILABLE" if model_id in available_ids else "MISSING"
        print(f"  - {model_id}: {status}")

    if missing:
        print(f"Configured models not found: {', '.join(missing)}")
        print(f"Available model IDs: {', '.join(sorted(available_ids))}")
        return 1

    started = time.perf_counter()
    try:
        completion = client.chat.completions.create(
            model=settings.groq_llm_model,
            messages=[{"role": "user", "content": "Reply with OK"}],
            max_tokens=64,
            temperature=0.0,
        )
    except GroqError as exc:
        print(f"Groq inference check failed for {settings.groq_llm_model}: {exc}")
        return 1

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    reply = (completion.choices[0].message.content or "").strip() if completion.choices else ""
    usage = completion.usage
    prompt_tokens = usage.prompt_tokens if usage else None
    completion_tokens = usage.completion_tokens if usage else None
    print(
        f"Groq minimal inference succeeded on {settings.groq_llm_model} in {elapsed_ms} ms "
        f"(reply={reply!r}, prompt_tokens={prompt_tokens}, completion_tokens={completion_tokens})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
