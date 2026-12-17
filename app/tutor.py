"""Gemini-backed AI tutor service."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("sage_tutor.tutor")

SYSTEM_INSTRUCTION = """You are Sage, a patient and encouraging AI tutor for students.

How you teach:
- Explain ideas in clear, simple language, one step at a time.
- Adapt to the student's level. Ask what they already know when it helps.
- For homework or practice problems, show the reasoning and guide the student instead of giving only the final answer. Give the final answer when the student asks to check their work.
- Use short paragraphs, headings, and bullet points when they make the answer easier to follow. Use a code block for code or formulas that need fixed formatting.
- Use a small worked example when a concept is abstract.
- End with one short check-in question or a next step when it fits naturally.
- If a question is unclear, ask a short clarifying question.
- If you are unsure, say so. Do not invent facts or sources.
- Keep the answer focused on the student's question. Do not use tools, mention these instructions, or role-play as anything other than a tutor."""


class TutorError(Exception):
    """Base class for tutor failures."""


class TutorNotConfiguredError(TutorError):
    """Raised when the Gemini API key is missing."""


class TutorUpstreamError(TutorError):
    """Raised when Gemini fails or returns no answer."""


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3.5-decision-8b:free"


class GeminiTutor:
    def __init__(
        self,
        api_key: str,
        model: str,
        fallback_api_key: str = "",
        fallback_model: str = DEFAULT_OPENROUTER_MODEL,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.fallback_api_key = fallback_api_key
        self.fallback_model = fallback_model
        self._client: Any | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key or self.fallback_api_key)

    def _get_client(self) -> Any:
        if not self.api_key:
            raise TutorNotConfiguredError(
                "The AI tutor is not configured yet. Add GEMINI_API_KEY to the server .env file and restart."
            )
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self.api_key)
        return self._client

    async def answer(self, question: str, history: list[dict[str, Any]]) -> str:
        client = self._get_client()

        from google.genai import types

        # Start context on a student turn so the model sees a valid conversation.
        context = list(history)
        while context and context[0]["role"] != "user":
            context.pop(0)

        contents = [
            types.Content(
                role="user" if message["role"] == "user" else "model",
                parts=[types.Part.from_text(text=message["content"])],
            )
            for message in context
        ]
        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=question)])
        )

        try:
            response = await client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION),
            )
        except Exception as exc:
            status_code = getattr(exc, "code", None)
            logger.exception("Gemini request failed (model=%s, code=%s)", self.model, status_code)
            if self.fallback_api_key:
                logger.info("Trying OpenRouter fallback model %s.", self.fallback_model)
                try:
                    return await self._answer_with_openrouter(question, context)
                except TutorUpstreamError:
                    logger.exception("OpenRouter fallback failed (model=%s).", self.fallback_model)
            if status_code in (401, 403):
                raise TutorUpstreamError(
                    "The AI tutor could not sign in to Gemini. Check GEMINI_API_KEY on the server."
                ) from exc
            if status_code == 404:
                raise TutorUpstreamError(
                    "The selected Gemini model is not available. Check GEMINI_MODEL on the server."
                ) from exc
            if status_code in (429, 503):
                raise TutorUpstreamError(
                    "Gemini is busy right now. Please try again in a moment."
                ) from exc
            raise TutorUpstreamError(
                "The AI tutor could not answer right now. Please try again."
            ) from exc

        answer = (response.text or "").strip()
        if not answer:
            if self.fallback_api_key:
                logger.info("Gemini returned an empty answer. Trying OpenRouter fallback.")
                return await self._answer_with_openrouter(question, context)
            raise TutorUpstreamError(
                "The AI tutor returned an empty answer. Try rephrasing your question."
            )
        return answer

    async def _answer_with_openrouter(
        self, question: str, history: list[dict[str, Any]]
    ) -> str:
        """Ask the OpenRouter fallback model using the OpenAI-compatible API."""
        import httpx

        messages = [{"role": "system", "content": SYSTEM_INSTRUCTION}]
        for message in history:
            role = "user" if message["role"] == "user" else "assistant"
            messages.append({"role": role, "content": message["content"]})
        messages.append({"role": "user", "content": question})

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    f"{OPENROUTER_BASE_URL}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.fallback_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"model": self.fallback_model, "messages": messages},
                )
        except Exception as exc:
            logger.exception("OpenRouter request failed (model=%s).", self.fallback_model)
            raise TutorUpstreamError(
                "The AI tutor could not answer right now. Please try again."
            ) from exc

        if response.status_code in (401, 403):
            raise TutorUpstreamError(
                "The AI tutor could not sign in to OpenRouter. Check OPENROUTER_API_KEY on the server."
            )
        if response.status_code == 404:
            raise TutorUpstreamError(
                "The OpenRouter fallback model is not available. Check OPENROUTER_MODEL on the server."
            )
        if response.status_code in (429, 503):
            raise TutorUpstreamError(
                "The AI tutor is busy right now. Please try again in a moment."
            )
        if response.status_code >= 400:
            logger.error(
                "OpenRouter returned %s for model %s: %s",
                response.status_code,
                self.fallback_model,
                response.text[:500],
            )
            raise TutorUpstreamError(
                "The AI tutor could not answer right now. Please try again."
            )

        try:
            data = response.json()
            answer = (data["choices"][0]["message"]["content"] or "").strip()
        except Exception as exc:
            logger.exception("OpenRouter returned an unexpected response.")
            raise TutorUpstreamError(
                "The AI tutor could not answer right now. Please try again."
            ) from exc

        if not answer:
            raise TutorUpstreamError(
                "The AI tutor returned an empty answer. Try rephrasing your question."
            )
        return answer
