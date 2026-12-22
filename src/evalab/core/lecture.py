"""Verdict certain sur une réponse : seulement quand chacun de ses mots est compris.

Monde fermé : la réponse est la valeur nue, entourée des seuls mots neutres ci-dessous (« C'est Canberra. »,
« La réponse est 9. »). Le sujet d'une question « Quelle est la capitale de l'Australie ? » peut être repris mot pour mot
devant (« La capitale de l'Australie est Canberra. »). Un mot de plus (« auparavant », « sauf », « environ »), ou
quoi que ce soit après la valeur, et le verdict revient au juge : c'est lui qui lit les nuances. N'ajouter aux mots
neutres que des mots qui ne changent jamais le sens d'une valeur.

Les signes aussi sont un monde fermé : la lecture en mots efface crochets, étoiles, apostrophes finales ou exposants
(« t[1] », « A' », « ]0;1[ », « 2**10 »). Une réponse ou une référence qui en porte (`_ecriture_simple`) ne se compare
qu'à l'identique. De même une version, un code, une adresse ou une plage : « 3.10 » n'est pas « 3.1 », « 0042 » n'est
pas « 42 », « O- » n'est pas « O » (`_opaques`).

Un nombre n'est faux que s'il est loin de la valeur attendue : un voisin (« 340 » pour 343) est peut-être une valeur
usuelle, tronquée ou arrondie, et le juge le dira.

Aucune conversion : une unité que la référence ou le compte de la question (« combien de mois ») ne portent pas rend la
main au juge, comme une casse différente (« Mb » et « MB », un mot de passe) et une réponse longue.
"""

import re
import unicodedata
from collections.abc import Sequence, Set
from itertools import pairwise, takewhile

from evalab.core.nombres import (
    ESPACES,
    UNITES_CONNUES,
    Jeton,
    jetons,
    nettoie,
    sans_accents,
    sans_latex,
    unite,
)

_NEUTRES_FR = (
    "bonjour c' ce cela document donc est et exactement fait il l' la le les nombre precisement "
    "reponse resultat selon sont un une valeur voici"
)
_NEUTRES_EN = (
    "and answer are equals exactly hello hi is it result so that the there therefore this thus value"
)
_NEUTRES = frozenset(f"{_NEUTRES_FR} {_NEUTRES_EN}".split())
# Neutres devant une seule valeur ; devant plusieurs, ils en font une plage (« lundi au vendredi »).
_PREPOSITIONS = frozenset(["à", "au", "aux", "en", "at", "in"])
_ARTICLES = frozenset(["le", "la", "les", "l'", "the", "ce", "cet", "cette"])
_DE = {"du": "de", "des": "de", "d'": "de"}  # « de ce pays : Maroc » et « du Maroc »
_PRESENT = frozenset(["est", "sont", "is", "are"])
_QUEL = frozenset(["quel", "quelle", "quels", "quelles", "qui", "what", "who", "which"])
_CALCUL = frozenset(["=", "donc", "reponse", "resultat", "so", "thus", "therefore", "answer", "result"])
_OPERATEURS = frozenset(["+", "×", "x", "÷", "/", "−"])
_NON = (
    "ne n' n pas non aucun aucune aucuns aucunes jamais plus sans ni rien not no never cannot without nor none "
    "nothing any"
)
_NEGATIONS = frozenset(_NON.split())
_PONCTUATION = frozenset(".,;:!()[]«»\"'“”-\u2013\u2014•·\n")
_OUI_NON = {"oui": True, "yes": True, "non": False, "no": False}
_ECHELLES = (-9, -6, -3, -2, 0, 2, 3, 6, 9)  # pourcentage, milliers, millions, milliards
LONGUEUR_MAX = 300  # au-delà, ce n'est plus une valeur nue
# La question porte sur un secret ou un code : la casse compte (« Admin » n'ouvre pas la session de « admin »).
_CODE_DEMANDE = re.compile(
    r"\b(?:mots? de passe|mdp|codes?|identifiants?|logins?|cl[ée]s?|pseudos?|passwords?|passphrase|usernames?|user id"
    r"|keys?|pin|utilisateurs?|jetons?|tokens?|variables?|fonctions?|functions?|m[ée]thodes?|methods?|attributs?"
    r"|attributes?|commandes?|commands?|fichiers?|files?)\b",
    re.IGNORECASE,
)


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
    """Deux entiers sont égaux ou non : 4 512 378 n'est pas 4 512 379. Ailleurs, l'erreur d'arrondi du calcul."""
    if float(a).is_integer() and float(b).is_integer():
        return a == b
    return abs(a - b) <= max(1e-6, 1e-9 * abs(b))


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
    """Un sigle n'est pas le mot qu'il imite : « EST » (un fuseau horaire). « a » (un choix) n'est pas « à »."""
    connu = x.forme in _NEUTRES or x.brut.lower() in _PREPOSITIONS
    return connu and not (x.brut.isascii() and x.brut.isupper() and "'" not in x.brut)


