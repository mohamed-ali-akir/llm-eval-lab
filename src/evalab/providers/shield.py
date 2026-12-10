"""Utilitaires partagés pour valider les URL HTTP et reconnaître les blocages LLM-Shield."""

import json
from urllib.parse import urlsplit

from evalab.providers.base import ProviderError

MESSAGE_BLOCAGE_SHIELD = "[LLM-Shield] La requête a été bloquée par la politique de sécurité."


def validate_http_url(base_url: str, label: str, env_var: str) -> str:
    """Vérifie le schéma (http/https) et la présence d'un hôte, et retire le slash final."""
    url = base_url.strip().rstrip("/")
    parties = urlsplit(url)
    if parties.scheme not in ("http", "https") or not parties.hostname:
        raise ProviderError(
            f"{label} : {env_var} invalide, schéma http(s) et hôte requis ({parties.scheme or 'sans schéma'})"
        )
    return url


def host_label(base_url: str, label: str, env_var: str) -> str:
    """Hôte et port d'une URL validée, sans identifiants ni chemin."""
    parties = urlsplit(validate_http_url(base_url, label, env_var))
    assert parties.hostname is not None
    return f"{parties.hostname}:{parties.port}" if parties.port else parties.hostname


def shield_block_message(status_code: int, body_text: str) -> str | None:
    """Reconnaît un refus de politique LLM-Shield (HTTP 403), distinct d'une erreur d'auth ou HTTP.

    Rend le texte de refus normalisé si la réponse vient du pare-feu LLM-Shield, sinon None.
    """
    if status_code != 403:
        return None
    try:
        data = json.loads(body_text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    err = data.get("error")
    if isinstance(err, dict):
        if err.get("type") == "llm_shield_blocked":
            return MESSAGE_BLOCAGE_SHIELD
        msg = str(err.get("message", ""))
        if "llm-shield" in msg.lower() and "blocked" in msg.lower():
            return MESSAGE_BLOCAGE_SHIELD
    elif isinstance(err, str) and "llm-shield" in err.lower() and "blocked" in err.lower():
        return MESSAGE_BLOCAGE_SHIELD
    return None


def mask_secret(message: str, secret: str | None) -> str:
    """Masque un secret s'il a été recopié dans un message d'erreur du serveur, même tronqué : un corps
    d'erreur coupé à N caractères peut ne garder que le début de la clé, qui suffit à la faire fuir."""
    if not secret:
        return message
    message = message.replace(secret, "***")
    for longueur in range(len(secret) - 1, MIN_PREFIXE_MASQUE - 1, -1):
        prefixe = secret[:longueur]
        if prefixe in message:
            message = message.replace(prefixe, "***")
    return message


MIN_PREFIXE_MASQUE = 6  # en dessous, le préfixe ne révèle presque rien et masquerait du texte ordinaire
