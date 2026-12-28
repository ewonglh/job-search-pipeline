import { useState } from 'react';
import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  HoldCompanyForm,
  ReleaseHoldButton,
} from '@/components/dashboard/ApplicationActions';
import { formatDate } from '@/lib/format';
import type { V1CompaniesViewModel } from '@/types';

function sourceLabel(status: string): string {
  if (status === 'ok') return 'Readable';
  if (status === 'missing') return 'Not set up yet';
  if (status === 'malformed') return 'Could not be read';
  if (status === 'unreadable') return 'Could not be read';
  return 'Status unknown';
}

export function CompaniesPage({
  model,
}: {
  readonly model: V1CompaniesViewModel;
}) {
  const [skipQuery, setSkipQuery] = useState('');
  const search = skipQuery.trim().toLowerCase();
  const skips = search
    ? model.skips.filter((skip) =>
        `${skip.company} ${skip.role} ${skip.reason} ${skip.revisit_if ?? ''}`
          .toLowerCase()
          .includes(search),
      )
    : model.skips;

  return (
    <main className="page-content companies-page" id="main">
      <h1 className="page-title">Companies</h1>

      <section className="companies-section" aria-labelledby="holds-heading">
        <h2 className="section-title" id="holds-heading">
          On hold and do not apply
        </h2>
        {model.holds.length ? (
          <ul className="company-list">
            {model.holds.map((hold) => (
              <li key={hold.id} className="company-row">
                <div className="company-row-heading">
                  <strong>{hold.company}</strong>
                  <span
                    className="status-badge"
                    data-state={
                      hold.permanent
                        ? 'blocked'
                        : hold.active
                          ? 'caution'
                          : 'muted'
                    }
                  >
                    <StatusIconView
                      name={
                        hold.permanent
                          ? 'circle-x'
                          : hold.active
                            ? 'clock'
                            : 'circle-check'
                      }
                    />
                    <span>
                      {hold.permanent
                        ? 'Do not apply'
                        : hold.active
                          ? 'On hold'
                          : 'Hold ended'}
                    </span>
                  </span>
                </div>
                {hold.aliases.length > 1 ? (
                  <p className="company-meta">
                    Also matches {hold.aliases.slice(1).join(', ')}
                  </p>
                ) : null}
                {hold.host ? <p className="company-meta">{hold.host}</p> : null}
                <p>
                  {hold.permanent
                    ? 'Permanently blocked'
                    : hold.until
                      ? `On hold until ${formatDate(hold.until, hold.until)}`
                      : 'On hold'}
                </p>
                {hold.reason ? <p>{hold.reason}</p> : null}
                {hold.affected_count > 0 ? (
                  <p className="company-meta">
                    {hold.affected_count === 1
                      ? 'Covers 1 application'
                      : `Covers ${hold.affected_count} applications`}
                  </p>
                ) : null}
                <ReleaseHoldButton company={hold.company} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-state" role="status">
            <StatusIconView name="circle-check" />
            <span>No companies are on hold or blocked.</span>
          </p>
        )}
      </section>

      <HoldCompanyForm />

      <section className="companies-section" aria-labelledby="skips-heading">
        <div className="section-heading-row">
          <h2 className="section-title" id="skips-heading">
            Skipped postings
          </h2>
          <span className="count-line">{model.counts.skips}</span>
        </div>
        {model.skips.length ? (
          <label className="company-search">
            <span>Search skipped postings</span>
            <input
              type="search"
              value={skipQuery}
              onChange={(event) => setSkipQuery(event.currentTarget.value)}
              placeholder="Company, role or reason"
            />
          </label>
        ) : null}
        {skips.length ? (
          <ul className="company-list">
            {skips.map((skip) => (
              <li key={skip.id} className="company-row">
                <div className="company-row-heading">
                  <strong>{skip.company}</strong>
                  {skip.skipped_at ? (
                    <time dateTime={skip.skipped_at}>
                      {formatDate(skip.skipped_at, skip.skipped_at)}
                    </time>
                  ) : null}
                </div>
                <p className="company-meta">{skip.role}</p>
                {skip.reason ? <p>{skip.reason}</p> : null}
                {skip.revisit_if ? (
                  <p className="company-meta">Revisit if: {skip.revisit_if}</p>
                ) : null}
                {skip.link ? (
                  <p>
                    <a href={skip.link} rel="noopener noreferrer">
                      Open posting
                    </a>
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-state" role="status">
            <StatusIconView name="circle-dashed" />
            <span>
              {model.skips.length
                ? 'No skipped postings match that search.'
                : 'No postings have been skipped.'}
            </span>
          </p>
        )}
      </section>

      <section
        className="companies-section"
        aria-labelledby="deadlines-heading"
      >
        <h2 className="section-title" id="deadlines-heading">
          Deadlines
        </h2>
        {model.deadlines.length ? (
          <ul className="company-list">
            {model.deadlines.map((deadline) => (
              <li key={deadline.id} className="company-row">
                <div className="company-row-heading">
                  <strong>{deadline.what || 'Deadline'}</strong>
                  {deadline.due ? (
                    <time dateTime={deadline.due}>
                      {formatDate(deadline.due, deadline.due)}
                    </time>
                  ) : null}
                </div>
                {deadline.where ? (
                  <p className="company-meta">{deadline.where}</p>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-state" role="status">
            <StatusIconView name="circle-dashed" />
            <span>No deadlines recorded.</span>
          </p>
        )}
      </section>

      <details className="report-disclosure">
        <DisclosureSummary>Data status</DisclosureSummary>
        <ul className="evidence-counts">
          <li>Company holds: {sourceLabel(model.source_status.gates)}</li>
          <li>Skipped postings: {sourceLabel(model.source_status.skips)}</li>
          <li>Deadlines: {sourceLabel(model.source_status.deadlines)}</li>
          <li>Review queue: {sourceLabel(model.source_status.automerge)}</li>
        </ul>
      </details>
    </main>
  );
}
