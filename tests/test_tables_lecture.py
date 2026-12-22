"""Tables d'attendus directs de la lecture des nombres (core/nombres.py) et du verdict certain (core/lecture.py).

La mutation a montré que ces deux modules n'étaient vus qu'à travers des verdicts « jamais faux » : une lecture
cassée rendait None, et aucun test ne le voyait. Ici chaque écriture a sa lecture exacte, silences compris."""

import pytest

from evalab.core.lecture import verdict_certain
from evalab.core.nombres import jetons

# Écriture -> jetons : un nombre par ses lectures, un mot par sa forme.
LECTURES: list[tuple[str, list[object]]] = [
    # milliers et décimales
    ("1,500", [(1.5, 1500.0)]),
    ("1.234.567", [(1234567.0,)]),
    ("1,234.56", [(1234.56,)]),
    ("1'234", [(1234.0,)]),
    ("12'500 €", [(12500.0,), "€"]),
    ("0.125", [(0.125,)]),
    (".5", [(0.5,)]),
    ("01.234.567", ["01.234.567"]),
    ("-3", [(-3.0,)]),
    # lettres
    ("septante et un", [(71.0,)]),
    ("huitante-deux", [(82.0,)]),
    ("octante", [(80.0,)]),
    ("nonante-neuf", [(99.0,)]),
    ("vingt et une", [(21.0,)]),
    ("quarante-neuf", [(49.0,)]),
    ("dix-neuf cent quatre-vingt-dix-neuf", [(1999.0,)]),
    ("forty-nine", [(49.0,)]),
    ("one hundred and one", [(101.0,)]),
    ("hundred", [(100.0,)]),
    ("thirteen ten", [(1310.0,)]),
    ("nineteen eighty-four", [(1984.0,)]),
    ("twenty twenty-five", [(2025.0,)]),
    ("moins trois", [(-3.0,)]),
    ("minus five", [(-5.0,)]),
    ("5 moins 3", [(5.0,), "moins", (3.0,)]),
    ("dix moins trois", [(10.0,), "moins", (3.0,)]),
    ("un seul", [(1.0,), "seul"]),
    ("only one", ["only", (1.0,)]),
    ("un chat", ["un", "chat"]),
    ("trois milliards deux cents millions", [(3_200_000_000.0,)]),
    ("50 cents", [(50.0,), "cents"]),
    # abrégés : seulement devant ou derrière une monnaie, sauf « k »
    ("15 k€", [(15_000.0,), "€"]),
    ("$3M", [(3_000_000.0,), "$"]),
    ("2 Md €", [(2_000_000_000.0,), "€"]),
    ("$4bn", [(4_000_000_000.0,), "$"]),
    ("10 k", [(10_000.0,)]),
    ("3 m", [(3.0,), "m"]),
    ("la 3 m €", ["la", (3_000_000.0,), "€"]),
    # dates
    ("18 février 1921", ["18/2/1921"]),
    ("February 18, 1921", ["18/2/1921"]),
    ("January 31, 2024 at 5", ["31/1/2024", "at", (5.0,)]),
    ("le 1 janvier 1000 ok", ["le", "1/1/1000", "ok"]),
    ("31 décembre 2999", ["31/12/2999"]),
    ("32 mars 2024", [(32.0,), "mars", (2024.0,)]),
    ("3 mars 999", [(3.0,), "mars", (999.0,)]),
    ("3 mars 3000", [(3.0,), "mars", (3000.0,)]),
    ("3 mars", [(3.0,), "mars"]),
    ("3 chats 2024", [(3.0,), "chats", (2024.0,)]),
    # heures
    ("5 pm", [(17.0,), "h"]),
    ("12 pm", [(12.0,), "h"]),
    ("12 am", [(0.0,), "h"]),
    ("9 am ok", [(9.0,), "h", "ok"]),
    ("9.30 am", [(9.5,), "h"]),
    ("5:30 PM", [(17.5,), "h"]),
    ("13 pm", [(13.0,), "pm"]),
    ("0 am", [(0.0,), "am"]),
    ("I am 5", ["i", "am", (5.0,)]),
    ("10h30", [(10.5,), "h"]),
    ("10h00", [(10.0,), "h"]),
    ("10 h 59 min fin", [(10 + 59 / 60,), "h", "fin"]),
    ("10 h 15 fin", [(10.25,), "h", "fin"]),
    ("10 h 60", [(10.0,), "h", (60.0,)]),
    ("1,5 h 30", [(1.5,), "h", (30.0,)]),
    # fractions, unités, signes
    ("3/4", [(0.75,)]),
    ("3/0", ["3/0"]),
    ("1/2/3", ["1/2/3"]),
    ("$5 net", [(5.0,), "$", "net"]),
    ("5 $ 6", [(5.0,), "$", (6.0,)]),
    ("20 pour cent", [(20.0,), "%"]),
    ("20 per cent net", [(20.0,), "%", "net"]),
    ("20 pour Paul", [(20.0,), "pour", "paul"]),
    ("20 °C", [(20.0,), "°", "celsius"]),
    ("68 °F", [(68.0,), "°", "fahrenheit"]),
    ("vitamine c", ["vitamine", "c"]),
]


