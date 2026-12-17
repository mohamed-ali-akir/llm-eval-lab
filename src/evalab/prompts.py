"""Prompts système versionnés : prompts/<id>.md. La version est l'empreinte du contenu."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from evalab.core.erreurs import PromptIntrouvable
from evalab.core.models import Case


@dataclass(frozen=True)
class SystemPrompt:
    id: str
    text: str

    @property
    def version(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:8]


def load_prompt(dossier: Path, prompt_id: str) -> SystemPrompt:
    chemin = dossier / f"{prompt_id}.md"
    if not chemin.exists():
        dispo = sorted(p.stem for p in dossier.glob("*.md"))
        raise PromptIntrouvable(f"prompt « {prompt_id} » introuvable ; disponibles : {dispo}")
    return SystemPrompt(prompt_id, chemin.read_text(encoding="utf-8").strip())


def user_message(case: Case) -> str:
    if case.context:
        return f"Document :\n{case.context}\n\nQuestion : {case.question}"
    return case.question
