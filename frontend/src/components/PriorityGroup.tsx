import { useId, useState } from "react";
import type { PriorityBandInfo } from "../lib/priority";
import type { AttentionItem, SourceDetail } from "../types";
import { AttentionCard } from "./AttentionCard";

interface PriorityGroupProps {
  band: PriorityBandInfo;
  items: AttentionItem[];
  lookup: (sourceId: string) => SourceDetail | undefined;
}

export function PriorityGroup({ band, items, lookup }: PriorityGroupProps) {
  const ids = useId();
  const [open, setOpen] = useState(true);
  return (
    <section className={`priority-group group-${band.id}`} aria-labelledby={`${ids}-heading`}>
      <div className="priority-group-header">
        <h2 id={`${ids}-heading`}>
          <span className={`band-dot band-dot-${band.id}`} aria-hidden="true" />
          {band.label}
          <span className="group-count" aria-label={`событий: ${items.length}`}>{items.length}</span>
        </h2>
        <span className="muted small">{band.description}</span>
        <button
          className="link-button"
          type="button"
          aria-expanded={open}
          aria-controls={`${ids}-items`}
          aria-label={`${open ? "Свернуть" : "Развернуть"} группу «${band.label}»`}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? "Свернуть" : "Развернуть"}
        </button>
      </div>
      <div className="card-grid" id={`${ids}-items`} hidden={!open}>
        {items.map((item) => (
          <AttentionCard item={item} source={lookup(item.source_id)} key={item.item_id} />
        ))}
      </div>
    </section>
  );
}
