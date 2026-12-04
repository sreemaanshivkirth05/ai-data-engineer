"""One place that decides which model answers.

Every feature asks for a client here instead of naming a provider, so changing
provider is a one-line change in .env rather than an edit in fifteen files.

    MODEL_PROVIDER=gemini         free tier, no card (default)
    MODEL_PROVIDER=openai         paid, needs OPENAI_API_KEY
    MODEL_PROVIDER=ollama         runs on your own machine, data never leaves it
    MODEL_PROVIDER=huggingface    hosted inference, needs HF_TOKEN
    MODEL_PROVIDER=deterministic  no model at all; rules-only cleaning

`deterministic` is a real, supported setting, not a misconfiguration: the
cleaner works fully without a model. Analysis and Architecture cannot, so they
get NoModelConfigured and say so rather than failing obscurely.
"""
import os

from .base import LLMClient

DEFAULT_PROVIDER = "gemini"
CHAT_PROVIDERS = ("gemini", "openai", "ollama", "huggingface")


class NoModelConfigured(RuntimeError):
    """Raised when the configured provider deliberately has no model.

    Callers that can work without one catch this and fall back. Callers that
    cannot let it surface — the message tells the user what to set.
    """


def provider_name() -> str:
    return (os.getenv("MODEL_PROVIDER") or DEFAULT_PROVIDER).strip().lower()


def get_client(model=None) -> LLMClient:
    """Return the configured client.

    `model` overrides the provider's default model and is passed through from
    the few agents that pin a specific one. Model names are provider-specific:
    one meant for OpenAI will not be understood by Gemini.
    """
    provider = provider_name()

    if provider == "gemini":
        from .gemini_client import GeminiClient
        return GeminiClient(model=model) if model else GeminiClient()

    if provider == "openai":
        from .openai_client import OpenAIClient
        return OpenAIClient(model=model) if model else OpenAIClient()

    if provider == "ollama":
        from .ollama_client import OllamaClient
        return OllamaClient(model=model) if model else OllamaClient()

    if provider == "huggingface":
        from .huggingface_client import HuggingFaceClient
        return HuggingFaceClient(model=model) if model else HuggingFaceClient()

    if provider == "deterministic":
        raise NoModelConfigured(
            "MODEL_PROVIDER=deterministic runs the cleaner on its rules alone, "
            "with no model. Analysis and Architecture need one: set "
            "MODEL_PROVIDER=gemini and GEMINI_API_KEY in your .env file."
        )

    raise ValueError(
        f"MODEL_PROVIDER={provider!r} is not a provider this project knows. "
        f"Set it to one of {', '.join(CHAT_PROVIDERS)} or deterministic."
    )


__all__ = ["LLMClient", "NoModelConfigured", "get_client",
           "provider_name", "DEFAULT_PROVIDER", "CHAT_PROVIDERS"]
