import { ApiError, api } from "../lib/api";
import type { SourceDetail } from "../types";

export type SourceEntry =
  | { status: "loading" }
  | { status: "ready"; source: SourceDetail }
  | { status: "error"; notFound: boolean; message: string };

/** How many sources may be requested in parallel. */
export const SOURCE_CONCURRENCY = 4;

/**
 * In-memory cache of `GET /api/v1/sources/{id}` results for the current session.
 * Message content is never written to browser storage; the store lives as long as the
 * protected layout (it is discarded on logout).
 */
export class SourceStore {
  private entries = new Map<string, SourceEntry>();
  private listeners = new Set<() => void>();
  private queue: string[] = [];
  private active = 0;
  private version = 0;
  private onUnauthorized?: () => void;

  constructor(private readonly fetchSource: (id: string) => Promise<SourceDetail> = api.source) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = () => this.version;

  setUnauthorizedHandler(handler: (() => void) | undefined) {
    this.onUnauthorized = handler;
  }

  get(sourceId: string): SourceEntry | undefined {
    return this.entries.get(sourceId);
  }

  /** Queue loading for ids that are not cached yet. */
  ensure(sourceIds: Iterable<string>) {
    let changed = false;
    for (const id of sourceIds) {
      if (this.entries.has(id)) continue;
      this.entries.set(id, { status: "loading" });
      this.queue.push(id);
      changed = true;
    }
    if (changed) {
      this.emit();
      this.pump();
    }
  }

  retry(sourceId: string) {
    const entry = this.entries.get(sourceId);
    if (entry?.status !== "error") return;
    this.entries.delete(sourceId);
    this.ensure([sourceId]);
  }

  private pump() {
    while (this.active < SOURCE_CONCURRENCY && this.queue.length > 0) {
      const id = this.queue.shift()!;
      this.active += 1;
      this.fetchSource(id)
        .then((source) => {
          this.entries.set(id, { status: "ready", source });
        })
        .catch((reason: unknown) => {
          if (reason instanceof ApiError && reason.status === 401) {
            this.entries.delete(id);
            this.onUnauthorized?.();
            return;
          }
          this.entries.set(id, {
            status: "error",
            notFound: reason instanceof ApiError && reason.status === 404,
            message: reason instanceof Error ? reason.message : "Неизвестная ошибка.",
          });
        })
        .finally(() => {
          this.active -= 1;
          this.emit();
          this.pump();
        });
    }
  }

  private emit() {
    this.version += 1;
    this.listeners.forEach((listener) => listener());
  }
}
