import { useContext, useEffect, useState, useSyncExternalStore } from "react";
import { AuthContext } from "../auth/AuthContext";
import { SourceStoreContext } from "./sourceContext";
import { SourceStore } from "./sourceStore";
import type { SourceEntry } from "./sourceStore";

/** Shared store from the protected layout, or a component-local one when rendered standalone. */
export function useSourceStore(): SourceStore {
  const shared = useContext(SourceStoreContext);
  const [local] = useState(() => new SourceStore());
  const store = shared ?? local;
  const expireSession = useContext(AuthContext)?.expireSession;
  useEffect(() => {
    store.setUnauthorizedHandler(expireSession);
  }, [store, expireSession]);
  useSyncExternalStore(store.subscribe, store.getVersion);
  return store;
}

/** Loads (once) and returns the cached source entry. */
export function useSourceEntry(sourceId: string, enabled = true): SourceEntry | undefined {
  const store = useSourceStore();
  useEffect(() => {
    if (enabled) store.ensure([sourceId]);
  }, [store, sourceId, enabled]);
  return store.get(sourceId);
}