@pytest.mark.parametrize(("texte", "attendu"), LECTURES, ids=[t for t, _ in LECTURES])
def test_lecture_exacte(texte: str, attendu: list[object]) -> None:
    lus = [x.valeurs if x.est_nombre else x.forme for x in jetons(texte)]
    assert [v if isinstance(v, str) else pytest.approx(v) for v in attendu] == lus


VRAI, FAUX, MUET = True, False, None
# Question, référence (texte, ou nombre déclaré), réponse, verdict. Le silence compte autant que le reste.
VERDICTS: list[tuple[str, str | float, str, bool | None]] = [
    # sujet repris
    ("Quelle est la capitale de l'Australie ?", "Canberra", "La capitale de l'Australie est Canberra.", VRAI),
    ("Quelle est la capitale de l'Australie ?", "Canberra", "La capitale de l'Autriche est Canberra.", MUET),
    ("Quelle est la capitale de l'Australie ?", "Canberra", "La capitale est Canberra.", MUET),
    ("What is the capital of Peru?", "Lima", "The capital of Peru is Lima.", VRAI),
    ("What was the capital of Peru?", "Lima", "The capital of Peru is Lima.", MUET),
    ("Quelle est la capitale de ce pays : Pérou ?", "Lima", "La capitale du Pérou est Lima.", VRAI),
    (
        "D'après le document, quelle est la capitale de ce pays : Pérou ?",
        "Lima",
        "D'après le document, la capitale du Pérou est Lima.",
        VRAI,
    ),
    # casse
    ("Quelle ville ?", "Lyon", "lyon", VRAI),
    ("Quelle ville ?", "Lyon", "LYON", MUET),
    ("Quel symbole ?", "Co", "CO", MUET),
    ("Quel animal ?", "Âne", "âne", MUET),  # trois lettres : la casse compte
    ("Quel animal ?", "Loup", "loup", VRAI),
    # unités
    ("Quelle durée ?", "2 heures", "2 h", VRAI),
    ("Quelle durée ?", "2 heures", "3 h", FAUX),
    ("Quelle durée ?", "2 heures", "3 jours", MUET),
    ("Quelle durée ?", "2 heures", "3", MUET),
    ("Quel prix ?", "30 €", "30 euros", VRAI),
    ("Quel prix ?", "30 €", "45 euros", FAUX),
    ("Quel prix ?", "30 €", "45 $", MUET),
    ("Quel prix ?", "30 €", "30 EUR", VRAI),
    ("Quelle longueur ?", "5 km", "5 KM", MUET),
    ("Combien de mètres ?", 12, "12 m", VRAI),
    ("Combien de mètres ?", 12, "15 m", FAUX),
    ("Combien d'heures ?", 12, "12 heures", VRAI),
    ("How many days?", 14, "14 days", VRAI),
    ("How much days?", 14, "16 days", FAUX),
    ("Combien pour des mètres ?", 12, "12 m", MUET),
    ("Quel pourcentage ?", 75, "75 %", VRAI),
    ("Quel pourcentage ?", 75, "60 %", FAUX),
    ("Combien de pommes ?", 9, "9 pommes", VRAI),
    ("Combien de pommes ?", 9, "9 poires", MUET),
    # calcul affiché
    ("Combien font 7 fois 15 ?", 105, "7 × 15 = 105", VRAI),
    ("Combien font 7 fois 15 ?", 105, "7 × 15 = 115", FAUX),
    ("Combien font 7 fois 15 ?", 105, "7 × 15 et 105", MUET),
    ("Combien font 7 fois 15 ?", 105, "7 et 115", MUET),
    ("Combien font 7 fois 1 ?", 7, "7 × 1 = 7", MUET),  # 7 est aussi dans la question
    ("Combien ?", "105", "100 + 5 = 105", MUET),
    # valeurs proches : arrondi, signe, année courte, échelle
    ("Combien ?", 1234, "1200", MUET),
    ("Combien ?", 1234, "1300", FAUX),
    ("Combien ?", 12, "-12", MUET),
    ("Combien ?", 12, "10", FAUX),
    ("Combien ?", 12, "0", FAUX),
    ("Quelle année ?", 1996, "96", MUET),
    ("Combien ?", 996, "96", FAUX),
    ("Combien ?", 1.55, "1,6", MUET),
    ("Combien ?", 1.55, "1,8", FAUX),
    ("Combien ?", 12, "12000", MUET),
    ("Combien ?", 1000, "1001", MUET),
    ("Combien ?", 1, "une", VRAI),
    ("Combien ?", 5, "une réponse : 6", FAUX),
    ("Combien ?", 1, "un nombre : 6", MUET),
    ("Combien ?", 1.5, "1,500", MUET),  # 1 500, à l'anglaise ?
    ("Combien ?", 1500, "1,500", VRAI),
    # inconnues, listes, plages
    ("Que vaut x ?", 3, "x = 3", MUET),
    ("Quels jours ?", "lundi, mardi", "Lundi et mardi", VRAI),
    ("Quels jours ?", "lundi, mardi", "Mardi et lundi", MUET),
    ("Quels jours ?", "lundi, mardi", "Lundi", MUET),
    ("Quels jours ?", "lundi, mardi", "lundi au mardi", MUET),
    ("Où ?", "Lyon", "À Lyon.", VRAI),
    ("Où ?", "Lyon", "Lyon demain", MUET),
    # codes : à l'identique
    ("Quelle salle ?", "12a", "12a", VRAI),
    ("Quelle salle ?", "12a", "12b", MUET),
    ("Quel numéro ?", "0042", "0042", VRAI),
    ("Quel numéro ?", "0042", "0043", MUET),
    ("Quelle version ?", "3.10", "3.10", VRAI),
    ("Quelle version ?", "3.10", "3.11", MUET),
    ("Quel prix ?", "1.500 €", "1.500 €", VRAI),
    ("Quel prix ?", "1.500 €", "1700 €", MUET),
    ("Quelle durée ?", "1.30 h", "1.50 h", MUET),
    ("Quel compte ?", "1234567890123456", "1234567890123457", MUET),
    ("Quel compte ?", "12345678901", "12345678999", MUET),
    ("Quel mot de passe ?", "admin", "admin.", VRAI),
    ("Quel mot de passe ?", "admin", "C'est admin", MUET),
    ("Quel numéro composer ?", "*100#", "*100#", VRAI),
    # oui et non
    ("Est-ce ouvert ?", "Oui", "oui", VRAI),
    ("Est-ce ouvert ?", "Oui", "Non.", FAUX),
    ("Est-ce ouvert ?", "Non", "No", VRAI),
    ("Est-ce ouvert ?", "Oui", "Oui, le lundi", MUET),
    ("N'est-ce pas ouvert ?", "Oui", "Non", MUET),
    ("Est-ce ouvert ?", "Oui", "Lyon", MUET),
    ("Est-ce vrai ? Est-ce faux ?", "Oui", "Non", MUET),
    # listes : chaque partie à sa place
    ("Les cinq premiers termes de Fibonacci ?", "1, 1, 2, 3, 5", "1, 2, 3, 5", MUET),
    ("Les cinq premiers termes de Fibonacci ?", "1, 1, 2, 3, 5", "1 ; 1 ; 2 ; 3 ; 5", VRAI),
    ("Trie 4, 2, 9, 2.", "2, 2, 4, 9", "2, 4, 9", MUET),
    ("Les cinq premiers nombres premiers ?", "2, 3, 5, 7, 11", "2, 3, 5, 7, 11, 2", MUET),
    ("Quelles couleurs ?", "bleu, blanc, rouge", "bleu blanc bleu rouge", MUET),
    ("Quelles couleurs ?", "bleu, blanc, rouge", "Bleu, blanc et rouge.", VRAI),
    # signes que la lecture en mots efface : à l'identique ou au juge
    ("Domaine de ln ?", "]0;+∞[", "[0;+∞[", MUET),
    ("Domaine de ln ?", "]0;+∞[", "]0;+∞[", VRAI),
    ("Quel intervalle ?", "]2,5]", "[2,5[", MUET),
    ("Which interval?", "(0, 1)", "[0, 1)", MUET),
    ("La moyenne de a et b ?", "(a + b) / 2", "a + b / 2", MUET),
    ("Le deuxième élément ?", "t[1]", "t[2]", MUET),
    ("Le premier élément ?", "notes[0]", "notes", MUET),
    ("Le premier élément ?", "notes", "notes[0]", MUET),
    ("Quelle ville ?", "Lyon", "Lyon [1].", VRAI),
    ("Quelle ville ?", "Lyon", "Lyon.【4†source】", VRAI),
    ("L'image de A ?", "A'", "C'est A.", MUET),
    ("Écrire 120 ?", "5!", "5", MUET),
    ("La négation de A ?", "!A", "A", MUET),
    ("L'opposé de -x ?", "- x", "x", MUET),
    ("Le constructeur ?", "__init__", "init", MUET),
    ("Le constructeur ?", "__init__", "__init__", VRAI),
    ("2 puissance 10 en Python ?", "2**10", "210", MUET),
    ("Combien ?", 9, "3**2", MUET),
    ("Combien ?", 1000, "10³", MUET),
    ("Combien ?", 9, "« 9 »", VRAI),
    ("Combien ?", 9, "**`9`**", VRAI),
    ("Combien ?", 9, "# 9 !", MUET),
    ("Quelle ville ?", "Lyon", "Lyon !", VRAI),
    ("Quelle ville ?", "Lyon", "- Lyon", VRAI),
    ("Quelle ville ?", "Lyon", "L'yon", MUET),
    ("Le participe passé ?", "né", "née", MUET),
    ("Le participe passé ?", "né", "C'est né.", VRAI),
    ("Comment dit-on « where » ?", "où", "where", MUET),
    ("Quel poids ?", "5 tonnes", "5 tons", MUET),
    # voisinage : valeur usuelle, tronquée, autre échelle
    ("Que vaut pi ?", 3.14159, "3,1415", MUET),
    ("Que vaut pi ?", 3.14159, "3,5", FAUX),
    ("Quel pourcentage ?", "66,67 %", "66,66 %", MUET),
    ("La vitesse du son ?", 343, "340", MUET),
    ("La vitesse du son ?", 343, "300", FAUX),
    ("Combien font 7 fois 107 ?", 749, "746", FAUX),
    ("7 × 107 ?", 749, "746", FAUX),
    ("Combien ?", 749, "746", MUET),
    ("Le zéro absolu ?", -273.15, "0 K", MUET),
    ("L'eau bout à ?", 100, "373 K", MUET),
    ("L'eau bout à ?", "100 degrees", "212 degrees", MUET),
    ("What time does it close?", 18, "At 6.", MUET),
    ("What time does it close?", 18, "At 9.", FAUX),
    ("Quel prix ?", 0.06, "Six cents.", MUET),
    ("Quel format ?", 5, "h am/pm", MUET),
    ("Quel format ?", 5, "H pm", MUET),
    ("Quel nom d'utilisateur ?", "Admin", "admin", MUET),
    ("Quelle date ?", "March 4, 2025", "March 4, 2025", VRAI),
    # longueur
    ("Où ?", "Lyon", "C'est " * 49 + "Lyon.", VRAI),
    ("Où ?", "Lyon", "C'est " * 50 + "Lyon.", MUET),
]


@pytest.mark.parametrize(("question", "attendue", "reponse", "verdict"), VERDICTS)
def test_verdict_exact(question: str, attendue: str | float, reponse: str, verdict: bool | None) -> None:
    numerique = None if isinstance(attendue, str) else float(attendue)
    assert verdict_certain(question, [str(attendue)], numerique, reponse) is verdict
