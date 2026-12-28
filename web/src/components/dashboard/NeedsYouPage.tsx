import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import { ApplicationActions } from '@/components/dashboard/ApplicationActions';
import { prNumberFromUrl, renderableActionIds } from '@/lib/actions';
import { useActions } from '@/lib/actions-context';
import { isExternalHref } from '@/lib/url';
import type {
  StatusIcon,
  V1Action,
  V1NeedsYouItem,
  V1NeedsYouViewModel,
} from '@/types';

const kinds = [
  { key: 'all', label: 'All' },
  { key: 'approve', label: 'Approve' },
  { key: 'confirm', label: 'Confirm' },
  { key: 'blocked', label: 'Blocked' },
  { key: 'review', label: 'Review' },
] as const;

function kindIcon(kind: string): StatusIcon {
  if (kind === 'approve') return 'badge-check';
  if (kind === 'confirm') return 'circle-help';
  if (kind === 'blocked') return 'circle-alert';
  if (kind === 'review') return 'user-search';
  return 'circle-help';
}

function needsYouHref(kind: string, cursor?: string): string {
  const params = new URLSearchParams();
  if (kind !== 'all') params.set('kind', kind);
  if (cursor) params.set('cursor', cursor);
  const query = params.toString();
  return query ? `/jobs/needs-you/?${query}` : '/jobs/needs-you/';
}

export function NeedsYouPage({
  model,
  kind,
}: {
  readonly model: V1NeedsYouViewModel;
  readonly kind: string;
}) {
  return (
    <main className="page-content needs-you-page" id="main">
      <div className="page-header-row">
        <h1 className="page-title">Needs You</h1>
        <p className="count-line" role="status">
          {model.total === 1 ? '1 item' : `${model.total} items`}
        </p>
      </div>

      <nav className="filter-tabs" aria-label="Needs You categories">
        {kinds.map((option) => (
          <a
            key={option.key}
            href={needsYouHref(option.key)}
            aria-current={option.key === kind ? 'page' : undefined}
          >
            {option.label}
          </a>
        ))}
      </nav>

      {model.items.length ? (
        <ul className="needs-list">
          {model.items.map((item) => (
            <NeedsRow key={item.id} item={item} />
          ))}
        </ul>
      ) : (
        <p className="empty-state" role="status">
          <StatusIconView name="circle-check" />
          <span>
            Nothing needs you right now. New requests will show up here.
          </span>
        </p>
      )}

      {model.next_cursor ? (
        <nav className="pagination-link" aria-label="More items">
          <a href={needsYouHref(kind, model.next_cursor)}>Show older items</a>
        </nav>
      ) : null}
    </main>
  );
}

function NeedsRow({ item }: { readonly item: V1NeedsYouItem }) {
  const { can } = useActions();
  const prNumber = prNumberFromUrl(item.links.pr);
  const actionIds = new Set(
    [item.primary_action, ...(item.secondary_actions ?? [])]
      .filter((action): action is V1Action => Boolean(action))
      .map((action) => action.id),
  );
  const flags = {
    drop: actionIds.has('drop'),
    retry: actionIds.has('retry'),
    reconcile:
      item.reason_code === 'outcome_unknown' &&
      (actionIds.has('mark_sent') || actionIds.has('mark_not_sent')),
    approveMerge:
      item.kind === 'approve' &&
      (item.reason_code === 'ready_to_approve' || actionIds.has('approve')),
  };
  const renderedActionIds = renderableActionIds(flags, can, prNumber !== null);
  const links: { href: string; label: string; primary?: boolean }[] = [];
  const seen = new Set<string>();
  const addLink = (href: string | null, label: string, primary = false) => {
    if (!href || seen.has(href)) return;
    seen.add(href);
    links.push({ href, label, primary });
  };
  addLink(
    item.primary_action?.href ?? null,
    item.primary_action?.label ?? '',
    true,
  );
  for (const action of item.secondary_actions ?? []) {
    addLink(action.href, action.label);
  }
  addLink(item.links.application, 'Open application');
  addLink(item.links.posting, 'Open posting');
  addLink(item.links.pr, 'Open review pull request');

  const suggested = [item.primary_action, ...(item.secondary_actions ?? [])]
    .filter(
      (action): action is V1Action =>
        Boolean(action && !action.href) && !renderedActionIds.has(action.id),
    )
    .map((action) => action.label)
    .filter(Boolean);

  return (
    <li className="needs-row" data-severity={item.severity}>
      <div className="needs-identity">
        <h2>{item.company}</h2>
        {item.role ? <span>{item.role}</span> : null}
        {item.age_label ? (
          <span className="needs-age">{item.age_label}</span>
        ) : null}
      </div>
      <p className="needs-reason">
        <StatusIconView name={kindIcon(item.kind)} />
        <strong>{item.title}</strong>
      </p>
      <p className="needs-explanation">{item.plain_reason}</p>
      {links.length ? (
        <div className="action-links">
          {links.map((link) => (
            <a
              key={link.href}
              href={link.href}
              className={
                link.primary ? 'action-link action-link-primary' : 'action-link'
              }
              rel={
                isExternalHref(link.href) ? 'noopener noreferrer' : undefined
              }
            >
              {link.label}
            </a>
          ))}
        </div>
      ) : null}
      <ApplicationActions
        company={item.company}
        role={item.role}
        prNumber={prNumber}
        flags={flags}
      />
      {suggested.length ? (
        <p className="needs-suggested">
          Suggested next step: {suggested.join(', ')}
        </p>
      ) : null}
      {item.reason_code ? (
        <details className="needs-details">
          <DisclosureSummary>Technical details</DisclosureSummary>
          <dl>
            <div>
              <dt>Reason code</dt>
              <dd>
                <code>{item.reason_code}</code>
              </dd>
            </div>
          </dl>
        </details>
      ) : null}
    </li>
  );
}
