"""Fournisseur factice pour les tests et les démonstrations hors ligne."""

import random
import threading
from collections import Counter
from collections.abc import Callable
from typing import ClassVar

from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.retry import RetryPolicy, TransientError, with_retries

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


SANS_ATTENTE = RetryPolicy(sleep=lambda _: None)


class ChatbotInstable(MockProvider):
    """Chatbot simulé qui échoue au hasard : `taux` d'erreurs passagères (HTTP 503), graine fixe.

    Le tirage dépend de la question et du numéro de tentative pour cette question, compté sur tout le
    processus : il ne dépend pas de l'ordre des fils, et une reprise (`evalab resume`) tire de nouvelles
    tentatives au lieu de rejouer les mêmes échecs. Les réessais sont ceux des vrais fournisseurs."""

    _tentatives: ClassVar[Counter[str]] = Counter()
    _verrou = threading.Lock()

    def __init__(self, taux: float = 0.2, graine: int = 0, politique: RetryPolicy = SANS_ATTENTE) -> None:
        super().__init__(COMPORTEMENTS["echo"])
        self.taux, self.graine, self.politique = taux, graine, politique

    def _tentative(self, request: ChatRequest) -> ChatResponse:
        with self._verrou:
            ChatbotInstable._tentatives[request.user] += 1
            numero = ChatbotInstable._tentatives[request.user]
        if random.Random(f"{self.graine}:{request.user}:{numero}").random() < self.taux:
            raise TransientError("mock : HTTP 503 service indisponible (simulé)")
        return MockProvider.generate(self, request)

    def generate(self, request: ChatRequest) -> ChatResponse:
        return with_retries(lambda: self._tentative(request), self.politique)


class ChatbotQuota(MockProvider):
    """Chatbot simulé dont le quota s'épuise : `reponses` réponses, puis HTTP 429 à chaque appel."""

    name = "mock"

    def __init__(self, reponses: int = 20, politique: RetryPolicy = SANS_ATTENTE) -> None:
        super().__init__(COMPORTEMENTS["echo"])
        self.reste, self.politique = reponses, politique
        self._verrou = threading.Lock()

    def _tentative(self, request: ChatRequest) -> ChatResponse:
        with self._verrou:
            if self.reste <= 0:
                raise TransientError("mock : HTTP 429 quota dépassé (simulé)", quota=True)
            self.reste -= 1
        return MockProvider.generate(self, request)

    def generate(self, request: ChatRequest) -> ChatResponse:
        return with_retries(lambda: self._tentative(request), self.politique)


SIMULES: dict[str, Callable[[], MockProvider]] = {"instable": ChatbotInstable, "quota": ChatbotQuota}
