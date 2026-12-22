import type { SemanticSearchHit, SemanticSourceType } from "../types";

const meetingSourceTypes: readonly SemanticSourceType[] = [
  "transcript_segment",
  "meeting_minutes",
  "meeting_decision",
  "meeting_action_item",
];

export function sourcePath(source: Pick<SemanticSearchHit, "source_id" | "source_type" | "segment_id">) {
  const section = meetingSourceTypes.includes(source.source_type) ? "meetings" : "sources";
  const path = `/${section}/${source.source_id}`;
  if (!source.segment_id || section !== "meetings" || source.source_type === "meeting_minutes") return path;
  const prefix = source.source_type === "transcript_segment" ? "segment" : "item";
  return `${path}#${prefix}-${encodeURIComponent(source.segment_id)}`;
}
