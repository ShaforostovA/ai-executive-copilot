import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { api } from "../lib/api";
import { describeOperationError } from "../lib/integrations";
import type { OperationErrorView } from "../lib/integrations";
import type { YandexSyncResponse } from "../types";

export type SyncState =
  | { phase: "idle" }
  | { phase: "running" }
  | { phase: "success"; result: YandexSyncResponse }
  | { phase: "error"; error: OperationErrorView };

/**
 * Manual Yandex Mail sync with double-submit protection.
 * `onSuccess` should re-read `GET /api/v1/dashboard` (and integrations) because the sync
 * response only contains counters.
 */
export function useYandexSync(onSuccess?: (result: YandexSyncResponse) => Promise<void> | void) {
  const { expireSession } = useAuth();
  const [state, setState] = useState<SyncState>({ phase: "idle" });
  const running = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const run = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    setState({ phase: "running" });
    try {
      const result = await api.syncYandex();
      if (!mounted.current) return;
      setState({ phase: "success", result });
      await onSuccess?.(result);
    } catch (reason) {
      const error = describeOperationError("sync", reason);
      if (error.sessionExpired) {
        expireSession();
        return;
      }
      if (mounted.current) setState({ phase: "error", error });
    } finally {
      running.current = false;
    }
  }, [expireSession, onSuccess]);

  const reset = useCallback(() => setState({ phase: "idle" }), []);

  return { state, run, reset, running: state.phase === "running" };
}
