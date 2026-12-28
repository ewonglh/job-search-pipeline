import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import type { StatusIcon, V1SetupCheck, V1SetupViewModel } from '@/types';

function statusIcon(status: V1SetupCheck['status']): StatusIcon {
  if (status === 'pass') return 'badge-check';
  if (status === 'warn') return 'triangle-alert';
  return 'circle-alert';
}

function statusWord(status: V1SetupCheck['status']): string {
  if (status === 'pass') return 'Ready';
  if (status === 'warn') return 'Warning';
  return 'Needs fixing';
}

export function SetupPage({ model }: { readonly model: V1SetupViewModel }) {
  return (
    <main className="page-content setup-page" id="main">
      <h1 className="page-title">Setup &amp; Health</h1>

      <ul className="setup-summary" aria-label="Setup summary">
        <li data-state="pass">
          <StatusIconView name="badge-check" />
          <span>{model.summary.passed} ready</span>
        </li>
        <li data-state="warn">
          <StatusIconView name="triangle-alert" />
          <span>{model.summary.warnings} warnings</span>
        </li>
        <li data-state="fail">
          <StatusIconView name="circle-alert" />
          <span>{model.summary.failed} need fixing</span>
        </li>
      </ul>

      {model.groups.length ? (
        <div className="setup-groups">
          {model.groups.map((group) => (
            <section
              className="setup-group"
              key={group.id}
              aria-labelledby={`setup-group-${group.id}`}
            >
              <h2 className="section-title" id={`setup-group-${group.id}`}>
                {group.label}
              </h2>
              <ul className="setup-checks">
                {group.checks.map((check) => (
                  <li key={check.id} data-status={check.status}>
                    <StatusIconView name={statusIcon(check.status)} />
                    <div className="setup-check-body">
                      <div className="setup-check-heading">
                        <strong>{check.label}</strong>
                        <span className="status-word" data-state={check.status}>
                          {statusWord(check.status)}
                        </span>
                      </div>
                      {check.message ? <p>{check.message}</p> : null}
                      {check.hint ? (
                        <p className="setup-hint">{check.hint}</p>
                      ) : null}
                      {check.technical ? (
                        <details className="setup-technical">
                          <DisclosureSummary>
                            Technical detail
                          </DisclosureSummary>
                          <code>{check.technical}</code>
                        </details>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      ) : (
        <p className="empty-state" role="status">
          <StatusIconView name="circle-help" />
          <span>Setup checks have not run yet.</span>
        </p>
      )}

      <section className="setup-group" aria-labelledby="schedule-heading">
        <h2 className="section-title" id="schedule-heading">
          Schedule and pipeline
        </h2>
        {model.pipeline.lanes.length ? (
          <ul className="company-list">
            {model.pipeline.lanes.map((lane, index) => (
              <li key={lane.id ?? lane.label ?? index} className="company-row">
                <div className="company-row-heading">
                  <strong>{lane.label ?? lane.id ?? 'Pipeline lane'}</strong>
                  {lane.last_result ? <span>{lane.last_result}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty-state" role="status">
            <StatusIconView name="circle-dashed" />
            <span>No scheduled runs are reported here yet.</span>
          </p>
        )}
      </section>

      <p className="setup-diagnostics-link">
        <a href="/jobs/advanced/?tab=sources">
          View source details in Advanced
        </a>
      </p>
    </main>
  );
}
