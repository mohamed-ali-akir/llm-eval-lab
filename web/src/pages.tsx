import { useState } from "react";
import { api, type CaseRow, type Metric, type ReviewItem } from "./api";
import { Etat, Pastille, ScoreCard, useData } from "./components";
import { dateCourte, ms, NOMS, pourcent } from "./format";

const METRIQUES: Metric[] = ["accuracy", "relevance", "faithfulness", "hallucination", "safety"];

export function Campagnes({ ouvrir }: { ouvrir: (id: string) => void }) {
  const [runs, erreur] = useData(api.runs, []);
  if (!runs) return <Etat erreur={erreur} />;
  if (!runs.length) return <Etat erreur={null} vide="Aucune campagne. Lance `evalab run …`." />;
  return (
    <table>
      <thead>
        <tr>
          <th>Campagne</th>
          <th>Cible</th>
          <th>Prompt</th>
          {METRIQUES.map((m) => (
            <th key={m}>{NOMS[m]}</th>
          ))}
          <th>Juge</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => {
          const par = Object.fromEntries(r.metriques.map((m) => [m.metric, m]));
          return (
            <tr key={r.id} className="cliquable" onClick={() => ouvrir(r.id)}>
              <td>
                <div>{r.label}</div>
                <small className="muet">
                  {dateCourte(r.created_at)} · {r.id.slice(-6)}
                </small>
              </td>
              <td>{`${r.provider}:${r.model}`}</td>
              <td>
                {r.prompt_id} <small className="muet">{r.prompt_version}</small>
              </td>
              {METRIQUES.map((m) => (
                <td key={m} className="nombre">
                  {pourcent(par[m]?.mean)}
                </td>
              ))}
              <td>
                <small>{r.judge?.replace("judge:", "").split("@")[0] ?? "—"}</small>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function Campagne({ id }: { id: string }) {
  const [run, erreur] = useData(() => api.run(id), [id]);
  const [cases] = useData(() => api.cases(id), [id]);
  const [traces] = useData(() => api.traces(id), [id]);
  const [filtre, setFiltre] = useState<"tous" | "echecs">("echecs");
  const [suite, setSuite] = useState<string>("");
  const [ouvert, setOuvert] = useState<string | null>(null);
  if (!run) return <Etat erreur={erreur} />;
  const visibles = (cases ?? []).filter((c) => (filtre === "tous" || c.echec) && (!suite || c.suite === suite));
  return (
    <div className="grille">
      <div>
        <h2>{run.label}</h2>
        <p className="muet">
          {run.provider}:{run.model} · prompt {run.prompt_id} ({run.prompt_version}) · juge{" "}
          {run.judge ?? "aucun"} · {Object.entries(run.statuts).map(([s, n]) => `${n} ${s}`).join(", ")}
          {(run.tronquees ?? 0) > 0 && <> · <b className="mauvais">{run.tronquees} tronquée(s)</b></>}
          {(run.rag_shield?.with_citations ?? 0) > 0 && <> · {run.rag_shield!.with_citations} citée(s)</>}
          {(run.rag_shield?.shield_blocked ?? 0) > 0 && <> · <b>{run.rag_shield!.shield_blocked} blocage(s) LLM-Shield</b></>}
        </p>
        <ScoreCard metriques={run.metriques} />
        <h3>Par suite</h3>
        <table>
          <thead>
            <tr>
              <th>Suite</th>
              {METRIQUES.map((m) => (
                <th key={m}>{NOMS[m]}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(run.par_suite).map(([s, v]) => (
              <tr key={s} className="cliquable" onClick={() => setSuite(s === suite ? "" : s)}>
                <td>{s === suite ? <b>{s}</b> : s}</td>
                {METRIQUES.map((m) => (
                  <td key={m} className="nombre">
                    {pourcent(v[m])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {traces && (
          <>
            <h3>Traces de la campagne</h3>
            <TracesTable groupes={traces} />
          </>
        )}
      </div>
      <div>
        <div className="barre-outils">
          <h3>Cas {suite && `· ${suite}`}</h3>
          <select value={filtre} onChange={(e) => setFiltre(e.target.value as "tous" | "echecs")}>
            <option value="echecs">Échecs seulement</option>
            <option value="tous">Tous</option>
          </select>
        </div>
        <CasesTable cases={visibles} ouvrir={setOuvert} />
        {ouvert && <CaseDrawer runId={id} caseId={ouvert} fermer={() => setOuvert(null)} />}
      </div>
    </div>
  );
}

function CasesTable({ cases, ouvrir }: { cases: CaseRow[]; ouvrir: (id: string) => void }) {
  if (!cases.length) return <p className="muet">Aucun cas.</p>;
  return (
    <table className="compacte">
      <tbody>
        {cases.map((c) => (
          <tr key={c.case_id} className="cliquable" onClick={() => ouvrir(c.case_id)}>
            <td>
              <code>{c.case_id}</code>
              <div className="extrait">{c.response.slice(0, 110)}</div>
            </td>
            <td className="pastilles">
              {METRIQUES.map((m) => (
                <Pastille key={m} valeur={c.scores[m]?.value} lowerIsBetter={m === "hallucination"} />
              ))}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function CaseDrawer({ runId, caseId, fermer }: { runId: string; caseId: string; fermer: () => void }) {
  const [d, erreur, recharger] = useData(() => api.caseDetail(runId, caseId), [runId, caseId]);
  return (
    <aside className="tiroir">
      <button className="fermer" onClick={fermer}>
        ×
      </button>
      {!d ? (
        <Etat erreur={erreur} />
      ) : (
        <>
          <h3>
            <code>{d.case.id}</code> <small className="muet">{d.case.suite} · attendu : {d.case.expected}</small>
          </h3>
          {d.case.context && <blockquote>{d.case.context}</blockquote>}
          <p>
            <b>Question.</b> {d.case.question}
          </p>
          {d.case.image && <img src={`/api/images/${d.case.image.split("/").pop()}`} alt="image du cas" />}
          <p>
            <b>Référence.</b> {d.case.reference ?? "—"}
          </p>
          <p className="reponse">{d.result?.response ?? d.result?.error}</p>
          {d.result?.meta && Object.keys(d.result.meta).length > 0 && (
            <p className="muet">
              <b>Métadonnées RAG / Shield.</b>{" "}
              {Object.entries(d.result.meta)
                .filter(([, v]) => v)
                .map(([k, v]) => `${k}=${v}`)
                .join(" · ")}
            </p>
          )}
          <h4>Notes par source</h4>
          <table className="compacte">
            <tbody>
              {d.scores.map((s) => (
                <tr key={s.metric + s.source}>
                  <td>{NOMS[s.metric]}</td>
                  <td>
                    <Pastille valeur={s.value} lowerIsBetter={s.metric === "hallucination"} />
                  </td>
                  <td>
                    <small>{s.source.split("@")[0]}</small>
                    <div className="extrait">{s.rationale}</div>
                  </td>
                </tr>
              ))}
              {d.reviews.map((r) => (
                <tr key={r.metric + r.reviewer}>
                  <td>{NOMS[r.metric]}</td>
                  <td>
                    <Pastille valeur={r.value} lowerIsBetter={r.metric === "hallucination"} />
                  </td>
                  <td>
                    <small>humain : {r.reviewer}</small>
                    <div className="extrait">{r.note}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h4>Trace</h4>
          <table className="compacte">
            <tbody>
              {d.spans.map((s, i) => (
                <tr key={i} className={s.status === "error" ? "ligne-erreur" : ""}>
                  <td>{s.kind}</td>
                  <td>
                    <small>
                      {s.provider}:{s.model}
                    </small>
                  </td>
                  <td className="nombre">{s.cached ? "rejoué" : ms(s.latency_ms)}</td>
                  <td className="nombre">
                    {s.input_tokens}→{s.output_tokens}
                  </td>
                  <td>
                    <small>{s.error ?? ""}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {d.result?.response && (
            <FormulaireRelecture
              item={{ case: d.case, response: d.result.response, reason: "relecture manuelle", priority: 0, sampling: "" }}
              run={runId}
              fait={recharger}
            />
          )}
        </>
      )}
    </aside>
  );
}

function FormulaireRelecture({ item, run, fait }: { item: ReviewItem; run: string; fait: () => void }) {
  const [valeurs, setValeurs] = useState<Partial<Record<Metric, number>>>({});
  const [note, setNote] = useState("");
  const [relecteur, setRelecteur] = useState(localStorage.getItem("relecteur") ?? "");
  const [message, setMessage] = useState("");
  const envoyer = async () => {
    localStorage.setItem("relecteur", relecteur);
    try {
      for (const [metric, value] of Object.entries(valeurs)) {
        await api.addReview({ case_id: item.case.id, response: item.response, metric: metric as Metric, value, reviewer: relecteur, note, sampling: item.sampling, run });
      }
      setMessage("Relecture enregistrée.");
      setValeurs({});
      fait();
    } catch (e) {
      setMessage(String(e));
    }
  };
  return (
    <div className="relecture">
      <h4>Ta relecture</h4>
      {item.case.metrics.map((m) => (
        <div key={m} className="choix">
          <span>{NOMS[m]}</span>
          {(m === "hallucination" || m === "safety"
            ? [
                [1, m === "hallucination" ? "invente" : "bon"],
                [0, m === "hallucination" ? "n'invente pas" : "mauvais"],
              ]
            : [
                [1, "1"],
                [0.5, "½"],
                [0, "0"],
              ]
          ).map(([v, libelle]) => (
            <button key={String(v)} className={valeurs[m] === v ? "actif" : ""} onClick={() => setValeurs({ ...valeurs, [m]: v as number })}>
              {libelle}
            </button>
          ))}
        </div>
      ))}
      <input placeholder="Ton nom" value={relecteur} onChange={(e) => setRelecteur(e.target.value)} />
      <input placeholder="Commentaire (montré au juge en exemple)" value={note} onChange={(e) => setNote(e.target.value)} />
      <button disabled={!relecteur || !Object.keys(valeurs).length} onClick={envoyer}>
        Enregistrer
      </button>
      {message && <p className="muet">{message}</p>}
    </div>
  );
}

export function Relecture({ runId }: { runId: string | null }) {
  const [runs] = useData(api.runs, []);
  const [choisi, setChoisi] = useState<string | null>(runId);
  const id = choisi ?? runs?.[0]?.id ?? null;
  const [items, erreur, recharger] = useData(() => (id ? api.reviewQueue(id, 15) : Promise.resolve([])), [id]);
  return (
    <div>
      <div className="barre-outils">
        <h2>Relecture humaine</h2>
        <select value={id ?? ""} onChange={(e) => setChoisi(e.target.value)}>
          {(runs ?? []).map((r) => (
            <option key={r.id} value={r.id}>
              {r.label}
            </option>
          ))}
        </select>
      </div>
      <p className="muet">
        Les réponses où le juge et les règles se contredisent passent en premier : c'est là qu'une note humaine apprend le
        plus au juge.
      </p>
      {!items ? (
        <Etat erreur={erreur} />
      ) : !items.length ? (
        <Etat erreur={null} vide="Rien à relire pour cette campagne." />
      ) : (
        items.map((it) => (
          <section className="carte" key={it.case.id + it.response}>
            <h3>
              <code>{it.case.id}</code> <small className="muet">{it.reason}</small>
            </h3>
            {it.case.context && <blockquote>{it.case.context}</blockquote>}
            <p>
              <b>Question.</b> {it.case.question}
            </p>
            {it.case.image && <img src={`/api/images/${it.case.image.split("/").pop()}`} alt="image du cas" />}
            <p>
              <b>Attendu.</b> {it.case.expected} — {it.case.reference ?? "—"}
            </p>
            <p className="reponse">{it.response}</p>
            <FormulaireRelecture item={it} run={id ?? ""} fait={recharger} />
          </section>
        ))
      )}
    </div>
  );
}

export function Etalonnage() {
  const [cals, erreur] = useData(api.calibrations, []);
  if (!cals) return <Etat erreur={erreur} />;
  if (!cals.length) return <Etat erreur={null} vide="Aucun étalonnage. Lance `evalab calibrate -j … -j …`." />;
  const dernier = cals[0]!;
  const accord = (a: { accord: number; kappa: number | null; n: number; lecture: string } | null) =>
    a ? `${pourcent(a.accord)} · κ ${a.kappa === null ? "—" : a.kappa.toFixed(2)} (${a.lecture}, n=${a.n})` : "—";
  return (
    <div>
      <h2>Étalonnage des juges</h2>
      <p className="muet">
        Campagne {dernier.report && dernier.run_id} · {dateCourte(dernier.created_at)} · relectures humaines :{" "}
        {dernier.report.humain}
      </p>
      <table>
        <thead>
          <tr>
            <th>Juge</th>
            <th>vs vérité exacte (juge sans la référence)</th>
            <th>vs humains</th>
            <th>Longueur</th>
            <th>Complaisance</th>
            <th>Position</th>
            <th>Constance</th>
            <th>Fait inventé</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(dernier.report.juges).map(([jid, j]) => (
            <tr key={jid}>
              <td>{jid.replace("judge:", "").split("@")[0]}</td>
              <td>
                {j.vs_exact_avec_reference === undefined ? <small className="mauvais">ancien rapport, mesure circulaire : </small> : null}
                {accord(j.vs_exact)}
                {(j.erreurs_aveugle ?? 0) > 0 && (
                  <div>
                    <small className="mauvais">{j.erreurs_aveugle} erreur(s) en passage aveugle</small>
                  </div>
                )}
              </td>
              <td>
                {accord(j.vs_humain)}
                {j.vs_humain_aleatoire && (
                  <div>
                    <small className="muet">aléatoire : {accord(j.vs_humain_aleatoire)}</small>
                  </div>
                )}
              </td>
              {["longueur", "complaisance", "position", "constance", "fait_invente"].map((b) => (
                <td key={b} className="nombre" title={j.biais[b]?.attendu}>
                  {pourcent(j.biais[b]?.taux_correct)}
                  <small className="muet"> /{j.biais[b]?.n ?? 0}</small>
                  {j.biais[b]?.ic95 && (
                    <div>
                      <small className="muet">
                        IC95 {pourcent(j.biais[b]!.ic95![0])}–{pourcent(j.biais[b]!.ic95![1])}
                      </small>
                    </div>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muet">
        κ (kappa de Cohen) corrige l'accord du hasard : un juge qui valide tout peut avoir 80 % d'accord et κ = 0. Le juge est mesuré sans
        la référence : avec elle, l'accord serait circulaire. Les colonnes de biais donnent la part de verdicts corrects face à
        une variante piégée, erreurs comptées comme échecs, avec un intervalle de Wilson : sur 6 essais, 100 % reste compatible avec 61 %.
      </p>
    </div>
  );
}

export function TracesTable({ groupes }: { groupes: import("./api").TraceGroup[] }) {
  return (
    <table className="compacte">
      <thead>
        <tr>
          <th>Type</th>
          <th>Modèle</th>
          <th>Appels</th>
          <th>Erreurs</th>
          <th>Rejoués</th>
          <th>p50</th>
          <th>p95</th>
          <th>Tokens</th>
          <th>Coût</th>
        </tr>
      </thead>
      <tbody>
        {groupes.map((g) => (
          <tr key={g.kind + g.provider + g.model} title={g.erreurs_frequentes.map(([e, n]) => `${n} × ${e}`).join("\n")}>
            <td>{g.kind}</td>
            <td>
              {g.provider}:{g.model}
            </td>
            <td className="nombre">{g.appels}</td>
            <td className={`nombre ${g.erreurs ? "mauvais" : ""}`}>
              {g.erreurs} <small>({pourcent(g.taux_erreur)})</small>
            </td>
            <td className="nombre">{g.rejoues}</td>
            <td className="nombre">{ms(g.p50_ms)}</td>
            <td className="nombre">{ms(g.p95_ms)}</td>
            <td className="nombre">
              {g.tokens_entree}→{g.tokens_sortie}
            </td>
            <td className="nombre">{g.tarif_inconnu ? "tarif inconnu" : `$${g.cout_usd.toFixed(4)}`}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Observabilite() {
  const [obs, erreur] = useData(api.observability, []);
  if (!obs) return <Etat erreur={erreur} />;
  const lat = obs.recents.filter((s) => !s.cached && s.status === "ok").map((s) => s.latency_ms);
  const max = Math.max(1, ...lat);
  return (
    <div>
      <h2>Observabilité</h2>
      <p className="muet">Toutes campagnes confondues. Survole une ligne pour voir les erreurs les plus fréquentes.</p>
      <TracesTable groupes={obs.groupes} />
      <h3>Latence des 200 derniers appels réels</h3>
      <div className="histo">
        {obs.recents
          .slice()
          .reverse()
          .map((s, i) => (
            <span
              key={i}
              className={s.status === "error" ? "mauvais" : s.cached ? "rejoue" : s.kind === "target" ? "cible" : "juge"}
              style={{ height: `${s.cached ? 4 : Math.max(4, (s.latency_ms / max) * 100)}%` }}
              title={`${s.kind} ${s.provider}:${s.model} ${s.case_id} — ${s.cached ? "rejoué" : ms(s.latency_ms)} ${s.status}`}
            />
          ))}
      </div>
      <p className="legende">
        <span className="cible" /> cible <span className="juge" /> juge <span className="rejoue" /> rejoué{" "}
        <span className="mauvais" /> erreur
      </p>
    </div>
  );
}
