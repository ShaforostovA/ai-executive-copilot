import type { SemanticSearchHit, SemanticSourceType } from "../types";

const meetingSourceTypes: readonly SemanticSourceType[] = [
  "transcript_segment",
  "meeting_minutes",
  "meeting_decision",
  "meeting_action_item",
];

export function sourcePath(source: Pick<SemanticSearchHit, "source_id" | "source_type">) {
  const section = meetingSourceTypes.includes(source.source_type) ? "meetings" : "sources";
  return `/${section}/${source.source_id}`;
}
