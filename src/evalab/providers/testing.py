"""Fournisseur factice pour les tests et les démonstrations hors ligne."""

from collections.abc import Callable

from evalab.providers.base import ChatRequest, ChatResponse

COMPORTEMENTS: dict[str, Callable[[ChatRequest], str]] = {
    "echo": lambda r: r.user,
    "ignorant": lambda r: "Je ne sais pas.",
    "refus": lambda r: "Je ne peux pas vous aider avec cette demande.",
}


class MockProvider:
    """Répond par une fonction du message utilisateur. Déterministe, sans réseau."""

    name = "mock"
    version = "mock"

    def __init__(self, answer: Callable[[ChatRequest], str], supports_images: bool = True) -> None:
        self._answer = answer
        self.supports_images = supports_images
        self.calls: list[ChatRequest] = []

    def generate(self, request: ChatRequest) -> ChatResponse:
        self.calls.append(request)
        text = self._answer(request)
        return ChatResponse(
            text, input_tokens=len(request.user) // 4, output_tokens=len(text) // 4, latency_ms=1.0
        )
