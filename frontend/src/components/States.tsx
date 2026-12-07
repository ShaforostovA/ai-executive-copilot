import type { ReactNode } from "react";

export function LoadingState({ label = "Загрузка данных…" }: { label?: string }) {
  return (
    <div className="state-panel" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {label}
    </div>
  );
}

/** Card-shaped placeholders while the Dashboard digest loads. */
export function DashboardSkeleton({ label = "Загружаем приоритеты…" }: { label?: string }) {
  return (
    <div className="skeleton-list" role="status" aria-live="polite">
      <span className="visually-hidden">{label}</span>
      {[0, 1, 2].map((index) => (
        <div className="skeleton-card" aria-hidden="true" key={index}>
          <span className="skeleton-line skeleton-short" />
          <span className="skeleton-line" />
          <span className="skeleton-line" />
          <span className="skeleton-line skeleton-medium" />
        </div>
      ))}
    </div>
  );
}

export function ErrorState({ message, onRetry, requestId }: { message: string; onRetry?: () => void; requestId?: string }) {
  return (
    <div className="state-panel state-error" role="alert">
      <strong>Не удалось загрузить данные</strong>
      <p>{message}</p>
      {requestId ? <p className="request-id">Код запроса: <code>{requestId}</code></p> : null}
      {onRetry ? (
        <button className="button button-secondary" onClick={onRetry} type="button">
          Повторить
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title = "Срочных событий нет",
  children,
}: {
  title?: string;
  children?: ReactNode;
}) {
  return (
    <div className="state-panel" role="status">
      <strong>{title}</strong>
      {children ?? <p>Новые приоритетные события появятся здесь после анализа источников.</p>}
    </div>
  );
}
