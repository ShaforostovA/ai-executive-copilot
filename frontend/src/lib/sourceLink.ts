export type ExternalLink =
  | { kind: "available"; href: string; host: string }
  | { kind: "missing" }
  | { kind: "unsafe" };

/**
 * Only absolute HTTPS URLs are rendered as clickable external links.
 * `null` (current Yandex adapter behaviour) and anything else get an explanatory state instead.
 */
export function resolveExternalLink(sourceUrl: string | null | undefined): ExternalLink {
  if (sourceUrl === null || sourceUrl === undefined || sourceUrl.trim() === "") {
    return { kind: "missing" };
  }
  let parsed: URL;
  try {
    parsed = new URL(sourceUrl);
  } catch {
    return { kind: "unsafe" };
  }
  if (parsed.protocol !== "https:" || parsed.username !== "" || parsed.password !== "") {
    return { kind: "unsafe" };
  }
  return { kind: "available", href: parsed.href, host: parsed.host };
}