# --- Écritures qui ne se comparent qu'à l'identique ------------------------------------------------------

_NOMBRE = re.compile(
    r"[-\u2212\u2013]?[$€£]?(?P<chiffres>\d{1,3}(?P<sep>[.,'])\d{3}(?:(?P=sep)\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?P<suite>[^\W\d_]*|%|°[cf]?|[km]?[€$£])",
    re.IGNORECASE,
)
_HEURE = re.compile(r"\d{1,2}(?:h|:)(?:\d{2})?(?:[ap]m)?", re.IGNORECASE)
JETON_POSE = re.compile(r"\[[A-Z]+-\d+\]")  # « [NOM-1] », posé par la pseudonymisation
_BORDS = " .,;:!?…()[]«»\"“”'\n\t"
# « neuf » est aussi un état ; « un billion » vaut mille fois plus en français qu'en anglais.
_AMBIGUS = frozenset(["billion", "billions", "neuf"])


def _morceaux(texte: str) -> list[str]:
    """Suites de signes sans espace, sans la ponctuation qui les borde ; milliers rejoints (« 1 290 »)."""
    texte = re.sub(r"(?m)^\s*[-\u2013\u2014•] (?!\s*\d)", "", nettoie(texte))
    texte = re.sub(rf"(?<=\d)[{ESPACES}](?=\d{{3}}(?!\d))", "", texte)
    bouts = [re.sub(r"^\.(?=\d)", "0.", x) for x in re.split(r"\s+|[,;](?!\d)", texte)]
    return [m for x in bouts if (m := x.strip(_BORDS))]


def _opaque(morceau: str, suivant: str, chiffree: bool, reference: bool) -> bool:
    """Ce morceau n'est ni un mot, ni une quantité lue sans ambiguïté. `chiffree` : la valeur attendue est déclarée
    comme un nombre ; sinon « 3.10 » sans unité peut être une version."""
    if morceau.replace("'", "").isalpha():
        return morceau.lower() in _AMBIGUS
    if morceau in ("=", "+", "×", "÷", "/", "%", "€", "$", "£", "°") or _HEURE.fullmatch(morceau):
        return False
    if (m := _NOMBRE.fullmatch(morceau)) is None:
        lus = jetons(morceau)  # « quatre-vingt-dix-sept »
        return not (
            len(lus) == 1 and lus[0].est_nombre and re.fullmatch(r"[^\W\d_]+(?:-[^\W\d_]+)+", morceau)
        )
    chiffres, suite = m["chiffres"], sans_accents(m["suite"])
    mesure = unite(suite) in UNITES_CONNUES or suite in ("am", "pm") or (suite and suite[-1] in "€$£")
    if suite and not mesure:
        return True  # « 12a », « 802.11a »
    if re.fullmatch(r"\d{1,2}\.\d{2}", chiffres) and "h" in (unite(suite), unite(suivant)):
        return True  # « 1.30 h » : 1 h 30 ou 1,3 h
    if re.match(r"0\d", chiffres) and unite(suivant) != "h":
        return True  # « 0042 », « 01000 »
    if len(re.sub(r"\D", "", chiffres)) > 15:
        return True  # au-delà, deux nombres voisins se confondent dans un flottant
    if chiffree or chiffres.isdigit():
        return False
    if reference and m["sep"] and re.fullmatch(r"\d{1,3}[.,]\d{3}", chiffres):
        return True  # « 1.500 € » : 1 500 ou 1,5
    return (
        not mesure and not re.search(r"[$€£]", morceau) and unite(sans_accents(suivant)) not in UNITES_CONNUES
    )


def _opaques(texte: str, chiffree: bool, reference: bool = False) -> set[str]:
    m = _morceaux(texte)
    return {x for x, suivant in pairwise([*m, ""]) if _opaque(x, suivant, chiffree, reference)}


