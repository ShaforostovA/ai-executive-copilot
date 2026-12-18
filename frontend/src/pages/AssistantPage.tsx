import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { sourcePath } from "../lib/sourceLinks";
import { useAuth } from "../auth/AuthContext";
import { LoadingState } from "../components/States";
import { OriginBadge } from "../components/OriginBadge";
import type {
  AssistantCitation,
  ConversationSummary,
  DataOrigin,
  SemanticSourceType,
} from "../types";

interface DisplayMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: AssistantCitation[];
  followUp: string | null;
  origin?: DataOrigin;
}

const suggestions = [
  "Какие письма сегодня требуют моего внимания?",
  "Какие встречи запланированы на завтра?",
  "Какие поручения необходимо выполнить на этой неделе?",
  "Что я еще не согласовал?",
  "Есть ли конфликты в моем расписании?",
];

export function AssistantPage() {
  const auth = useAuth();
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [sourceFilter, setSourceFilter] = useState("all");
  const [origin, setOrigin] = useState<DataOrigin | null>(null);
  const [historyPersisted, setHistoryPersisted] = useState<boolean | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function sourceTypes(): SemanticSourceType[] {
    if (sourceFilter === "mail") return ["yandex_email", "email", "synthetic"];
    if (sourceFilter === "telegram") return ["telegram"];
    if (sourceFilter === "calendar") return ["yandex_calendar"];
    if (sourceFilter === "meetings") {
      return ["transcript_segment", "meeting_minutes", "meeting_decision", "meeting_action_item"];
    }
    return [];
  }

  const handleError = useCallback((reason: unknown) => {
    if (reason instanceof ApiError && reason.status === 401) {
      auth.expireSession();
      return;
    }
    setError(reason instanceof Error ? reason.message : "Неизвестная ошибка.");
  }, [auth]);

  const historyRequest = useRef(0);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const fetchConversations = useCallback(async (signal?: AbortSignal) => {
    const current = ++historyRequest.current;
    try {
      const summaries = await api.assistantConversations();
      if (signal?.aborted || current !== historyRequest.current) return;
      setHistoryFailed(false);
      setConversations(summaries);
      setHistoryLoaded(true);
    } catch (reason) {
      if (signal?.aborted || current !== historyRequest.current) return;
      if (reason instanceof ApiError && reason.status === 401) handleError(reason);
      else setHistoryFailed(true);
    } finally {
      if (!signal?.aborted && current === historyRequest.current) setRefreshing(false);
    }
  }, [handleError]);

  function loadConversations() {
    setHistoryFailed(false);
    setRefreshing(true);
    return fetchConversations();
  }

  useEffect(() => {
    const controller = new AbortController();
    void fetchConversations(controller.signal);
    return () => controller.abort();
  }, [fetchConversations]);

  async function restoreConversation(selectedId: string) {
    setHistoryBusy(true);
    setError(null);
    try {
      const restored = await api.assistantConversation(selectedId);
      setConversationId(selectedId);
      setMessages(restored.messages.map((message) => ({
        id: message.message_id,
        role: message.role,
        content: message.content,
        citations: message.citations,
        followUp: null,
      })));
      setOrigin(null);
      setQuestion("");
    } catch (reason) {
      handleError(reason);
    } finally {
      setHistoryBusy(false);
    }
  }

  async function deleteConversation(summary: ConversationSummary) {
    if (!window.confirm("Удалить этот диалог и его историю?")) return;
    setHistoryBusy(true);
    setError(null);
    try {
      await api.deleteAssistantConversation(summary.conversation_id);
      if (conversationId === summary.conversation_id) resetConversation();
      await loadConversations();
    } catch (reason) {
      handleError(reason);
    } finally {
      setHistoryBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const currentQuestion = question.trim();
    if (!currentQuestion || historyBusy || generating) return;
    setGenerating(true);
    setError(null);
    setMessages((current) => [...current, {
      id: crypto.randomUUID(),
      role: "user",
      content: currentQuestion,
      citations: [],
      followUp: null,
    }]);
    setQuestion("");
    try {
      const response = await api.assistantChat(
        currentQuestion,
        conversationId,
        sourceTypes(),
      );
      setConversationId(response.conversation_id);
      setOrigin(response.data_origin);
      setHistoryPersisted(response.history_persisted);
      setMessages((current) => [...current, {
        id: crypto.randomUUID(),
        role: "assistant",
        content: response.answer,
        citations: response.citations,
        followUp: response.follow_up_question,
        origin: response.data_origin,
      }]);
      void loadConversations();
    } catch (reason) {
      setQuestion(currentQuestion);
      setMessages((current) => current.slice(0, -1));
      handleError(reason);
    } finally {
      setGenerating(false);
    }
  }

  function resetConversation() {
    setMessages([]);
    setConversationId(null);
    setOrigin(null);
    setHistoryPersisted(null);
    setError(null);
    setQuestion("");
  }

  return (
    <div className="assistant-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Ответы по вашим источникам</p>
          <h1>AI-ассистент</h1>
        </div>
        {origin ? <OriginBadge origin={origin} /> : null}
      </div>
      <div className="notice">
        <p>Ответ формируется только по проверенным источникам текущего пользователя и содержит citations.</p>
        {historyPersisted ? (
          <p>История диалога сохраняется в PostgreSQL текущего окружения с owner-ограничением и TTL.</p>
        ) : null}
        {historyPersisted === false ? (
          <p>История хранится в памяти текущей demo-сессии и не сохраняется после перезапуска.</p>
        ) : null}
        {historyPersisted === null ? (
          <p>Фактический режим хранения истории будет показан после первого ответа.</p>
        ) : null}
        <p>Перед новыми документами <Link to="/search">обновите semantic index</Link>.</p>
      </div>
      <div className="assistant-suggestions" aria-label="Примеры вопросов">
        {suggestions.map((suggestion) => (
          <button className="button button-secondary button-small" type="button" key={suggestion}
            onClick={() => setQuestion(suggestion)} disabled={generating}>
            {suggestion}
          </button>
        ))}
      </div>
      <div className="assistant-controls">
        <label>
          Источники
          <select value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value)}>
            <option value="all">Все доступные</option>
            <option value="mail">Почта</option>
            <option value="telegram">Telegram</option>
            <option value="calendar">Календарь</option>
            <option value="meetings">Протоколы и поручения</option>
          </select>
        </label>
        <button className="button button-secondary button-small" type="button"
          onClick={resetConversation} disabled={generating || historyBusy || messages.length === 0}>
          Новый диалог
        </button>
      </div>
      <section className="conversation-list" aria-label="Предыдущие диалоги">
        <h2>Предыдущие диалоги</h2>
        {historyBusy ? <p role="status">Загружаем историю…</p> : null}
        {!historyLoaded && !historyFailed && <LoadingState label="Загружаем историю…" />}
        {historyLoaded && refreshing && <p role="status">Обновляем историю…</p>}
        {historyFailed && <div role="alert">
          <p>Не удалось загрузить список диалогов.</p>
          <button className="button" type="button" onClick={() => void loadConversations()}>Повторить загрузку истории</button>
        </div>}
        {historyLoaded && !historyBusy && conversations.length === 0 ? (
          <p className="muted small">Сохраненных диалогов пока нет.</p>
        ) : null}
        <ul>
          {conversations.map((summary) => (
            <li key={summary.conversation_id}>
              <button className="link-button" type="button"
                onClick={() => void restoreConversation(summary.conversation_id)}
                disabled={historyBusy || generating}>
                {summary.preview || "Диалог без сообщений"}
              </button>
              <time className="muted small" dateTime={summary.updated_at}>
                {new Date(summary.updated_at).toLocaleString("ru-RU")}
              </time>
              <button className="button button-danger-outline button-small" type="button"
                aria-label={`Удалить диалог ${summary.preview || "без сообщений"}`}
                onClick={() => void deleteConversation(summary)}
                disabled={historyBusy || generating}>
                Удалить
              </button>
            </li>
          ))}
        </ul>
      </section>
      {error ? <div className="notice notice-error" role="alert">{error}</div> : null}
      <section className="assistant-history" aria-label="История диалога" aria-live="polite">
        {messages.length === 0 ? (
          <div className="state-panel">
            <h2>Задайте вопрос по накопленному контексту</h2>
            <p>Если данных недостаточно, ассистент явно сообщит об этом и не будет выдумывать факты.</p>
          </div>
        ) : null}
        {messages.map((message) => (
          <article className={`assistant-message assistant-message-${message.role}`} key={message.id}>
            <p className="source-type">{message.role === "user" ? "Вы" : "AI-ассистент"}</p>
            <p className="assistant-message-content">{message.content}</p>
            {message.citations.length > 0 ? (
              <div className="assistant-citations">
                <h3>Источники</h3>
                <ol>
                  {message.citations.map((citation) => (
                    <li key={citation.citation_id}>
                      <Link to={sourcePath(citation)}>{citation.title}</Link>
                      <span className="muted small"> · {citation.source_type}</span>
                      <p>{citation.snippet}</p>
                      {citation.start_time !== null && citation.end_time !== null ? (
                        <span className="small muted">
                          {citation.start_time.toFixed(1)}–{citation.end_time.toFixed(1)} с
                        </span>
                      ) : null}
                    </li>
                  ))}
                </ol>
              </div>
            ) : null}
            {message.followUp ? (
              <button className="button button-secondary button-small" type="button"
                onClick={() => setQuestion(message.followUp ?? "")}>
                {message.followUp}
              </button>
            ) : null}
          </article>
        ))}
        {generating ? <div className="notice" role="status"><span className="spinner" />Формируем ответ по источникам…</div> : null}
      </section>
      <form className="assistant-question-form" onSubmit={(event) => void submit(event)}>
        <label>
          Ваш вопрос
          <textarea value={question} onChange={(event) => setQuestion(event.target.value)}
            maxLength={2000} rows={3} required disabled={generating}
            placeholder="Например, что я еще не согласовал?" />
        </label>
        <button className="button button-primary" type="submit" aria-busy={generating} aria-label="Спросить" disabled={generating || historyBusy || !question.trim()}>
          {generating ? "Генерация…" : "Спросить"}
        </button>
      </form>
    </div>
  );
}
