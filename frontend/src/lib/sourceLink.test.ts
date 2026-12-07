import { describe, expect, it } from "vitest";
import { resolveExternalLink } from "./sourceLink";

describe("resolveExternalLink", () => {
  it("treats null and blank URLs as missing", () => {
    expect(resolveExternalLink(null)).toEqual({ kind: "missing" });
    expect(resolveExternalLink("  ")).toEqual({ kind: "missing" });
  });

  it("allows absolute HTTPS URLs", () => {
    expect(resolveExternalLink("https://mail.yandex.ru/message/1")).toEqual({
      kind: "available",
      href: "https://mail.yandex.ru/message/1",
      host: "mail.yandex.ru",
    });
  });

  it.each([
    "http://example.test/message",
    "javascript:alert(1)",
    "data:text/html,hi",
    "/relative/path",
    "https://user:pass@example.test/",
  ])("rejects unsafe URL %s", (url) => {
    expect(resolveExternalLink(url)).toEqual({ kind: "unsafe" });
  });
});
