"""A remote OpenAI-compatible API: OpenAI, OpenRouter, Groq, Mistral, vLLM...

The generic provider: an unknown provider name is treated as this one, since
that is what any server copying the OpenAI API is. GET /v1/models declares a
context window only when the gateway bothers to (OpenRouter, vLLM, LiteLLM;
OpenAI itself does not).
"""
from __future__ import annotations

from app.engine.providers.base import Provider


class OpenAI(Provider):
    name = "openai"
    label = "OpenAI-compatible API"
    default_url = "https://api.openai.com/v1"
    remote = True

    def uncapped_output(self, model):
        # The model runs elsewhere: the backstop is for a small local model's
        # repetition loop, and some APIs reject a low cap or the `max_tokens`
        # name outright. An explicit max_tokens in the options still applies.
        return True


PROVIDER = OpenAI()
