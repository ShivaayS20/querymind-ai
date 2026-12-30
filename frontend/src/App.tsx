import { useCallback, useEffect, useState } from "react";
import { api, getToken, setToken, setUnauthorizedHandler } from "./api/client";
import type { DatasetSummary, Me } from "./api/types";
import { AppContext } from "./components/AppContext";
import { NavIcon } from "./components/NavIcon";
import { setDatasetFormat } from "./components/format";
import { Analyst } from "./pages/Analyst";
import { Audit } from "./pages/Audit";
import { Dashboard } from "./pages/Dashboard";
import { Datasets } from "./pages/Datasets";
import { Login } from "./pages/Login";
import { Predictive } from "./pages/Predictive";
import { RootCause } from "./pages/RootCause";

export const PAGES = {
  dashboard: { title: "Dashboard", component: Dashboard },
  datasets: { title: "Datasets", component: Datasets },
  analyst: { title: "AI Analyst", component: Analyst },
  rca: { title: "Root Cause", component: RootCause },
  predictive: { title: "Predictive", component: Predictive },
  audit: { title: "Audit & Evaluation", component: Audit },
} as const;
type PageKey = keyof typeof PAGES;

const DATASET_KEY = "querymind.dataset";

function pageFromHash(): PageKey {
  const key = window.location.hash.replace(/^#\/?/, "");
  return key in PAGES ? (key as PageKey) : "dashboard";
}

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [page, setPage] = useState<PageKey>(pageFromHash);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [datasetId, setDatasetIdState] = useState<number | null>(() => {
    const stored = Number(localStorage.getItem(DATASET_KEY));
    return stored > 0 ? stored : null;
  });

  const setDatasetId = useCallback((id: number | null) => {
    setDatasetIdState(id);
    if (id) localStorage.setItem(DATASET_KEY, String(id));
    else localStorage.removeItem(DATASET_KEY);
  }, []);

  const logout = useCallback(() => {
    setToken(null);
    setMe(null);
  }, []);

  const loadMe = useCallback(() => {
    if (!getToken()) {
      setChecked(true);
      return;
    }
    api.me().then(setMe).catch(() => setMe(null)).finally(() => setChecked(true));
  }, []);

  const refreshDatasets = useCallback(async () => {
    setDatasets(await api.datasets());
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    loadMe();
    const onHash = () => setPage(pageFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [loadMe, logout]);

  useEffect(() => {
    if (me) void refreshDatasets().catch(() => setDatasets([]));
  }, [me, refreshDatasets]);

  // Only a ready dataset can be the analysis dataset.
  const ready = datasets.filter((d) => d.status === "ready");
  useEffect(() => {
    if (!me || !datasets.length) return;
    if (datasetId === null || !ready.some((d) => d.dataset_id === datasetId)) {
      setDatasetId(ready[ready.length - 1]?.dataset_id ?? null);
    }
  }, [me, datasets, datasetId, ready, setDatasetId]);

  if (!checked) return null;
  if (!me) return <Login onLogin={loadMe} />;

  const selected = datasets.find((d) => d.dataset_id === datasetId);
  setDatasetFormat({
    currency: selected?.currency ?? "BRL", codedRegions: selected?.source_profile !== "sales_v1",
  });
  const Page = PAGES[page].component;
  return (
    <AppContext.Provider value={{ datasets, datasetId, readOnly: me.read_only, setDatasetId, refreshDatasets }}>
      <div className="shell">
        <aside className="sidebar">
          <div className="brand">QueryMind AI</div>
          <nav aria-label="Main">
            {(Object.keys(PAGES) as PageKey[]).map((key) => (
              <a key={key} href={`#/${key}`} className={key === page ? "active" : ""}
                 aria-current={key === page ? "page" : undefined}>
                <NavIcon name={key} />
                {PAGES[key].title}
              </a>
            ))}
          </nav>
          <div className="account">
            <div title={me.read_only ? undefined : me.email}>{me.read_only ? "Demo visitor (view-only)" : me.email}</div>
            <button type="button" className="link" onClick={logout}>{me.read_only ? "Leave demo" : "Log out"}</button>
          </div>
        </aside>
        <div>
          <div className="topbar">
            <label className="dataset-select">
              Dataset
              <select value={datasetId ?? ""} onChange={(e) => setDatasetId(Number(e.target.value) || null)}>
                {ready.length === 0 && <option value="">no ready dataset</option>}
                {ready.map((d) => (
                  <option key={d.dataset_id} value={d.dataset_id}>
                    #{d.dataset_id} {d.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <main className="content">
            <Page key={`${page}-${datasetId}-${selected?.currency}`} />
          </main>
        </div>
      </div>
    </AppContext.Provider>
  );
}
