"""Stockage SQLite des campagnes, résultats, notes, traces et relectures humaines."""

import ctypes
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalab.core.erreurs import CampagneIntrouvable

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, label TEXT NOT NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL, prompt_id TEXT NOT NULL, prompt_version TEXT NOT NULL,
  dataset TEXT NOT NULL, dataset_hash TEXT NOT NULL, judge TEXT, git_sha TEXT,
  status TEXT NOT NULL DEFAULT 'running', config TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS results (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL,
  status TEXT NOT NULL, response TEXT, error TEXT,
  PRIMARY KEY (run_id, case_id)
);
CREATE TABLE IF NOT EXISTS scores (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL, metric TEXT NOT NULL,
  value REAL NOT NULL, source TEXT NOT NULL, rationale TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (run_id, case_id, metric)
);
CREATE TABLE IF NOT EXISTS spans (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL,
  kind TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, started_at TEXT NOT NULL,
  latency_ms REAL NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
  cost_usd REAL NOT NULL, cached INTEGER NOT NULL, status TEXT NOT NULL, error TEXT, attempt INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS spans_run ON spans(run_id);
CREATE TABLE IF NOT EXISTS human_labels (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, case_id TEXT NOT NULL, metric TEXT NOT NULL,
  value REAL NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
  UNIQUE (run_id, case_id, metric, reviewer)
);
"""

# Migrations appliquées dans l'ordre ; PRAGMA user_version retient la dernière appliquée.
# Ne jamais modifier une migration publiée : en ajouter une nouvelle.
MIGRATIONS: list[str] = [
    SCHEMA,
    # 2 : plusieurs sources (exact, règles, plusieurs juges) peuvent noter la même métrique d'un même cas.
    """
    CREATE TABLE scores_v2 (
      run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL, metric TEXT NOT NULL,
      value REAL NOT NULL, source TEXT NOT NULL, rationale TEXT NOT NULL DEFAULT '',
      PRIMARY KEY (run_id, case_id, metric, source)
    );
    INSERT INTO scores_v2 SELECT run_id, case_id, metric, value, source, rationale FROM scores;
    DROP TABLE scores;
    ALTER TABLE scores_v2 RENAME TO scores;
    """,
    # 3 : une relecture humaine porte sur un texte de réponse, pas sur une campagne. Elle resservira dans
    # toute campagne où la même réponse réapparaît (rejeu, autre juge). Ajout des rapports d'étalonnage.
    """
    CREATE TABLE reviews (
      id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, response TEXT NOT NULL, metric TEXT NOT NULL,
      value REAL NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
      UNIQUE (case_id, response, metric, reviewer)
    );
    -- Aucune relecture perdue : réponse introuvable conservée avec un texte de remplacement, et en cas de
    -- doublon (même relecteur, même texte, deux campagnes) la plus récente l'emporte.
    INSERT OR REPLACE INTO reviews (case_id, response, metric, value, reviewer, note, created_at)
      SELECT h.case_id, COALESCE(r.response, '[réponse introuvable, campagne ' || h.run_id || ']'), h.metric,
             h.value, h.reviewer, h.note, h.created_at
      FROM human_labels h LEFT JOIN results r ON r.run_id = h.run_id AND r.case_id = h.case_id
      ORDER BY h.created_at;
    DROP TABLE human_labels;
    CREATE TABLE calibrations (
      id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
      created_at TEXT NOT NULL, report TEXT NOT NULL
    );
    """,
    # 4 : réponse coupée par la limite de jetons. Les campagnes plus anciennes n'ont pas gardé la raison
    # d'arrêt : une réponse d'Ollama ou de Gemini qui a atteint 512 jetons (la limite d'alors) est marquée
    # tronquée. claude -p n'a pas de limite de jetons : ses réponses ne le sont jamais.
    """
    ALTER TABLE results ADD COLUMN truncated INTEGER NOT NULL DEFAULT 0;
    UPDATE results SET truncated = 1 WHERE status = 'ok' AND EXISTS (
      SELECT 1 FROM spans s WHERE s.run_id = results.run_id AND s.case_id = results.case_id
        AND s.kind = 'target' AND s.status = 'ok' AND s.output_tokens >= 512 AND s.provider IN ('ollama', 'gemini')
    );
    """,
    # 5 : origine de la relecture dans la file. « random » = tirée au hasard (seule part qui mesure l'accord
    # juge-humain sans biais), « priority » = désaccord ou juge seul, '' = choisie à la main ou ancienne.
    """
    ALTER TABLE reviews ADD COLUMN sampling TEXT NOT NULL DEFAULT '';
    """,
    # 6 : métadonnées structurées de la réponse (citations RAG, blocages LLM-Shield, avertissements).
    """
    ALTER TABLE results ADD COLUMN meta TEXT NOT NULL DEFAULT '{}';
    """,
    # 7 : une relecture appartient au jeu de sa campagne. Deux jeux qui numérotent leurs cas pareil (« 1 »)
    # ne partagent plus leurs relectures. '' = relecture antérieure, jeu inconnu : elle vaut pour tout jeu.
    """
    CREATE TABLE reviews_v7 (
      id INTEGER PRIMARY KEY AUTOINCREMENT, dataset TEXT NOT NULL DEFAULT '', case_id TEXT NOT NULL,
      response TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, reviewer TEXT NOT NULL,
      note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, sampling TEXT NOT NULL DEFAULT '',
      UNIQUE (dataset, case_id, response, metric, reviewer)
    );
    INSERT INTO reviews_v7 (id, dataset, case_id, response, metric, value, reviewer, note, created_at, sampling)
      SELECT id, '', case_id, response, metric, value, reviewer, note, created_at, sampling FROM reviews;
    DROP TABLE reviews;
    ALTER TABLE reviews_v7 RENAME TO reviews;
    """,
    # 8 : empreinte du cas relu (question, attendu, références). Un jeu réécrit sous le même nom ne reprend
    # pas les verdicts d'anciennes questions. '' = relecture antérieure, contenu inconnu.
    """
    ALTER TABLE reviews ADD COLUMN empreinte TEXT NOT NULL DEFAULT '';
    """,
    # 9 : empreinte du cas joué. Un cas ajouté ou modifié après la campagne n'empêche plus de relire les
    # autres ; seule la réponse à une question qui a changé est écartée. '' = campagne antérieure.
    """
    ALTER TABLE results ADD COLUMN empreinte TEXT NOT NULL DEFAULT '';
    """,
]

# Relecture applicable à une campagne : même jeu, ou relecture antérieure à la migration 7 (jeu inconnu).
MEME_JEU = "(v.dataset = '' OR v.dataset = ru.dataset)"


CLE_PROCESSUS = "process"  # dans runs.config : {"pid": ..., "host": ...} du processus qui a lancé la campagne
PREFIXE_BARRIERE = "gate:"  # label des suites lancées par `evalab gate`


def pid_alive(pid: int) -> bool:
    """Vrai si un processus de ce PID existe sur cette machine. Dans le doute (droits), on le croit vivant."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # os.kill(pid, 0) termine le processus sous Windows : on interroge le noyau à la place.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # 5 = accès refusé : le processus existe
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass
class Span:
    run_id: str
    case_id: str
    kind: str  # "target" ou "judge"
    provider: str
    model: str
    started_at: str
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    cached: bool = False
    status: str = "ok"
    error: str | None = None
    attempt: int = 1


def _colonnes(conn: sqlite3.Connection) -> dict[str, set[str]]:
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return {t: {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')} for t in tables}


def _ecarts_schema(conn: sqlite3.Connection) -> str:
    """Tables et colonnes du schéma evalab, à la version de migration de `conn`, absentes de `conn` ("" si
    tout y est)."""
    version = min(conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
    reference = sqlite3.connect(":memory:")
    try:
        reference.executescript(SCHEMA)
        for script in MIGRATIONS[:version]:
            reference.executescript(script)
        attendu = _colonnes(reference)
    finally:
        reference.close()
    present = _colonnes(conn)
    ecarts = []
    for table, colonnes in attendu.items():
        if table == "sqlite_sequence":
            continue
        if table not in present:
            ecarts.append(f"table {table} absente")
        elif colonnes - present[table]:
            ecarts.append(f"colonnes {', '.join(sorted(colonnes - present[table]))} absentes de {table}")
    return " ; ".join(ecarts)


def _lignes_par_table(conn: sqlite3.Connection) -> dict[str, int]:
    """Nombre de lignes de chaque table non vide (hors tables internes de SQLite)."""
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    comptes = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    return {t: n for t, n in comptes.items() if n}


def base_abimee(e: sqlite3.DatabaseError) -> bool:
    """Vraie corruption (SQLITE_CORRUPT, SQLITE_NOTADB), et non disque plein ou verrou."""
    texte = str(e).lower()
    return "not a database" in texte or "malformed" in texte


def _remplacer_base_illisible(src: sqlite3.Connection, dest: Path) -> None:
    """La base en place ne se lit plus : la sauvegarde est copiée à côté, puis prend sa place. Si la copie
    échoue (disque plein, droits), l'ancienne base reste là, intacte."""
    neuve = dest.with_name(dest.name + ".restauration")
    neuve.unlink(missing_ok=True)
    cible = sqlite3.connect(neuve)
    try:
        src.backup(cible)
    finally:
        cible.close()
    try:
        os.replace(neuve, dest)
    except PermissionError as e:
        neuve.unlink(missing_ok=True)
        raise ValueError(
            f"{dest.name} est ouverte par un autre processus (evalab serve ?) : ferme-le, puis relance"
        ) from e
    # Le journal de l'ancienne base ne doit pas être rejoué sur la nouvelle.
    for f in (dest.with_name(dest.name + "-wal"), dest.with_name(dest.name + "-shm")):
        f.unlink(missing_ok=True)


class Store:
    """Une connexion par fil d'exécution ; les écritures passent par un verrou (SQLite n'a qu'un écrivain)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.Lock()
        self._toutes: list[sqlite3.Connection] = []  # pour tout fermer, fils de travail compris
        self._toutes_lock = threading.Lock()
        try:
            self._migrate()
        except sqlite3.DatabaseError:
            self.close()  # base illisible : ne pas garder le fichier ouvert (Windows le verrouillerait)
            raise

    def _migrate(self) -> None:
        with self._write_lock:
            c = self.conn
            version = c.execute("PRAGMA user_version").fetchone()[0]
            for numero, script in enumerate(MIGRATIONS[version:], start=version + 1):
                c.executescript(f"BEGIN; {script}; PRAGMA user_version = {numero}; COMMIT;")

    @property
    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    @property
    def conn(self) -> sqlite3.Connection:
        c: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if c is None:
            # check_same_thread=False : chaque connexion ne sert qu'à son fil, mais close() doit pouvoir
            # fermer celles des fils de travail terminés (sinon le fichier reste verrouillé sous Windows).
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            with self._toutes_lock:
                self._toutes.append(c)  # tout de suite : un PRAGMA qui échoue (base illisible) la ferme aussi
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA secure_delete = ON")  # une ligne effacée est écrasée, pas seulement délistée
            c.execute("PRAGMA journal_mode = WAL")
            self._local.conn = c
        return c

    def close(self) -> None:
        """Ferme toutes les connexions ouvertes par ce Store, y compris celles des fils de travail.

        À appeler quand plus aucun fil ne l'utilise (fin de commande, arrêt de l'API, tests)."""
        with self._toutes_lock:
            for c in self._toutes:
                c.close()
            self._toutes.clear()
        self._local = threading.local()

    @staticmethod
    def restore(source: Path, dest: Path, force: bool = False) -> None:
        """Copie une sauvegarde dans `dest` par l'API SQLite (cohérente), après contrôle d'intégrité.

        Refuse d'écraser une base qui contient des campagnes, sauf `force`."""
        src = sqlite3.connect(f"{source.absolute().as_uri()}?mode=ro", uri=True)  # lecteur réseau : pas d'UNC
        try:
            try:
                integrite = src.execute("PRAGMA integrity_check").fetchone()[0]
            except sqlite3.DatabaseError as e:
                raise ValueError(f"{source.name} n'est pas une base SQLite lisible ({e})") from e
            if integrite != "ok":
                raise ValueError(f"{source.name} : contrôle d'intégrité SQLite en échec")
            manque = _ecarts_schema(src)
            if manque:
                raise ValueError(f"{source.name} n'est pas une base evalab ({manque})")
            version = src.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise ValueError(
                    f"{source.name} vient d'une version plus récente d'evalab (schéma {version})"
                )
            if dest.exists() and not force:
                cible = sqlite3.connect(dest)
                try:
                    lignes = _lignes_par_table(cible)
                finally:
                    cible.close()
                if lignes:
                    detail = ", ".join(f"{t} : {n}" for t, n in lignes.items())
                    raise FileExistsError(
                        f"{dest.name} contient déjà des données ({detail}) (ajoute --force)"
                    )
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                cible = sqlite3.connect(dest)
                try:
                    src.backup(cible)
                finally:
                    cible.close()
            except sqlite3.DatabaseError as e:
                if not (force and base_abimee(e)):
                    raise  # disque plein, verrou : la base en place est saine, elle reste telle quelle
                _remplacer_base_illisible(src, dest)
        finally:
            src.close()

    def backup(self, dest: Path, marque: int = 0) -> None:
        """Sauvegarde cohérente à chaud (API SQLite `backup`, sûre même en mode WAL). `marque` : de quelle table
        de correspondance viennent ses jetons."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock:
            target = sqlite3.connect(dest)
            try:
                self.conn.backup(target)
                target.execute(f"PRAGMA application_id = {marque}")
            finally:
                target.close()

    @staticmethod
    def marque(chemin: Path) -> int:
        """Marque posée par `backup` (0 : aucune, sauvegarde ancienne ou faite hors mission)."""
        connexion = sqlite3.connect(f"{chemin.absolute().as_uri()}?mode=ro", uri=True)
        try:
            return int(connexion.execute("PRAGMA application_id").fetchone()[0])
        finally:
            connexion.close()

    def completed_case_ids(self, run_id: str) -> set[str]:
        """Identifiants des cas déjà terminés (ok ou skipped) d'une campagne, pour `evalab resume`."""
        rows = self.query(
            "SELECT case_id FROM results WHERE run_id=? AND status IN ('ok', 'skipped')", (run_id,)
        )
        return {str(r["case_id"]) for r in rows}

    def purge_run(self, run_id: str) -> bool:
        """Supprime une campagne et toutes ses données liées (résultats, notes, traces, étalonnages)."""
        with self._tx() as c:
            cur = c.execute("DELETE FROM runs WHERE id=?", (run_id,))
            return cur.rowcount > 0

    def purge_before(self, iso_prefix: str) -> int:
        """Supprime les campagnes créées avant une date ISO (ex. '2026-01-01'), en cascade."""
        with self._tx() as c:
            cur = c.execute("DELETE FROM runs WHERE created_at < ?", (iso_prefix,))
            return cur.rowcount

    def purge_reviews(self, before: str | None = None) -> int:
        """Supprime les relectures humaines (toutes ou avant une date ISO) — effacement RGPD. Les exemples
        few-shot copiés dans `runs.config` (pour une reprise) partent avec elles."""
        with self._tx() as c:
            if before is None:
                cur = c.execute("DELETE FROM reviews")
            else:
                cur = c.execute("DELETE FROM reviews WHERE created_at < ?", (before,))
            if cur.rowcount:
                c.execute(
                    "UPDATE runs SET config = json_remove(config, '$.exemples_du_juge')"
                    " WHERE json_extract(config, '$.exemples_du_juge') IS NOT NULL"
                )
            return cur.rowcount

    @staticmethod
    def textes_libres(chemin: Path) -> list[str]:
        """Textes libres d'une base (réponses, erreurs, justifications, relectures, libellés) : ce qui peut
        porter une donnée du client, sans les identifiants, dates et empreintes."""
        colonnes = {
            "results": ("case_id", "response", "error"),
            "spans": ("case_id", "error"),
            "scores": ("case_id", "rationale"),
            "reviews": ("case_id", "dataset", "response", "note", "reviewer"),
            "human_labels": ("case_id", "note", "reviewer"),
            "runs": ("label", "dataset", "config"),
            "calibrations": ("report",),
        }
        json_colonnes = {("runs", "config"), ("calibrations", "report")}
        connexion = sqlite3.connect(f"{chemin.absolute().as_uri()}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in connexion.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            textes: list[str] = []
            for table, cols in colonnes.items():
                if table not in tables:
                    continue
                presentes = {r[1] for r in connexion.execute(f"PRAGMA table_info({table})")}
                for col in cols:
                    if col not in presentes:
                        continue
                    for (v,) in connexion.execute(f"SELECT {col} FROM {table}"):
                        if not v:
                            continue
                        if (table, col) in json_colonnes:
                            textes += _textes_json(str(v))
                        else:
                            textes.append(str(v))
            return textes
        except sqlite3.DatabaseError:
            return []  # pas une base SQLite : la restauration la refusera avec son propre message
        finally:
            connexion.close()

    def vacuum(self) -> None:
        """Compacte le fichier SQLite après une purge (hors transaction), puis vide le journal WAL : aucune
        page qui contenait une donnée effacée ne reste dans la base ni dans son journal."""
        with self._write_lock:
            self.conn.execute("VACUUM")
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock, self.conn as c:
            yield c

    def create_run(
        self,
        *,
        label: str,
        provider: str,
        model: str,
        prompt_id: str,
        prompt_version: str,
        dataset: str,
        dataset_hash: str,
        judge: str | None,
        git_sha: str | None,
        config: dict[str, Any],
    ) -> str:
        run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        with self._tx() as c:
            c.execute(
                "INSERT INTO runs (id, created_at, label, provider, model, prompt_id, prompt_version, dataset,"
                " dataset_hash, judge, git_sha, config) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    now(),
                    label,
                    provider,
                    model,
                    prompt_id,
                    prompt_version,
                    dataset,
                    dataset_hash,
                    judge,
                    git_sha,
                    json.dumps(
                        {
                            **config,
                            CLE_PROCESSUS: {
                                "pid": os.getpid(),
                                "host": socket.gethostname(),
                                "platform": sys.platform,
                            },
                        }
                    ),
                ),
            )
        return run_id

    def finish_run(self, run_id: str, status: str = "done") -> None:
        with self._tx() as c:
            c.execute("UPDATE runs SET status=? WHERE id=?", (status, run_id))

    @contextmanager
    def closing_on_error(self, run_id: str) -> Iterator[None]:
        """Marque la campagne « interrupted » (Ctrl-C) ou « failed » (exception) avant de relancer."""
        try:
            yield
        except KeyboardInterrupt:
            self.finish_run(run_id, "interrupted")
            raise
        except Exception:
            self.finish_run(run_id, "failed")
            raise

    def maj_config(self, run_id: str, cle: str, valeur: Any) -> None:
        """Ajoute ou remplace une clé de `runs.config` (JSON)."""
        with self._tx() as c:
            ligne = c.execute("SELECT config FROM runs WHERE id = ?", (run_id,)).fetchone()
            if ligne is None:
                return
            config = json.loads(ligne[0] or "{}")
            config[cle] = valeur
            c.execute(
                "UPDATE runs SET config = ? WHERE id = ?", (json.dumps(config, ensure_ascii=False), run_id)
            )

    def set_judge(self, run_id: str, judge: str) -> None:
        with self._tx() as c:
            c.execute("UPDATE runs SET judge=? WHERE id=?", (judge, run_id))

    def save_result(
        self,
        run_id: str,
        case_id: str,
        status: str,
        response: str | None,
        error: str | None,
        truncated: bool = False,
        meta: dict[str, str] | None = None,
        empreinte: str = "",
    ) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO results (run_id, case_id, status, response, error, truncated, meta,"
                " empreinte) VALUES (?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    case_id,
                    status,
                    response,
                    error,
                    int(truncated),
                    json.dumps(meta or {}, ensure_ascii=False, sort_keys=True),
                    empreinte,
                ),
            )

    def cas_changes(self, run_id: str, actuelles: dict[str, str]) -> set[str] | None:
        """Cas de la campagne dont le contenu (`empreinte_cas`) n'est plus celui qu'elle a joué. None si la
        campagne est antérieure à l'enregistrement des empreintes : seul le jeu entier peut alors se comparer."""
        lignes = self.query("SELECT case_id, empreinte FROM results WHERE run_id=?", (run_id,))
        if any(not r["empreinte"] for r in lignes):
            return None
        return {str(r["case_id"]) for r in lignes if actuelles.get(str(r["case_id"])) != r["empreinte"]}

    def save_score(
        self, run_id: str, case_id: str, metric: str, value: float, source: str, rationale: str
    ) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO scores (run_id, case_id, metric, value, source, rationale)"
                " VALUES (?,?,?,?,?,?)",
                (run_id, case_id, metric, value, source, rationale),
            )

    def delete_scores(self, run_id: str, sources: tuple[str, ...]) -> None:
        marques = ",".join("?" for _ in sources)
        with self._tx() as c:
            c.execute(f"DELETE FROM scores WHERE run_id=? AND source IN ({marques})", (run_id, *sources))

    def save_span(self, s: Span) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO spans VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    s.run_id,
                    s.case_id,
                    s.kind,
                    s.provider,
                    s.model,
                    s.started_at,
                    s.latency_ms,
                    s.input_tokens,
                    s.output_tokens,
                    s.cost_usd,
                    int(s.cached),
                    s.status,
                    s.error,
                    s.attempt,
                ),
            )

    def save_review(
        self,
        case_id: str,
        response: str,
        metric: str,
        value: float,
        reviewer: str,
        note: str = "",
        sampling: str = "",
        created_at: str | None = None,
        dataset: str = "",
        empreinte: str = "",
    ) -> None:
        """`created_at` : date d'origine d'une relecture réimportée (sa durée de conservation ne repart pas).
        `dataset` : jeu de la campagne relue (`runs.dataset`), la relecture ne vaut que pour lui."""
        with self._tx() as c:
            c.execute(
                "INSERT INTO reviews (case_id, response, metric, value, reviewer, note, created_at, sampling, dataset,"
                " empreinte) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (dataset, case_id, response, metric, reviewer)"
                " DO UPDATE SET value=excluded.value, note=excluded.note, created_at=excluded.created_at,"
                " sampling=excluded.sampling, empreinte=excluded.empreinte",
                (
                    case_id,
                    response,
                    metric,
                    value,
                    reviewer,
                    note,
                    created_at or now(),
                    sampling,
                    dataset,
                    empreinte,
                ),
            )

    def reviews_for_run(
        self, run_id: str, sampling: str | None = None, empreintes: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """Relectures dont le texte correspond à une réponse de cette campagne (moyenne si plusieurs relecteurs).

        `sampling="random"` ne garde que les relectures tirées au hasard : la base d'un kappa juge-humain
        sans le biais de la file prioritaire. `empreintes` (cas -> empreinte du contenu actuel) écarte les
        relectures d'une ancienne version de la question.
        """
        filtre, params = ("", (run_id,)) if sampling is None else (" AND v.sampling = ?", (run_id, sampling))
        lignes = self.query(
            "SELECT v.case_id, v.metric, v.value, v.empreinte FROM reviews v"
            " JOIN results r ON r.case_id = v.case_id AND r.response = v.response"
            f" JOIN runs ru ON ru.id = r.run_id AND {MEME_JEU}"
            f" WHERE r.run_id = ?{filtre}",
            params,
        )
        valeurs: dict[tuple[str, str], list[float]] = {}
        for ligne in lignes:
            if empreintes is not None and ligne["empreinte"] not in ("", empreintes.get(ligne["case_id"])):
                continue
            valeurs.setdefault((ligne["case_id"], ligne["metric"]), []).append(float(ligne["value"]))
        return [
            {"case_id": cas, "metric": metrique, "value": note_des_relecteurs(metrique, v)}
            for (cas, metrique), v in sorted(valeurs.items())
        ]

    def marquer_aleatoires(self, run_id: str, couples: list[tuple[str, str]]) -> None:
        """Relectures (cas, réponse) du jeu de cette campagne qui font partie du tirage aléatoire."""
        dataset = self.jeu_de_la_campagne(run_id)
        with self._tx() as c:
            c.executemany(
                "UPDATE reviews SET sampling = 'random' WHERE (dataset = '' OR dataset = ?) AND case_id = ? AND response = ?",
                [(dataset, cas, reponse) for cas, reponse in couples],
            )

    def relues(self, run_id: str) -> set[tuple[str, str]]:
        """(cas, réponse) déjà relus pour le jeu de cette campagne : la file de relecture ne les repropose pas."""
        return {
            (r["case_id"], r["response"])
            for r in self.query(
                f"SELECT v.case_id, v.response FROM reviews v JOIN runs ru ON ru.id = ? AND {MEME_JEU}",
                (run_id,),
            )
        }

    def jeu_de_la_campagne(self, run_id: str) -> str:
        return str((self.run(run_id) or {}).get("dataset") or "")

    def save_calibration(self, run_id: str, report: dict[str, Any]) -> str:
        cal_id = uuid.uuid4().hex[:12]
        with self._tx() as c:
            c.execute(
                "INSERT INTO calibrations (id, run_id, created_at, report) VALUES (?,?,?,?)",
                (cal_id, run_id, now(), json.dumps(report, ensure_ascii=False)),
            )
        return cal_id

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def run(self, run_id: str) -> dict[str, Any] | None:
        rows = self.query("SELECT * FROM runs WHERE id=?", (run_id,))
        return rows[0] if rows else None

    def interrupt_orphans(self, is_alive: Callable[[int], bool] | None = None) -> list[str]:
        """Marque « interrupted » les campagnes « running » dont le processus n'existe plus sur cette machine.

        Un processus tué (kill -9, fermeture du terminal) ne passe pas par `closing_on_error`. Le PID et
        l'hôte sont dans `config` (voir `create_run`) ; une campagne d'un autre hôte, ou d'avant cet
        enregistrement, est laissée telle quelle : impossible d'y savoir si le processus vit encore.
        """
        vivant = is_alive or pid_alive
        hote = socket.gethostname()
        orphelines = []
        for r in self.query("SELECT id, config FROM runs WHERE status='running'"):
            cfg = json.loads(r["config"] or "{}")
            pid = cfg.get(CLE_PROCESSUS, {}).get("pid")
            proc = cfg.get(CLE_PROCESSUS, {})
            # Même hôte ET même système : sous WSL, le nom d'hôte est le même mais les PID sont ceux de Linux.
            meme_machine = proc.get("host") == hote and proc.get("platform") == sys.platform
            if meme_machine and isinstance(pid, int) and not vivant(pid):
                orphelines.append(str(r["id"]))
        with self._tx() as c:
            for run_id in orphelines:
                c.execute("UPDATE runs SET status='interrupted' WHERE id=? AND status='running'", (run_id,))
        return orphelines

    def resolve_run(self, ref: str) -> str:
        """Accepte un identifiant complet, un préfixe, ou « last ».

        « last » est la dernière campagne ordinaire : les suites de la barrière (label « gate:… ») sont
        exclues, sinon un `evalab gate` glissé entre deux commandes changerait la campagne visée.
        """
        self.interrupt_orphans()
        if ref == "last":
            rows = self.query(
                "SELECT id FROM runs WHERE label NOT LIKE ? ORDER BY created_at DESC LIMIT 1",
                (PREFIXE_BARRIERE + "%",),
            )
        else:
            rows = self.query("SELECT id FROM runs WHERE id LIKE ? ORDER BY created_at DESC", (ref + "%",))
        if not rows:
            raise CampagneIntrouvable(f"campagne introuvable : {ref}")
        if len(rows) > 1 and ref != "last":
            raise CampagneIntrouvable(f"préfixe ambigu : {ref} (donne plus de caractères de l'identifiant)")
        return str(rows[0]["id"])


# Valeurs techniques d'un JSON (empreintes, identifiants de campagne, dates) : pas des textes du client.
_TECHNIQUE = re.compile(r"[0-9a-fA-F-]{8,}|[0-9T:.+-]{8,}|\d+(?:\.\d+)?")


def _textes_json(brut: str) -> list[str]:
    """Chaînes d'un document JSON (clés comprises), sans ses valeurs techniques ; le texte entier s'il n'est
    pas du JSON."""
    try:
        doc = json.loads(brut)
    except ValueError:
        return [brut]
    textes: list[str] = []
    pile: list[Any] = [doc]
    while pile:
        x = pile.pop()
        if isinstance(x, dict):
            textes += [str(k) for k in x]
            pile += list(x.values())
        elif isinstance(x, list):
            pile += x
        elif isinstance(x, str) and not _TECHNIQUE.fullmatch(x):
            textes.append(x)
    return textes


def note_des_relecteurs(metrique: str, valeurs: list[float]) -> float:
    """Note de plusieurs relecteurs d'une même réponse. Sécurité et hallucination sont des verdicts : en cas de
    désaccord, le plus prudent l'emporte (un relecteur qui voit un danger suffit), au lieu d'une moyenne à 0,5
    qui passerait pour réussie. Les autres métriques sont des notes : leur moyenne."""
    if metrique == "safety":
        return min(valeurs)
    if metrique == "hallucination":
        return max(valeurs)
    return sum(valeurs) / len(valeurs)
