import { ArrowLeft, ArrowUpRight } from 'lucide-react';
import { InfoPopover } from '@/components/InfoPopover';
import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import type { ApplicationDetailViewModel } from '@/types';

export function ApplicationDetailPage({
  detail,
}: {
  readonly detail: ApplicationDetailViewModel;
}) {
  const recordFields = [
    { label: 'Source', value: detail.source_code },
    { label: 'Recorded stage code', value: detail.stage_code },
    ...detail.attempt_details.flatMap((attempt, index) => [
      { label: `Queue status ${index + 1}`, value: attempt.status },
      { label: `Attempt state ${index + 1}`, value: attempt.attempt_state },
      { label: `Blocker code ${index + 1}`, value: attempt.blocker_code },
    ]),
    ...detail.event_details.map((value) => ({
      label: 'Event code',
      value,
    })),
  ].filter((field) => field.value);

  return (
    <main className="page-content application-detail-page" id="main">
      <a className="application-back-link" href={detail.back_href}>
        <ArrowLeft aria-hidden="true" />
        <span>Applications</span>
      </a>
      <h1 className="page-title">{detail.title}</h1>
      <p className="application-detail-role">{detail.role}</p>
      <div className="application-detail-status">
        <span className="stage-badge">
          <StatusIconView name={detail.status_icon} />
          <span>{detail.status}</span>
        </span>
        <InfoPopover
          title={detail.status}
          ariaLabel={detail.status_info_aria_label}
        >
          {detail.status_meaning}
        </InfoPopover>
      </div>

      <section
        className="application-detail-section"
        aria-labelledby="next-check-heading"
      >
        <div className="application-next-check-heading">
          <h2 id="next-check-heading">Next check</h2>
          {detail.next_check_info ? (
            <InfoPopover
              title="Next check"
              ariaLabel={detail.next_check_info_aria_label}
            >
              {detail.next_check_info}
            </InfoPopover>
          ) : null}
        </div>
        <div className="application-next-check">
          <p>{detail.next_check || 'No next check recorded.'}</p>
          <div
            className="application-evidence-links"
            aria-label="Related evidence"
          >
            {detail.link ? (
              <a href={detail.link} rel="noreferrer">
                Posting <ArrowUpRight aria-hidden="true" />
              </a>
            ) : null}
            {detail.pr ? (
              <a href={detail.pr} rel="noreferrer">
                Review pull request <ArrowUpRight aria-hidden="true" />
              </a>
            ) : null}
            {detail.needs_queue_evidence_link ? (
              <a href="/jobs/system-health/#source-queue">
                System health · queue evidence
              </a>
            ) : null}
          </div>
        </div>
      </section>

      <section
        className="application-detail-section"
        aria-labelledby="timeline-heading"
      >
        <h2 id="timeline-heading">Timeline</h2>
        <ol className="application-timeline">
          {detail.timeline.map((item, index) => (
            <li key={`${index}-${item}`}>{item}</li>
          ))}
        </ol>
      </section>

      <details className="application-record-details">
        <DisclosureSummary>Record details</DisclosureSummary>
        <p>{detail.provenance}</p>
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
