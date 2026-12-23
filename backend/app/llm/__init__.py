"""LLM providers (spec 9.6). `get_llm()` picks one from LLM_PROVIDER."""

from app.config import get_settings
from app.llm.base import LLMError, LLMProvider


def get_llm() -> LLMProvider:
    """The configured provider: `gemini`, or `fake` (scripted, empty: for local checks only)."""
    settings = get_settings()
    provider = settings.llm_provider.strip().lower()
    if provider == "gemini":
        from app.llm.gemini import GeminiProvider

        return GeminiProvider(settings.llm_model, settings.llm_api_key.get_secret_value())
    if provider == "fake":
        from app.llm.fake import FakeLLM

        return FakeLLM()
    raise LLMError("LLM_PROVIDER is not configured (set it to 'gemini' in .env)")
