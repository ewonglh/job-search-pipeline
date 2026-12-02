import { ArrowLeft } from 'lucide-react';
import { DisclosureSummary } from '@/components/DisclosureSummary';
import type { RunDetailViewModel } from '@/types';

export function RunDetailPage({
  detail,
}: {
  readonly detail: RunDetailViewModel;
}) {
  return (
    <main className="page-content reporting-page run-detail-page" id="main">
      <a className="application-back-link" href={detail.back_href}>
        <ArrowLeft aria-hidden="true" />
        <span>Runs</span>
      </a>
      <h1 className="page-title">{detail.title}</h1>
      {detail.state !== 'available' ? (
        <p className="report-empty" role="status">
          {detail.message}
        </p>
      ) : (
        <>
          <section className="run-detail-record" aria-labelledby="run-identity">
            <h2 id="run-identity">{detail.identity}</h2>
            <dl className="run-detail-grid">
              {detail.fields?.map((field) => (
                <div key={field.label}>
                  <dt>{field.label}</dt>
                  <dd>{field.value}</dd>
                </div>
              ))}
            </dl>
            <details className="report-disclosure">
              <DisclosureSummary>Application and artifact joins</DisclosureSummary>
              <dl className="run-detail-grid">
                {detail.joins?.map((field) => (
                  <div key={field.label}>
                    <dt>{field.label}</dt>
                    <dd>{field.value}</dd>
                  </div>
                ))}
              </dl>
            </details>
            <p>Attention codes: {detail.attention}</p>
          </section>
          <section className="run-detail-tools" aria-labelledby="run-tools-title">
            <h2 id="run-tools-title">Redacted tool timeline</h2>
            {detail.tools?.length ? (
              <ol className="application-timeline">
                {detail.tools.map((tool, index) => (
                  <li key={`${tool.tool_call}-${index}`}>
                    <strong>{tool.name}</strong>
                    <dl className="run-detail-grid">
                      <div>
                        <dt>Tool call</dt>
                        <dd>{tool.tool_call}</dd>
                      </div>
                      <div>
                        <dt>Started</dt>
                        <dd>{tool.started}</dd>
                      </div>
                      <div>
                        <dt>Finished</dt>
                        <dd>{tool.finished}</dd>
                      </div>
                      <div>
                        <dt>Duration (ms)</dt>
                        <dd>{tool.duration_ms}</dd>
                      </div>
                      <div>
                        <dt>Result</dt>
                        <dd>{tool.result}</dd>
                      </div>
                      <div>
                        <dt>Retry context</dt>
                        <dd>{tool.retry_context}</dd>
                      </div>
                    </dl>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="report-supporting-line">
                No redacted tool details are available for this run.
              </p>
            )}
            <details className="report-disclosure">
              <DisclosureSummary>What is included</DisclosureSummary>
              <p>
                Only sanitized tool names, event times, durations, results, and
                retry context are shown. Raw arguments and output are omitted.
              </p>
            </details>
          </section>
        </>
      )}
    </main>
  );
}
