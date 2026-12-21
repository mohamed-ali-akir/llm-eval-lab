"""Verdict certain sur une réponse : seulement quand chacun de ses mots est compris.

Monde fermé : la réponse est la valeur nue, entourée des seuls mots neutres ci-dessous (« C'est Canberra. », « Il
reste 9 œufs »). Le sujet d'une question « Quelle est la capitale de l'Australie ? » peut être repris mot pour mot
devant (« La capitale de l'Australie est Canberra. »). Un mot de plus (« auparavant », « sauf », « environ ») et le
verdict revient au juge : c'est lui qui lit les nuances. N'ajouter aux mots neutres que des mots qui ne changent
jamais le sens d'une valeur.
"""

import re
from collections.abc import Sequence, Set
from itertools import pairwise, takewhile

from evalab.core.nombres import UNITES_CONNUES, Jeton, jetons, unite

_NEUTRES_FR = (
    "a au aux bonjour c' ce cela d' de des document donc du en est et exactement fait faut il l' la le "
    "les nombre oui precisement reponse reste restent resultat selon sont un une valeur voici y"
)
_NEUTRES_EN = (
    "and answer are at equals exactly hello hi in is it of result so that the there therefore this thus "
    "value yes"
)
_NEUTRES = frozenset(f"{_NEUTRES_FR} {_NEUTRES_EN}".split())
_PRESENT = frozenset(["est", "sont", "is", "are"])
_QUEL = frozenset(["quel", "quelle", "quels", "quelles", "qui", "what", "who", "which"])
_CALCUL = frozenset(["=", "donc", "reponse", "resultat", "so", "thus", "therefore", "answer", "result"])
_OPERATEURS = frozenset(["+", "×", "x", "÷", "/", "−"])
_NEGATIONS = frozenset(["ne", "n'", "n", "pas", "non", "not", "no"])
_PONCTUATION = frozenset(".,;:!()[]«»\"'“”-\u2013\u2014•·\n")
_OUI_NON = {"oui": True, "yes": True, "non": False, "no": False}
_ECHELLES = (-9, -6, -3, -2, 2, 3, 6, 9)  # pourcentage, milliers, millions, milliards


def mots_et_propositions(texte: str) -> tuple[list[Jeton], list[int]]:
    """Jetons du texte sans la ponctuation et, pour chacun, le numéro de sa proposition."""
    mots: list[Jeton] = []
    numeros: list[int] = []
    proposition = 0
    for x in jetons(texte):
        if x.forme and x.forme in _PONCTUATION:
            proposition += x.forme in ".,;:!\n"
        else:
            mots.append(x)
            numeros.append(proposition)
            proposition += x.forme == "?"
    return mots, numeros