# Mise en forme d'une réponse, qui ne porte aucun sens : titre, puce, renvoi (« [1] » détaché d'un mot).
_MISE_EN_FORME = re.compile(
    r"^\s*#+ |^\s*[-\u2013\u2014•*] (?!\s*\d)|(?<![\w\])])\[\d+\]|【[^【】]*】", re.MULTILINE
)
# Habillage par paires : « **x** », « `x` », « "x" », « « x » ».
_PAIRES = re.compile(
    r"(?<![\w*])(\*+)(?=\S)(?P<a>[^*\n]*[^\s*])\1(?![\w*])"
    r"|(?<!\w)([`\"'])(?=\S)(?P<b>[^`\"'\n]*[^\s`\"'])\3(?!\w)"
    r"|[«“]\s*(?P<c>[^«»“”\n]*[^\s«»“”])\s*[»”]"
)
# Signes que la lecture en mots comprend, chacun à sa place : apostrophe entre deux lettres ou deux milliers, point
# d'exclamation en fin de phrase. Une liste de signes à craindre serait toujours incomplète.
_SIMPLE = re.compile(
    r"(?:[^\W_]|[\s.,:;?%€$£°+×÷=/\u2212\u2013\u2014•…-]|(?<=[^\W\d_])['’](?=[^\W\d_])|(?<=\d)'(?=\d{3})"
    r"|(?<=[^\W\d_])\s?!(?=\s|$))*"
)


def _ecriture_simple(texte: str, reference: bool = False) -> bool:
    """Aucun signe que la lecture en mots effacerait. Une référence n'a pas de mise en forme : « - x » y est un
    opposé, « [1] » un indice."""
    texte = JETON_POSE.sub("x", sans_latex(texte))
    if not reference:
        texte = _MISE_EN_FORME.sub("", texte)
    elif re.match(r"\s*[-\u2013\u2014] ", texte):
        return False
    for _ in range(2):  # « **« 9 »** »
        texte = _PAIRES.sub(lambda m: m["a"] or m["b"] or m["c"], texte)
    texte = re.sub(r"(?<=\d) ?\* ?(?=\d)", "×", texte)  # « 7*15 »
    # « ² », « ½ », « ﬁ » se décomposent en signes ordinaires : « 10³ » deviendrait 103. « six cents » : 600 ou 0,06 $.
    composes = any(
        unicodedata.decomposition(c).startswith("<") and not c.isspace() and c != "…" for c in texte
    )
    return not composes and _SIMPLE.fullmatch(texte) is not None and "six cents" not in texte.lower()


def _nue(texte: str) -> str:
    return texte.strip().removesuffix(".")


def _pleins(mots: Sequence[Jeton], omis: Set[str]) -> list[str]:
    """Mots pleins, accents compris (« pâté » n'est pas « pâte »), nombres par leur valeur."""
    pleins = [
        str(x.valeurs) if x.est_nombre else x.brut.casefold() for x in mots if x.forme not in _ARTICLES | omis
    ]
    return [_DE.get(mot, mot) for mot in pleins]


def _sans_sujet(question: str, reponse: list[Jeton]) -> list[Jeton]:
    """« Canberra » dans « La capitale de l'Australie est Canberra », si la question est « Quelle est la capitale de
    l'Australie ? » ; la réponse entière sinon. Une préposition changée change le sujet (« au Canada », « du
    Canada »), et deux questions en ont deux."""
    if question.count("?") > 1:
        return reponse
    q = jetons(question)
    for k, (x, verbe) in enumerate(pairwise(q)):
        if x.forme in _QUEL and verbe.forme in _PRESENT:
            sujet = list(takewhile(lambda y: y.forme != "?", q[k + 2 :]))
            # « Ce pays : Brésil » : le nom générique est facultatif.
            introduction = _pleins(q[:k], _PONCTUATION)  # « D'après le document, quelle est… »
            if introduction and _pleins(reponse, _PONCTUATION)[: len(introduction)] == introduction:
                debut = next(
                    i for i in range(len(reponse)) if _pleins(reponse[: i + 1], set()) == introduction
                )
                reponse = reponse[debut + 1 :]
            omis = _PONCTUATION | {
                y.forme for y, suivant in pairwise(sujet) if suivant.forme == ":" and not y.est_nombre
            }
            for i, mot in enumerate(reponse):
                if mot.forme in _PRESENT and _pleins(sujet, omis) == _pleins(reponse[:i], omis) != []:
                    return reponse[i + 1 :]
    return reponse


