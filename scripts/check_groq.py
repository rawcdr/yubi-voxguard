"""Phase 0 Groq API connectivity and configured model check."""

import sys

from groq import AuthenticationError, Groq, GroqError

from voxguard.core.config import get_settings


def main() -> int:
    """Validate Groq authentication and model availability when GROQ_API_KEY is set."""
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
        print(f"Groq API error during connectivity check: {exc}")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
