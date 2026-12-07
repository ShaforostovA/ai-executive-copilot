import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AttentionCard } from "./AttentionCard";
import type { AttentionItem } from "../types";

const item: AttentionItem = {
  item_id: "item-1",
  tenant_id: "tenant-1",
  owner_id: "owner-1",
  source_id: "source-1",
  score: 91,
  summary: "Synthetic priority",
  importance_reason: "Synthetic deadline",
  next_step: "Review the proposal",
  source_timestamp: "2026-11-25T12:00:00Z",
  data_origin: "DEMO",
};

describe("AttentionCard", () => {
  it("shows priority, action item, origin and source link", () => {
    render(<AttentionCard item={item} />, { wrapper: MemoryRouter });
    expect(screen.getByText("Synthetic priority")).toBeInTheDocument();
    expect(screen.getByText("Review the proposal")).toBeInTheDocument();
    expect(screen.getByText("DEMO")).toBeInTheDocument();
    expect(screen.getByLabelText("Оценка важности 91 из 100")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть источник" })).toHaveAttribute("href", "/sources/source-1");
  });

  it("shows the AI summary, priority reason, band and source label", () => {
    render(
      <AttentionCard
        item={item}
        source={{
          source_id: "source-1", tenant_id: "tenant-1", owner_id: "owner-1", external_id: "42:1",
          source_type: "yandex_email", title: "Subject", content: "Body",
          source_timestamp: "2026-11-25T12:00:00Z", source_url: null, data_origin: "LIVE",
        }}
      />,
      { wrapper: MemoryRouter },
    );
    expect(screen.getByRole("article", { name: "Synthetic priority" })).toBeInTheDocument();
    expect(screen.getByText("AI-резюме")).toBeInTheDocument();
    expect(screen.getByText("Почему важно")).toBeInTheDocument();
    expect(screen.getByText("Synthetic deadline")).toBeInTheDocument();
    expect(screen.getByText("Срочно")).toBeInTheDocument();
    expect(screen.getByText("Яндекс Почта")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Показать сообщение" })).toHaveAttribute("aria-expanded", "false");
  });

  it.each([[85, "Срочно"], [65, "Высокий"], [45, "Средний"], [5, "Низкий"]])("labels score %i as %s", (score, label) => {
    render(<AttentionCard item={{ ...item, score }} />, { wrapper: MemoryRouter });
    expect(screen.getByText(label)).toBeInTheDocument();
  });
});
