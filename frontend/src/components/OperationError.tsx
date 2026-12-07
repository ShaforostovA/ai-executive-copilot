import type { OperationErrorView } from "../lib/integrations";

export function OperationError({ error }: { error: OperationErrorView }) {
  return (
    <div className="notice notice-error" role="alert">
      <strong>{error.title}</strong>
      <p>{error.message}</p>
      {error.requestId ? <p className="request-id">Код запроса: <code>{error.requestId}</code></p> : null}
    </div>
  );
}