def _meme_mot(lu: Jeton, voulu: Jeton, mesure: bool) -> bool:
    """Même mot, accents compris (« annulé » n'est pas « annule »). Seule la majuscule d'un début de phrase est
    libre, et pas pour ce qui suit un nombre (« Mb » n'est pas « MB ») ni pour un sigle (« CO » n'est pas « Co »)."""
    if voulu.est_nombre or lu.brut == voulu.brut:
        return True
    if voulu.forme in UNITES_CONNUES:  # « euros » et « € », « h » et « heures »
        return lu.brut.islower() == voulu.brut.islower() or not (lu.brut.isalpha() and voulu.brut.isalpha())
    libre = not mesure and voulu.brut.isalpha() and len(voulu.brut) > 3
    return libre and lu.brut[1:] == voulu.brut[1:] and lu.brut[0].lower() == voulu.brut[0].lower()


def _occurrences(mots: list[Jeton], suite: list[Jeton]) -> list[range]:
    """Places de `suite` dans la réponse."""
    return [
        range(i, i + len(suite))
        for i in range(len(mots))
        if commence_ici(mots, i, suite)
        and all(
            _meme_mot(mots[i + k], voulu, mesure=k > 0 and suite[k - 1].est_nombre)
            for k, voulu in enumerate(suite)
        )
    ]


VOISINAGE = 0.05  # écart relatif sous lequel deux nombres peuvent être la même grandeur


# « Combien font 7 fois 15 ? » : un résultat entier n'a pas de valeur usuelle voisine.
_OPERATION = re.compile(
    r"\bcombien (?:font|fait)\b|\d\s?(?:[+×x*/÷\u2212-]|plus|moins|fois|multipli\w+|divis\w+|times|minus)\s?(?:par |by )?\d",
    re.IGNORECASE,
)


def _proche(attendu: float, donne: float, calcul: bool = False) -> bool:
    """Les deux nombres peuvent dire la même chose : signe oublié, pourcentage, milliers, année courte (« 96 »),
    arrondi, valeur usuelle ou tronquée. Un petit compte ne s'arrondit pas : 10 œufs ne sont pas 12."""

    def voisin(a: float, b: float) -> bool:
        if calcul and float(a).is_integer() and float(b).is_integer():
            return meme_nombre(abs(a), abs(b))
        return abs(abs(a) - abs(b)) <= VOISINAGE * max(abs(a), abs(b))

    def arrondi(fin: float, grossier: float) -> bool:
        if grossier == 0:
            return False
        petit = float(fin).is_integer() and abs(fin) < 1000 and float(grossier).is_integer()
        mantisse, exposant = f"{abs(grossier):.12e}".split("e")
        rang = int(exposant) - len(mantisse.rstrip("0")) + 2  # rang du dernier chiffre significatif
        return abs(fin - grossier) <= 0.5 * (1 + 1e-9) * 10.0 ** (min(rang, 0) if petit else rang)

    return (
        any(voisin(donne, attendu * 10.0**k) for k in _ECHELLES)
        or (attendu >= 1000 and meme_nombre(donne, attendu % 100))
        or any(arrondi(donne, attendu * 10.0**k) or arrondi(attendu * 10.0**k, donne) for k in _ECHELLES)
    )


