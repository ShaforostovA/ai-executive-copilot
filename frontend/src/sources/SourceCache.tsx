import { useState } from "react";
import type { ReactNode } from "react";
import { SourceStoreContext } from "./sourceContext";
import { SourceStore } from "./sourceStore";

export function SourceCacheProvider({ children }: { children: ReactNode }) {
  const [store] = useState(() => new SourceStore());
  return <SourceStoreContext.Provider value={store}>{children}</SourceStoreContext.Provider>;
}
