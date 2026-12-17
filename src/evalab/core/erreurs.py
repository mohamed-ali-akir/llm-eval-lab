"""Fautes de l'utilisateur : configuration, référence ou fichier introuvables. Toutes sortent du CLI en code 2
(« impossible de conclure ») avec leur message, jamais en trace Python (code 1, lu comme une régression par
la CI du client). Chaque classe hérite aussi de l'exception standard qu'elle remplace, pour les appelants
qui l'attrapaient déjà."""


class FauteUtilisateur(Exception):
    """Base : attrapée une fois, au niveau du groupe racine du CLI (code 2)."""


class CampagneIntrouvable(FauteUtilisateur, KeyError):
    def __str__(self) -> str:  # KeyError entoure son message de guillemets
        return str(self.args[0]) if self.args else ""


class PromptIntrouvable(FauteUtilisateur, FileNotFoundError):
    pass


class CibleInvalide(FauteUtilisateur, ValueError):
    pass