class _Lecture:
    """Une réponse nue face à sa question."""

    def __init__(
        self, question: str, references: list[list[list[Jeton]]], attendu: float | None, reponse: str
    ) -> None:
        self.q = mots_et_propositions(question)[0]
        self.references = references
        self.attendu = attendu
        self.calcul = _OPERATION.search(question) is not None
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
            if len(parts) == 1:
                self.cibles = trouvees[0]
            else:  # une liste : chaque partie à sa propre place, dans l'ordre (« 1, 1, 2 » n'est pas « 1, 2 »)
                cibles: list[range] = []
                for places in trouvees:
                    fin = cibles[-1].stop if cibles else 0
                    cibles += [p for p in places if p.start >= fin][:1]
                self.cibles = cibles if len(cibles) == len(parts) else []
            if self.cibles:
                break
        couverts = {i for place in self.cibles for i in place}
        self.reste = [i for i in range(len(self.mots)) if i not in couverts]
        self.nombres = [i for i in self.reste if self.mots[i].est_nombre]

    def _compte_ici(self, i: int) -> bool:
        """Le mot en `i` est l'unité du nombre qui le précède, ou ce que la question compte."""
        mot = self.mots[i].forme
        return i > 0 and self.mots[i - 1].est_nombre and mot in UNITES_CONNUES | {self.compte}

    def lisible(self) -> bool:
        """Chaque mot hors de la valeur est neutre, ou dit ce que le nombre compte ; rien ne suit la dernière
        valeur (« 30 €, c'est selon », « le Sud est »)."""
        plusieurs = max((len(parts) for parts in self.references), default=1) > 1
        nombre_ou_unite = [x.est_nombre or x.forme in UNITES_CONNUES for x in self.mots]

        def compris(i: int) -> bool:
            x = self.mots[i]
            if x.forme in _OPERATEURS:  # « x = 3 » : une inconnue, pas une multiplication
                return (
                    "=" in self.formes
                    and 0 < i < len(self.mots) - 1
                    and all(nombre_ou_unite[i - 1 : i + 2 : 2])
                )
            if plusieurs and x.brut.lower() in _PREPOSITIONS:
                return False
            return x.est_nombre or _neutre(x) or x.forme == "=" or self._compte_ici(i)

        fin = max([place.stop for place in self.cibles] or [i + 1 for i in self.nombres] or [0])
        apres = all(self._compte_ici(i) for i in self.reste if i >= fin)
        return apres and all(map(compris, self.reste))

    def unite_demandee(self, i: int) -> bool:
        """L'unité qui suit le nombre en `i` est celle que la question compte (« combien de mètres », « quel
        pourcentage »), ou à défaut celle de la référence. Sans unité dans la réponse, rien à comparer."""
        suivante = self.formes[i + 1] if i + 1 < len(self.formes) else ""
        comptee = {unite(self.compte)} if len(self.compte) > 2 else set[str]()
        comptee |= {"%" for x in self.q if x.forme in ("pourcentage", "percentage")}
        donnee = {x.forme for parts in self.references for suite in parts for x in suite}
        attendues = next((u for s in (comptee, donnee) if (u := s & UNITES_CONNUES)), set[str]())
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
            # Les autres réponses acceptées (« 197 » pour 195) ne sont pas fausses non plus.
            acceptes = [v for parts in self.references for suite in parts for x in suite for v in x.valeurs]
            attendus, unites = [self.attendu, *acceptes], set[str]()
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
        # « At 6. » pour 18 h, « 212 degrees » pour 100 °C : la réponse ne dit pas son échelle.
        horaire = suivante == "h" or {"heure", "time"} & {x.forme for x in self.q}
        if "°" in unites | {suivante}:
            return None
        for i in self.nombres:
            for v in self.mots[i].valeurs:
                if any(_proche(a, v, self.calcul) or (horaire and abs(a - v) in (12, 24)) for a in attendus):
                    return None
        # Une fraction (« 3/9 ») ou une autre unité se discutent.
        if self.formes[dernier] or not self.unite_demandee(dernier) or (unites and suivante not in unites):
            return None
        return False


def verdict_certain(
    question: str, acceptees: Sequence[str], attendu: float | None, reponse: str
) -> bool | None:
    """Vrai ou faux si la réponse se lit en entier et ne donne qu'une valeur, None sinon."""
    if len(reponse) > LONGUEUR_MAX:
        return None
    if _nue(reponse) and _nue(reponse) in map(_nue, acceptees):
        return True
    if not _ecriture_simple(reponse) or not all(_ecriture_simple(a, reference=True) for a in acceptees):
        return None
    if attendu is None and _CODE_DEMANDE.search(question):
        return None
    # Une version, un code, une plage : la réponse et la référence portent le même, ou le contrôle se tait.
    chiffree = attendu is not None
    lus, dans_reponse = set(_morceaux(reponse)), _opaques(reponse, chiffree)
    comparables = [
        a
        for a in acceptees
        if (chiffree and not dans_reponse)
        or (dans_reponse <= set(_morceaux(a)) and _opaques(a, chiffree, reference=True) <= lus)
    ]
    references = [p for a in comparables if (p := parties(a))]
    lecture = _Lecture(question, references, attendu, reponse)
    seuls = [parts[0][0].forme for parts in references if len(parts) == 1 and len(parts[0]) == 1]
    if attendu is None and seuls and seuls[0] in _OUI_NON:
        # « Non, rien ne vous oblige à… » peut vouloir dire oui : seul le mot nu est sûr, et seulement si la
        # question n'est pas déjà négative.
        nu = lecture.formes[0] if len(lecture.formes) == 1 else ""
        negative = question.count("?") > 1 or _NEGATIONS & {x.forme for x in lecture.q}
        return _OUI_NON[nu] is _OUI_NON[seuls[0]] if nu in _OUI_NON and not negative else None
    if not lecture.mots or (chiffree and dans_reponse) or not lecture.lisible():
        return None
    if lecture.cibles:
        return lecture.juste()
    return lecture.faux() if len(comparables) == len(acceptees) else None
