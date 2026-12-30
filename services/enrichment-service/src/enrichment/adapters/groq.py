"""Groq, the provider that Reports already uses. Any service with the same chat API works by changing the address."""
import base64

import httpx

from ..ports import PermanentFailure, TransientFailure
from . import prompts

URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqProvider:
    def __init__(self, api_key: str, text_model: str, vision_model: str, url: str = URL, client: httpx.Client | None = None):
        if not (api_key and text_model and vision_model):
            raise ValueError("Groq needs a key and two models")
        self.name = f"groq:{text_model}:{vision_model}:prompt-{prompts.VERSION}"
        self._text, self._vision, self._url = text_model, vision_model, url
        self._client = client or httpx.Client(follow_redirects=False)
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def read_text(self, text, timeout):
        return self._ask(self._text, prompts.TEXT, text, "text_answer", prompts.TEXT_SCHEMA, timeout)

    def look_at(self, images, timeout):
        content = [{"type": "text", "text": "Describe las características visibles del animal."}] + [
            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{base64.b64encode(data).decode()}"}} for kind, data in images]
        return self._ask(self._vision, prompts.IMAGE, content, "image_answer", prompts.IMAGE_SCHEMA, timeout)

    def _ask(self, model, instructions, content, name, schema, timeout):
        body = {"model": model, "temperature": 0, "max_completion_tokens": 1200,
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": content}],
                "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}}
        if model.startswith("qwen/"):
            body["reasoning_effort"] = "none"
        try:
            response = self._client.post(self._url, json=body, headers=self._headers, timeout=timeout)
        except httpx.TimeoutException:
            raise TransientFailure("provider_timeout") from None
        except httpx.HTTPError:
            raise TransientFailure("provider_unreachable") from None
        if response.status_code == 429:
            raise TransientFailure("provider_429", _seconds(response.headers.get("retry-after")))
        if response.status_code in (400, 413, 422) and "json_validate_failed" not in response.text:
            raise PermanentFailure(f"provider_rejected_{response.status_code}")
        if response.status_code != 200:  # a wrong key too: the messages must survive until someone fixes it
            raise TransientFailure(f"provider_{response.status_code}")
        try:
            choice = response.json()["choices"][0]
            answer = choice["message"]["content"]
        except (ValueError, LookupError, TypeError):
            raise TransientFailure("invalid_provider_response") from None
        if choice.get("finish_reason") != "stop" or not isinstance(answer, str):
            raise TransientFailure("incomplete_provider_response")
        return answer


def _seconds(value: str | None) -> float | None:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None
