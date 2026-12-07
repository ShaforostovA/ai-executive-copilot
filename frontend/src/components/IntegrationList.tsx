import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { formatDateTime, integrationStatusLabel, providerLabel } from "../lib/integrations";
import type { IntegrationStatus } from "../types";
import { YANDEX_PROVIDER } from "../types";
import { OriginBadge } from "./OriginBadge";

interface IntegrationListProps {
  integrations: IntegrationStatus[];
  /** Extra controls rendered inside the Yandex Mail row (e.g. manual sync on the Dashboard). */
  yandexControls?: ReactNode;
}

export function IntegrationList({ integrations, yandexControls }: IntegrationListProps) {
  return (
    <section className="integrations-panel" aria-labelledby="integrations-heading">
      <h2 id="integrations-heading">Интеграции</h2>
      {integrations.length === 0 ? (
        <p className="muted">Источники еще не подключены.</p>
      ) : (
        <ul className="integration-list">
          {integrations.map((integration) => (
            <li key={integration.integration_id}>
              <div>
                <strong>{providerLabel(integration.provider)}</strong>
                <p>{integration.detail}</p>
                {integration.last_sync_at ? (
                  <p className="small">Синхронизация: {formatDateTime(integration.last_sync_at)}</p>
                ) : null}
              </div>
              <div className="integration-status">
                <OriginBadge origin={integration.data_origin} />
                <span>{integrationStatusLabel(integration)}</span>
              </div>
              {integration.provider === YANDEX_PROVIDER && yandexControls ? (
                <div className="integration-controls">{yandexControls}</div>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <Link className="panel-link" to="/integrations">Управлять интеграциями</Link>
    </section>
  );
}