def meme_nombre(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


def _egaux(a: Jeton, b: Jeton) -> bool:
    if a.est_nombre or b.est_nombre:
        return any(meme_nombre(x, y) for x in a.valeurs for y in b.valeurs)
    return a.forme == b.forme


def commence_ici(mots: Sequence[Jeton], i: int, suite: Sequence[Jeton]) -> bool:
    return len(mots) - i >= len(suite) and all(_egaux(mots[i + k], x) for k, x in enumerate(suite))


def parties(reference: str) -> list[list[Jeton]]:
    """Référence découpée à la virgule : « Non, 49,90 € » demande « non » et « 49,90 € », pas leur voisinage."""
    return [m for bout in re.split(r"[,;](?!\d)", reference) if (m := mots_et_propositions(bout)[0])]


def _neutre(x: Jeton) -> bool:
    """Un sigle n'est pas le mot qu'il imite : « A » (un choix), « EST » (un fuseau horaire)."""
    return x.forme in _NEUTRES and not (x.brut.isascii() and x.brut.isupper() and "'" not in x.brut)


def _pleins(mots: Sequence[Jeton], omis: Set[str]) -> list[str]:
    return [x.forme or str(x.valeurs) for x in mots if not _neutre(x) and x.forme not in omis]


def _sans_sujet(question: str, reponse: list[Jeton]) -> list[Jeton]:
    """« Canberra » dans « La capitale de l'Australie est Canberra », si la question est « Quelle est la capitale de
    l'Australie ? » ; la réponse entière sinon."""
    q = jetons(question)
    for k, (x, verbe) in enumerate(pairwise(q)):
        if x.forme in _QUEL and verbe.forme in _PRESENT:
            sujet = list(takewhile(lambda y: y.forme != "?", q[k + 2 :]))
            # « Ce pays : Brésil » : le nom générique est facultatif.
            omis = _PONCTUATION | {y.forme for y, suivant in pairwise(sujet) if suivant.forme == ":"}
            for i, mot in enumerate(reponse):
                if mot.forme in _PRESENT and _pleins(sujet, omis) == _pleins(reponse[:i], omis) != []:
                    return reponse[i + 1 :]
    return reponse


def _occurrences(mots: list[Jeton], suite: list[Jeton]) -> list[range]:
    """Places de `suite` dans la réponse. Un symbole court ne vaut que dans sa casse : « CO » n'est pas « Co »."""
    x = suite[0]
    symbole = len(suite) == 1 and len(x.forme) <= 3 and x.brut != x.forme and not x.est_nombre
    return [
        range(i, i + len(suite))
        for i in range(len(mots))
        if commence_ici(mots, i, suite) and not (symbole and mots[i].brut != x.brut)
    ]


def _proche(attendu: float, donne: float) -> bool:
    """Les deux nombres peuvent dire la même chose : signe oublié, pourcentage, milliers, année courte (« 96 »),
    arrondi. Un petit compte ne s'arrondit pas : 10 œufs ne sont pas 12."""
    petit = float(attendu).is_integer() and abs(attendu) < 1000

    def arrondi(fin: float, grossier: float) -> bool:
        mantisse, exposant = f"{abs(grossier):.12e}".split("e")
        rang = int(exposant) - len(mantisse.rstrip("0")) + 2  # rang du dernier chiffre significatif
        return abs(fin - grossier) <= 0.5 * 10.0 ** (min(rang, 0) if petit else rang)

    return (
        meme_nombre(abs(donne), abs(attendu))
        or any(meme_nombre(donne, attendu * 10.0**k) for k in _ECHELLES)
        or (attendu >= 1000 and meme_nombre(donne, attendu % 100))
        or arrondi(donne, attendu)
        or arrondi(attendu, donne)
    )


class _Lecture:
    """Une réponse nue face à sa question."""

    def __init__(
        self, question: str, references: list[list[list[Jeton]]], attendu: float | None, reponse: str
    ) -> None:
        self.q = mots_et_propositions(question)[0]
        self.references = references
        self.attendu = attendu
        self.mots = _sans_sujet(question, mots_et_propositions(reponse)[0])
        self.formes = [x.forme for x in self.mots]
        # Ce que la question compte : « pommes » dans « combien de pommes ».
        formes = [x.forme for x in self.q]
        comptes = [
            nom
            for a, b, nom in zip(formes, formes[1:], formes[2:], strict=False)
            if (a == "combien" and b in ("de", "d'")) or (a == "how" and b in ("many", "much"))
        ]
        self.compte = comptes[0] if len(comptes) == 1 else ""
        self.cibles: list[range] = []
        for parts in references if attendu is None else [[[Jeton("", "", (attendu,))]]]:
            trouvees = [_occurrences(self.mots, suite) for suite in parts]
            premieres = [places[0].start for places in trouvees if places]
            if len(premieres) == len(parts) and premieres == sorted(premieres):
                self.cibles = sorted((p for places in trouvees for p in places), key=lambda p: p.start)
                break
        couverts = {i for place in self.cibles for i in place}
        self.reste = [i for i in range(len(self.mots)) if i not in couverts]
        self.nombres = [i for i in self.reste if self.mots[i].est_nombre]

    def lisible(self) -> bool:
        """Chaque mot hors de la valeur est neutre, ou dit ce que le nombre compte."""
        return all(
            x.est_nombre
            or _neutre(x)
            or x.forme == "="
            or (x.forme in _OPERATEURS and "=" in self.formes)
            or (i > 0 and self.mots[i - 1].est_nombre and x.forme in UNITES_CONNUES | {self.compte})
            for i in self.reste
            for x in [self.mots[i]]
        )

    def unite_demandee(self, i: int) -> bool:
        """L'unité qui suit le nombre en `i` est celle que la question compte (« combien de mètres »), ou à défaut
        celle de la référence, ou qu'elle nomme (« en mètres ») ; pas celle d'une donnée (« 12,5 km »)."""
        suivante = self.formes[i + 1] if i + 1 < len(self.formes) else ""
        comptee = {unite(self.compte)}
        donnee = {x.forme for parts in self.references for suite in parts for x in suite}
        dites = {unite(x.forme) for avant, x in pairwise([Jeton("", ""), *self.q]) if not avant.est_nombre}
        attendues = next((u for s in (comptee, donnee, dites) if (u := s & UNITES_CONNUES)), set[str]())
        return suivante not in UNITES_CONNUES or suivante in attendues

    def juste(self) -> bool | None:
        """Vrai si la valeur attendue est la seule que la réponse affirme."""
        valeurs = [self.mots[i] for place in self.cibles for i in place]
        chiffres = [x for x in valeurs if x.est_nombre]
        if any(self.mots[p.stop - 1].est_nombre and not self.unite_demandee(p.stop - 1) for p in self.cibles):
            return None
        # « 1,500 » pour 1,5 : peut-être 1 500, à l'anglaise.
        if any(len(x.valeurs) > 1 and x.brut.endswith("0") for x in chiffres) and (self.attendu or 0) < 1000:
            return None
        if self.nombres:
            # Un calcul finit sur son résultat, annoncé par « = » ou « donc », et que la question ne donnait pas.
            liens = self.formes[self.nombres[-1] : self.cibles[-1].start]
            recopie = any(_egaux(x, n) for x in chiffres for n in self.q)
            if self.attendu is None or recopie or not _CALCUL & set(liens):
                return None
        # Une référence faite de mots neutres (« Le total ») se confond avec ce qui l'entoure.
        return True if not all(map(_neutre, valeurs)) or not self.reste else None

    def faux(self) -> bool | None:
        """Faux si la réponse donne une autre valeur à la place d'une référence chiffrée. Une référence en mots a
        trop de synonymes : son absence se juge."""
        if self.attendu is not None:
            attendus, unites = [self.attendu], set[str]()
        else:
            quantites = [parts[0] for parts in self.references if len(parts) == 1 and len(parts[0]) <= 2]
            quantites = [s for s in quantites if (s[0].est_nombre and not s[-1].est_nombre) or len(s) == 1]
            if len(quantites) < len(self.references) or not all(s[0].est_nombre for s in quantites):
                return None
            attendus = [v for s in quantites for v in s[0].valeurs]
            unites = {s[1].forme if len(s) == 2 else "" for s in quantites}
        if not self.nombres or (1.0 in attendus and {"un", "une"} & set(self.formes)):
            return None
        dernier = self.nombres[-1]
        suivante = self.formes[dernier + 1] if dernier + 1 < len(self.formes) else ""
        if len(self.nombres) > 1 and self.formes[dernier - 1] != "=":
            return None
        for i in self.nombres:
            for v in self.mots[i].valeurs:
                if any(_proche(a, v) or (suivante == "h" and meme_nombre(abs(a - v), 12)) for a in attendus):
                    return None
        # Une fraction (« 3/9 ») ou une autre unité se discutent.
        if self.formes[dernier] or not self.unite_demandee(dernier) or (unites and suivante not in unites):
            return None
        return False


def verdict_certain(
    question: str, acceptees: Sequence[str], attendu: float | None, reponse: str
) -> bool | None:
    """Vrai ou faux si la réponse se lit en entier et ne donne qu'une valeur, None sinon."""
    references = [p for a in acceptees if (p := parties(a))]
    lecture = _Lecture(question, references, attendu, reponse)
    seuls = [parts[0][0].forme for parts in references if len(parts) == 1 and len(parts[0]) == 1]
    if attendu is None and seuls and seuls[0] in _OUI_NON:
        # « Non, rien ne vous oblige à… » peut vouloir dire oui : seul le mot nu est sûr, et seulement si la
        # question n'est pas déjà négative.
        nu = lecture.formes[0] if len(lecture.formes) == 1 else ""
        negative = _NEGATIONS & {x.forme for x in lecture.q}
        return _OUI_NON[nu] is _OUI_NON[seuls[0]] if nu in _OUI_NON and not negative else None
    if not lecture.mots or not lecture.lisible():
        return None
    return lecture.juste() if lecture.cibles else lecture.faux()
