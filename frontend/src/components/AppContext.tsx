import { createContext, useContext } from "react";
import type { DatasetSummary } from "../api/types";

export interface AppState {
  datasets: DatasetSummary[];
  datasetId: number | null;
  readOnly: boolean; // public demo: nothing can be uploaded or changed
  setDatasetId: (id: number | null) => void;
  refreshDatasets: () => Promise<void>;
}

export const AppContext = createContext<AppState>({
  datasets: [],
  datasetId: null,
  readOnly: false,
  setDatasetId: () => {},
  refreshDatasets: async () => {},
});

export const useApp = () => useContext(AppContext);
