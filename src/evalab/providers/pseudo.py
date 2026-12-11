"""Enveloppe de fournisseur qui pseudonymise ce qui revient du modèle, avant la cassette et la base."""

from dataclasses import replace

from evalab.providers.base import ChatProvider, ChatRequest, ChatResponse, ProviderError
from evalab.providers.retry import meme_classe
from evalab.pseudo import Pseudonymiseur


class PseudoProvider:
    """La réponse (et un message d'erreur) d'un chatbot peut contenir des données personnelles réelles : on
    les remplace par leur jeton avant que la cassette, la base ou le juge ne les voient."""

    def __init__(self, inner: ChatProvider, pseudo: Pseudonymiseur) -> None:
        self._inner = inner
        self._pseudo = pseudo
        self.name = inner.name
        self.supports_images = inner.supports_images

    @property
    def version(self) -> str:
        return self._inner.version

    def generate(self, request: ChatRequest) -> ChatResponse:
        try:
            reponse = self._inner.generate(request)
        except ProviderError as e:
            propre = meme_classe(e, self._pseudo.texte(str(e)))
            propre.attempts = e.attempts
            raise propre from None
        return replace(
            reponse,
            text=self._pseudo.texte(reponse.text),
            meta={k: self._pseudo.texte(v) for k, v in reponse.meta.items()},
        )
