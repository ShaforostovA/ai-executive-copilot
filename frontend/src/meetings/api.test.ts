import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../lib/api";
import { loadFullTranscript, meetingsApi, uploadContent } from "./api";

class FakeXhr {
  static last: FakeXhr | null = null;
  method = "";
  url = "";
  headers: Record<string, string> = {};
  withCredentials = false;
  status = 0;
  responseText = "";
  body: unknown = null;
  upload: { onprogress: ((event: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  constructor() {
    FakeXhr.last = this;
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send(body: unknown) {
    this.body = body;
  }
  abort() {
    this.onabort?.();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("meetings API client", () => {
  it("uploads the raw file with progress and the session cookie", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    const progress = vi.fn();
    const file = new File(["RIFF...."], "a.wav");
    const handle = uploadContent("/api/v1/meetings/recordings/r1/content", file, progress);
    const xhr = FakeXhr.last as FakeXhr;
    expect(xhr.method).toBe("PUT");
    expect(xhr.withCredentials).toBe(true);
    expect(xhr.headers["Content-Type"]).toBe("application/octet-stream");
    expect(xhr.body).toBe(file);
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 4, total: 8 });
    expect(progress).toHaveBeenCalledWith(0.5);
    xhr.status = 202;
    xhr.responseText = JSON.stringify({ recording_id: "r1", status: "UPLOADED" });
    xhr.onload?.();
    await expect(handle.promise).resolves.toMatchObject({ status: "UPLOADED" });
  });

  it("turns error envelopes and aborts into ApiError without the file", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    const failing = uploadContent("/x", new File(["x"], "a.wav"), vi.fn());
    const xhr = FakeXhr.last as FakeXhr;
    xhr.status = 413;
    xhr.responseText = JSON.stringify({ error: { code: "file_too_large", message: "Слишком большой", request_id: "rq" } });
    xhr.onload?.();
    await expect(failing.promise).rejects.toMatchObject({ status: 413, code: "file_too_large" });
    const aborted = uploadContent("/x", new File(["x"], "a.wav"), vi.fn());
    aborted.abort();
    await expect(aborted.promise).rejects.toBeInstanceOf(ApiError);
  });

  it("creates recordings with consent and pages through long transcripts", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes("/transcript")) {
        const cursor = new URL(url, "http://x").searchParams.get("cursor");
        const page = cursor === "-1"
          ? { segments: [{ segment_id: "a", index: 0 }], next_cursor: 0 }
          : { segments: [{ segment_id: "b", index: 1 }], next_cursor: null };
        return new Response(JSON.stringify({ recording_id: "r1", ...page }), { status: 200 });
      }
      return new Response(JSON.stringify({ body: init?.body }), { status: 201 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const created = (await meetingsApi.create({
      file: new File(["x"], "planerka.wav"),
      title: "T",
      meetingAt: null,
      meetingTimezone: null,
      retentionPolicy: "custom",
      retentionHours: 12,
      consentTextVersion: "2026-12-14",
    })) as unknown as { body: string };
    expect(JSON.parse(created.body)).toMatchObject({
      file_name: "planerka.wav",
      size_bytes: 1,
      consent_confirmed: true,
      retention_policy: "custom",
      retention_hours: 12,
    });
    const transcript = await loadFullTranscript("r1");
    expect(transcript.segments.map((s) => s.segment_id)).toEqual(["a", "b"]);
    expect(transcript.next_cursor).toBeNull();
  });
});
