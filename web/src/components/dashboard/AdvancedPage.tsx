import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  AnalyticsView,
  SourcesView,
  TailoringView,
} from '@/components/dashboard/ReportingPages';
import { formatDate } from '@/lib/format';
import type {
  AnalyticsViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
  V1ActivityViewModel,
} from '@/types';

export type AdvancedTab = 'sources' | 'tailoring' | 'analytics' | 'activity';

export type AdvancedPayload =
  | { readonly tab: 'sources'; readonly model: SystemHealthViewModel }
  | { readonly tab: 'tailoring'; readonly model: TailoringViewModel }
  | { readonly tab: 'analytics'; readonly model: AnalyticsViewModel }
  | { readonly tab: 'activity'; readonly model: V1ActivityViewModel };

const tabs: readonly { key: AdvancedTab; label: string }[] = [
  { key: 'sources', label: 'Sources' },
  { key: 'tailoring', label: 'Tailoring quality' },
  { key: 'analytics', label: 'Analytics' },
  { key: 'activity', label: 'Activity' },
];

const activityTypes = [
  { key: 'all', label: 'All' },
  { key: 'application', label: 'Applications' },
  { key: 'queue', label: 'Submission queue' },
  { key: 'event', label: 'Recruiter events' },
  { key: 'policy', label: 'Company holds' },
  { key: 'action', label: 'Actions' },
] as const;

function activityHref(type: string, cursor?: string): string {
  const params = new URLSearchParams({ tab: 'activity' });
  if (type !== 'all') params.set('type', type);
  if (cursor) params.set('cursor', cursor);
  return `/jobs/advanced/?${params.toString()}`;
}

export function AdvancedPage({
  payload,
}: {
  readonly payload: AdvancedPayload;
}) {
  return (
    <main className="page-content reporting-page advanced-page" id="main">
      <h1 className="page-title">Advanced</h1>
      <nav className="advanced-tabs" aria-label="Advanced sections">
        {tabs.map((tab) => (
          <a
            key={tab.key}
            href={`/jobs/advanced/?tab=${tab.key}`}
            aria-current={payload.tab === tab.key ? 'page' : undefined}
          >
            {tab.label}
          </a>
        ))}
      </nav>

      {payload.tab === 'sources' ? (
        <SourcesView model={payload.model} />
      ) : payload.tab === 'tailoring' ? (
        <TailoringView model={payload.model} />
      ) : payload.tab === 'analytics' ? (
        <AnalyticsView model={payload.model} />
      ) : (
        <ActivityView model={payload.model} />
      )}

      <p className="advanced-raw-link">
        <a href="/jobs/api/snapshot.json">Download snapshot JSON</a>
      </p>
    </main>
  );
}

function ActivityView({ model }: { readonly model: V1ActivityViewModel }) {
  const filterType = model.filters.type || 'all';
  return (
    <section className="activity-view" aria-label="Activity">
      <h2 className="section-title">Activity</h2>
      <nav className="filter-tabs" aria-label="Activity types">
        {activityTypes.map((option) => (
          <a
            key={option.key}
            href={activityHref(option.key)}
            aria-current={option.key === filterType ? 'page' : undefined}
          >
            {option.label}
          </a>
        ))}
      </nav>
      {model.items.length ? (
        <ol className="activity-list">
          {model.items.map((item) => (
            <li key={item.id}>
              <div className="activity-main">
                {item.href ? (
                  <a href={item.href}>{item.title}</a>
                ) : (
                  <strong>{item.title}</strong>
                )}
                {item.detail ? <span>{item.detail}</span> : null}
              </div>
              {item.at ? (
                <time dateTime={item.at}>{formatDate(item.at, '')}</time>
              ) : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="empty-state" role="status">
          <StatusIconView name="circle-dashed" />
          <span>No activity recorded for this filter.</span>
        </p>
      )}
      {model.next_cursor ? (
        <nav className="pagination-link" aria-label="More activity">
          <a href={activityHref(filterType, model.next_cursor)}>
            Show older activity
          </a>
        </nav>
      ) : null}
      {model.actions !== undefined ? (
        <ActionAuditTable actions={model.actions} />
      ) : null}
    </section>
  );
}

function ActionAuditTable({
  actions,
}: {
  readonly actions: V1ActivityViewModel['actions'];
}) {
  const rows = [...(actions ?? [])].sort((left, right) => {
    const leftTime = left.timestamp ? Date.parse(left.timestamp) : Number.NaN;
    const rightTime = right.timestamp
      ? Date.parse(right.timestamp)
      : Number.NaN;
    if (
      Number.isFinite(leftTime) &&
      Number.isFinite(rightTime) &&
      leftTime !== rightTime
    ) {
      return rightTime - leftTime;
    }
    return 0;
  });
  return (
    <section className="action-audit" aria-labelledby="action-audit-heading">
      <h3 className="section-title" id="action-audit-heading">
        Action audit
      </h3>
      {rows.length ? (
        <div className="action-audit-scroll">
          <table className="action-audit-table">
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Actor</th>
                <th scope="col">Action</th>
                <th scope="col">Target</th>
                <th scope="col">Result</th>
                <th scope="col">Note or error</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr
                  key={`${row.timestamp ?? 'none'}-${row.action}-${row.target}-${index}`}
                  data-ok={row.ok}
                >
                  <td>
                    <time dateTime={row.timestamp ?? undefined}>
                      {formatDate(row.timestamp, 'No time')}
                    </time>
                  </td>
                  <td>{row.actor}</td>
                  <td>
                    <code>{row.action}</code>
                  </td>
                  <td>{row.target || '—'}</td>
                  <td className="action-audit-result" data-ok={row.ok}>
                    {row.ok ? 'Succeeded' : 'Failed'}
                  </td>
                  <td>
                    {row.ok
                      ? row.note || '—'
                      : [row.error_code, row.note]
                          .filter(Boolean)
                          .join(' · ') || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="empty-state" role="status">
          <StatusIconView name="circle-dashed" />
          <span>No action audit entries yet.</span>
        </p>
      )}
    </section>
  );
}
