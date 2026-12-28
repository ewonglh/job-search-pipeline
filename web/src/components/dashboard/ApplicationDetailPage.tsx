import { ArrowLeft, ArrowUpRight, FileText } from 'lucide-react';
import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import { ApplicationActions } from '@/components/dashboard/ApplicationActions';
import { prNumberFromUrl, renderableActionIds } from '@/lib/actions';
import { useActions } from '@/lib/actions-context';
import { formatDate } from '@/lib/format';
import { isExternalHref } from '@/lib/url';
import type { V1ApplicationDetailViewModel, V1Action } from '@/types';

function policyNote(detail: V1ApplicationDetailViewModel): string | null {
  const { policy } = detail;
  if (policy.banned) {
    return policy.reason ? `Do not apply: ${policy.reason}` : 'Do not apply';
  }
  if (policy.active && policy.hold) {
    const until = policy.until
      ? ` until ${formatDate(policy.until, policy.until)}`
      : '';
    const reason = policy.reason ? `: ${policy.reason}` : '';
    return `On hold${until}${reason}`;
  }
  if (policy.skipped) {
    return policy.skip_reason ? `Skipped: ${policy.skip_reason}` : 'Skipped';
  }
  return null;
}

function actionLinks(
  detail: V1ApplicationDetailViewModel,
  renderedActionIds: ReadonlySet<string>,
) {
  const links: { href: string; label: string; primary: boolean }[] = [];
  const seen = new Set<string>();
  const actions: readonly V1Action[] = detail.next_actions ?? [];
  for (let index = 0; index < actions.length; index += 1) {
    const action = actions[index]!;
    if (!action.href || seen.has(action.href)) continue;
    seen.add(action.href);
    links.push({
      href: action.href,
      label: action.label,
      primary: index === 0,
    });
  }
  for (const [key, label] of [
    ['posting', 'Open posting'],
    ['pr', 'Open review pull request'],
  ] as const) {
    const href = detail.links[key];
    if (href && !seen.has(href)) {
      seen.add(href);
      links.push({ href, label, primary: false });
    }
  }
  const suggested = actions
    .filter((action) => !action.href && !renderedActionIds.has(action.id))
    .map((action) => action.label)
    .filter(Boolean);
  return { links, suggested };
}

