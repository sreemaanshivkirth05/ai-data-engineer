"""Check that the configured model actually answers.

    python -m llm.check

Sends one short prompt containing no data of yours — the word "ping" and a
request for one word back — and reports what happened in plain language.

This exists because the provider was written in an environment that cannot
reach Google's API, so the client is tested against a local server replaying
Gemini's documented responses and everything except Google's own behaviour.
This command is the part that has to happen on your machine.
"""
import os
import sys
import time


def main():
    from llm import NoModelConfigured, get_client, provider_name

    provider = provider_name()
    print(f"Provider: {provider}")

    if provider == "gemini" and not (os.getenv("GEMINI_API_KEY")
                                     or os.getenv("GOOGLE_API_KEY")):
        print("\nGEMINI_API_KEY is not set.")
        print("Put it in a .env file in the project root:")
        print("    MODEL_PROVIDER=gemini")
        print("    GEMINI_API_KEY=your-key")
        print("A free key comes from https://aistudio.google.com/apikey")
        return 1

    try:
        client = get_client()
    except NoModelConfigured as reason:
        print(f"\n{reason}")
        print("\nThat is a valid setting: cleaning works without a model. "
              "Analysis and architecture need one.")
        return 0
    except ValueError as reason:
        print(f"\n{reason}")
        return 1

    print(f"Model:    {getattr(client, 'model', getattr(client, 'model_id', 'default'))}")
    print("\nSending one short prompt with none of your data in it…")

    started = time.time()
    try:
        answer = client.generate("Reply with the single word: ready", max_tokens=32)
    except Exception as failure:
        print(f"\nIt did not answer: {failure}")
        print("\nThings worth checking:")
        print("  - the key is right, and has not been rotated")
        print("  - this machine can reach the provider (a proxy or firewall "
              "will show as a connection error)")
        print("  - the model name in GEMINI_MODEL exists for your key")
        return 1

    elapsed = time.time() - started
    print(f"\nIt answered in {elapsed:.1f}s: {answer.strip()[:200]!r}")
    print("\nThe model is working. Analysis and architecture will use it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
