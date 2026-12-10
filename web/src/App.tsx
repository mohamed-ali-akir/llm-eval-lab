import { useEffect, useState } from "react";
import { Campagne, Campagnes, Etalonnage, Observabilite, Relecture } from "./pages";
import { Comparer, Regressions } from "./regression";
import "./style.css";

type Route = { page: string; id: string | null };

function lireRoute(): Route {
  const [page = "campagnes", id = null] = window.location.hash.replace(/^#\/?/, "").split("/");
  return { page: page || "campagnes", id };
}

const ONGLETS: [string, string][] = [
  ["campagnes", "Campagnes"],
  ["comparer", "Comparer"],
  ["regressions", "Régressions"],
  ["relecture", "Relecture humaine"],
  ["etalonnage", "Étalonnage des juges"],
  ["observabilite", "Observabilité"],
];

export function App() {
  const [route, setRoute] = useState<Route>(lireRoute());
  const [editionJeton, setEditionJeton] = useState(false);
  const [jeton, setJeton] = useState(() =>
    typeof localStorage !== "undefined" ? (localStorage.getItem("evalab_token") ?? "") : ""
  );
  useEffect(() => {
    const maj = () => setRoute(lireRoute());
    window.addEventListener("hashchange", maj);
    return () => window.removeEventListener("hashchange", maj);
  }, []);
  const aller = (page: string, id?: string) => {
    window.location.hash = id ? `/${page}/${id}` : `/${page}`;
  };
  const enregistrerJeton = () => {
    if (typeof localStorage !== "undefined") {
      const propre = jeton.trim();
      if (propre) localStorage.setItem("evalab_token", propre);
      else localStorage.removeItem("evalab_token");
    }
    setEditionJeton(false);
  };
  return (
    <>
      <nav>
        <b>llm-eval-lab</b>
        {ONGLETS.map(([cle, nom]) => (
          <a key={cle} className={route.page === cle || (cle === "campagnes" && route.page === "campagne") ? "actif" : ""} href={`#/${cle}`}>
            {nom}
          </a>
        ))}
        <button type="button" className="jeton-btn" onClick={() => setEditionJeton((v) => !v)}>
          {jeton ? "Jeton API ✓" : "Jeton API"}
        </button>
      </nav>
      {editionJeton && (
        <div className="carte" role="region" aria-label="Configuration du jeton API">
          <label>
            Jeton Bearer (<code>EVALAB_API_TOKEN</code>){" "}
            <input
              type="password"
              placeholder="Laisser vide si non configuré"
              value={jeton}
              onChange={(e) => setJeton(e.target.value)}
            />
          </label>{" "}
          <button type="button" onClick={enregistrerJeton}>
            Appliquer
          </button>
        </div>
      )}
      <main>
        {route.page === "campagnes" && <Campagnes ouvrir={(id) => aller("campagne", id)} />}
        {route.page === "campagne" && route.id && <Campagne id={route.id} />}
        {route.page === "comparer" && <Comparer />}
        {route.page === "regressions" && <Regressions />}
        {route.page === "relecture" && <Relecture runId={route.id} />}
        {route.page === "etalonnage" && <Etalonnage />}
        {route.page === "observabilite" && <Observabilite />}
      </main>
    </>
  );
}
