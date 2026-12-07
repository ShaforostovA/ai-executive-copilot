import { createContext } from "react";
import type { SourceStore } from "./sourceStore";

export const SourceStoreContext = createContext<SourceStore | null>(null);
