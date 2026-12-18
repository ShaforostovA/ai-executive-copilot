import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { sourcePath } from "../lib/sourceLinks";
import { useAuth } from "../auth/AuthContext";
import { OriginBadge } from "../components/OriginBadge";
import { ErrorState, LoadingState } from "../components/States";
import type { SemanticIndexResponse, SemanticSearchHit, SemanticSourceType } from "../types";

export function SemanticSearchPage() {
  const auth = useAuth();
  const [query, setQuery] = useState("");
  const [sourceType, setSourceType] = useState<"all" | SemanticSourceType>("all");
  const [results, setResults] = useState<SemanticSearchHit[]>([]);
  const [origin, setOrigin] = useState<"DEMO" | "LIVE" | null>(null);
  const [report, setReport] = useState<SemanticIndexResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const [searched, setSearched] = useState(false);
  const [retry, setRetry] = useState<"search" | "incremental" | "rebuild">("search");
  const [error, setError] = useState<string | null>(null);

  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) {
      auth.expireSession();
      return;
    }
    setError(reason instanceof Error ? reason.message : "Неизвестная ошибка.");
  }

  async function runIndex(mode: "incremental" | "rebuild") {
    if (searching || indexing) return;
    setRetry(mode);
    setIndexing(true);
    setError(null);
    try {
      setReport(await api.semanticIndex(mode));
    } catch (reason) {
      handleError(reason);
    } finally {
      setIndexing(false);
    }
  }

  async function search(event?: React.FormEvent) {
    event?.preventDefault();
    if (!query.trim() || searching || indexing) return;
    setRetry("search");
    setSearching(true);
    setError(null);
    try {
      const response = await api.semanticSearch(
        query.trim(),
        sourceType === "all" ? [] : [sourceType],
        10,
      );
      setResults(response.results);
      setOrigin(response.data_origin);
      setSearched(true);
    } catch (reason) {
      handleError(reason);
    } finally {
      setSearching(false);
    }
  }

  return (
    <div className="semantic-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Накопленный контекст</p>
          <h1>Семантический поиск</h1>
        </div>
        {origin ? <OriginBadge origin={origin} /> : null}
      </div>
      <p className="muted">
        Поиск проверяет каждый результат по данным PostgreSQL текущего пользователя.
        Индекс можно обновить явной командой; при включенном worker изменения встреч также
        обрабатываются из PostgreSQL outbox.
      </p>
      <div className="semantic-index-panel">
        <div className="integration-actions">
          <button className="button button-secondary" type="button" disabled={indexing}
            onClick={() => void runIndex("incremental")}>
            {indexing ? "Обновляем индекс…" : "Обновить индекс"}
          </button>
          <button className="button button-secondary" type="button" disabled={indexing}
            onClick={() => void runIndex("rebuild")}>
            Перестроить индекс
          </button>
        </div>
        {report ? (
          <p className="small muted" role="status">
            Документов: {report.source_documents}; новых/изменённых: {report.indexed_documents};
            удалено vectors: {report.deleted_vectors}; в индексе: {report.indexed_vectors}.
          </p>
        ) : null}
      </div>
      <form className="semantic-search-form" onSubmit={(event) => void search(event)}>
        <label>
          Запрос
          <input type="search" value={query} maxLength={2000} required
            placeholder="Например, срок согласования бюджета"
            disabled={searching} onChange={(event) => { setSearched(false); setResults([]); setQuery(event.target.value); }} />
        </label>
        <label>
          Источник
          <select value={sourceType} disabled={searching} onChange={(event) => { setSearched(false); setResults([]); setSourceType(event.target.value as typeof sourceType); }}>
            <option value="all">Все источники</option>
            <option value="yandex_email">Яндекс Почта</option>
            <option value="telegram">Telegram</option>
            <option value="yandex_calendar">Яндекс Календарь</option>
            <option value="email">Демонстрационное письмо</option>
            <option value="transcript_segment">Фрагмент транскрипции</option>
            <option value="meeting_minutes">Протокол встречи</option>
            <option value="meeting_decision">Решение</option>
            <option value="meeting_action_item">Поручение</option>
          </select>
        </label>
        <button className="button button-primary" type="submit" aria-label="Найти" aria-busy={searching} disabled={indexing || searching || !query.trim()}>
          {searching ? "Ищем…" : "Найти"}
        </button>
      </form>
      {searching && (!searched ? <LoadingState label="Ищем…" /> : <p role="status">Обновляем результаты…</p>)}
      {error ? <ErrorState message={error} onRetry={() => retry === "search" ? void search() : void runIndex(retry)} /> : null}
      {!error && searched && results.length === 0 ? (
        <div className="state-panel">
          <h2>В проиндексированном контексте ничего не найдено</h2>
          <p>Обновите индекс или измените запрос и фильтр источника.</p>
        </div>
      ) : null}
      <div className="semantic-results">
        {results.map((result) => (
          <article className="semantic-result" key={`${result.source_id}:${result.segment_id ?? "source"}`}>
            <p className="source-type">{result.source_type} · score {result.score.toFixed(3)}</p>
            <h2>{result.title}</h2>
            <p>{result.snippet}</p>
            <div className="card-footer">
              <time dateTime={result.source_timestamp}>
                {new Date(result.source_timestamp).toLocaleString("ru-RU")}
              </time>
              <Link to={sourcePath(result)}>Открыть источник</Link>
            </div>
            {result.start_time !== null && result.end_time !== null ? (
              <p className="small muted">Фрагмент: {result.start_time.toFixed(1)}–{result.end_time.toFixed(1)} с</p>
            ) : null}
          </article>
        ))}
      </div>
    </div>
  );
}