export function ApplicationDetailPage({
  detail,
}: {
  readonly detail: V1ApplicationDetailViewModel;
}) {
  const { can } = useActions();
  const prNumber = detail.pr_number ?? prNumberFromUrl(detail.links.pr);
  const actionIds = new Set((detail.next_actions ?? []).map((a) => a.id));
  const statuses = detail.advanced.queue_rows.map((row) =>
    row.status.trim().toLowerCase(),
  );
  const outcomeUnknown =
    statuses.includes('outcome_unknown') ||
    (detail.advanced.attempt_state ?? '').trim().toLowerCase() ===
      'outcome_unknown';
  const flags = {
    drop:
      actionIds.has('drop') ||
      statuses.some((status) =>
        ['queued', 'retry_later', 'blocked', 'outcome_unknown'].includes(
          status,
        ),
      ),
    retry:
      !outcomeUnknown &&
      (actionIds.has('retry') ||
        statuses.some((status) =>
          ['blocked', 'failed', 'retry_later'].includes(status),
        )),
    reconcile: outcomeUnknown,
    approveMerge: detail.merge_ready !== false && prNumber !== null,
  };
  const renderedActionIds = renderableActionIds(flags, can, prNumber !== null);
  const { links, suggested } = actionLinks(detail, renderedActionIds);
  const hasControls = renderedActionIds.size > 0;
  const recordFields = [
    { label: 'Source', value: detail.identity.source },
    { label: 'Recorded stage code', value: detail.advanced.raw_stage_code },
    ...detail.advanced.queue_rows.flatMap((attempt, index) => [
      { label: `Queue status ${index + 1}`, value: attempt.status },
      { label: `Attempt state ${index + 1}`, value: attempt.attempt_state },
      { label: `Blocker code ${index + 1}`, value: attempt.blocker_code },
    ]),
    ...detail.advanced.event_codes.map((value) => ({
      label: 'Event code',
      value,
    })),
  ].filter((field) => field.value);
  const holdNote = policyNote(detail);

  return (
    <main className="page-content application-detail-page" id="main">
      <a className="application-back-link" href="/jobs/applications/">
        <ArrowLeft aria-hidden="true" />
        <span>Applications</span>
      </a>
      <h1 className="page-title">{detail.title}</h1>
      <p className="application-detail-role">{detail.identity.role}</p>
      <div className="application-detail-status">
        <span className="stage-badge">
          <StatusIconView name={detail.stage_icon} />
          <span>{detail.stage_label}</span>
        </span>
        {detail.stage_meaning ? (
          <span className="stage-meaning">{detail.stage_meaning}</span>
        ) : null}
      </div>
      {holdNote ? <p className="policy-note">{holdNote}</p> : null}

      <section
        className="application-detail-section"
        aria-labelledby="next-actions-heading"
      >
        <h2 className="section-title" id="next-actions-heading">
          What to do next
        </h2>
        {links.length ? (
          <div className="action-links">
            {links.map((link) => (
              <a
                key={link.href}
                className={
                  link.primary
                    ? 'action-link action-link-primary'
                    : 'action-link'
                }
                href={link.href}
                rel={
                  isExternalHref(link.href) ? 'noopener noreferrer' : undefined
                }
              >
                {link.label}
                <ArrowUpRight aria-hidden="true" />
              </a>
            ))}
          </div>
        ) : hasControls ? null : (
          <p className="empty-inline">No action is needed right now.</p>
        )}
        <ApplicationActions
          company={detail.identity.company}
          role={detail.identity.role}
          prNumber={prNumber}
          flags={flags}
        />
        {suggested.length ? (
          <p className="needs-suggested">
            Suggested next step: {suggested.join(', ')}
          </p>
        ) : null}
      </section>

      <section
        className="application-detail-section"
        aria-labelledby="resume-heading"
      >
        <h2 className="section-title" id="resume-heading">
          Resume
        </h2>
        {detail.resume.review_note ? <p>{detail.resume.review_note}</p> : null}
        {detail.resume.files.length ? (
          <ul className="resume-file-list">
            {detail.resume.files.map((file) => (
              <li key={file}>
                <FileText aria-hidden="true" />
                <span>{file}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-inline">
            No resume files are listed for this application.
          </p>
        )}
        {detail.resume.packet_path_label ? (
          <details className="application-record-details">
            <DisclosureSummary>Packet location</DisclosureSummary>
            <p>
              <code>{detail.resume.packet_path_label}</code>
            </p>
          </details>
        ) : null}
      </section>

      <section
        className="application-detail-section"
        aria-labelledby="timeline-heading"
      >
        <h2 className="section-title" id="timeline-heading">
          Timeline
        </h2>
        {detail.timeline.length ? (
          <ol className="application-timeline">
            {detail.timeline.map((item, index) => (
              <li key={`${index}-${item.label}`}>
                <div className="timeline-main">
                  <strong>{item.label}</strong>
                  {item.detail ? <span>{item.detail}</span> : null}
                </div>
                {item.at ? (
                  <time dateTime={item.at}>{formatDate(item.at, '')}</time>
                ) : null}
              </li>
            ))}
          </ol>
        ) : (
          <p className="empty-inline">No timeline events recorded yet.</p>
        )}
      </section>

      <details className="application-record-details">
        <DisclosureSummary>Record details</DisclosureSummary>
        {detail.advanced.provenance ? (
          <p>{detail.advanced.provenance}</p>
        ) : null}
        <dl>
          {recordFields.map((field, index) => (
            <div key={`${field.label}-${index}`}>
              <dt>{field.label}</dt>
              <dd>
                <code>{field.value}</code>
              </dd>
            </div>
          ))}
        </dl>
        <p>Dated evidence above comes from recorded claims and events only.</p>
      </details>
    </main>
  );
}
