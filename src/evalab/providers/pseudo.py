"""Enveloppe de fournisseur qui pseudonymise ce qui part vers le modèle et ce qui en revient."""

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
        self.version_connue: bool = getattr(inner, "version_connue", True)

    @property
    def version(self) -> str:
        return self._inner.version

    def _masque(self, texte: str) -> str:
        return self._pseudo(texte) or texte

    def generate(self, request: ChatRequest) -> ChatResponse:
        # La requête d'abord : un cas qui n'est pas passé par l'import de la mission (jeu du projet, chemin
        # quelconque) ne part jamais en clair vers la cible ou le juge. Sans effet sur un texte déjà pseudonymisé.
        request = replace(
            request,
            system=self._masque(request.system),
            user=self._masque(request.user),
            history=tuple((role, self._masque(texte)) for role, texte in request.history),
        )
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
