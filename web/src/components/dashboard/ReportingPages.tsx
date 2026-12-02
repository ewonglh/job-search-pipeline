import { useEffect, useState, type FormEvent } from 'react';
import { ChevronRight, CircleHelp } from 'lucide-react';
import { InfoPopover } from '@/components/InfoPopover';
import { DisclosureSummary } from '@/components/DisclosureSummary';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  formatIsoDateForDisplay,
  parseDisplayDate,
} from '@/lib/date-input';
import type {
  AnalyticsBar,
  AnalyticsPoint,
  AnalyticsViewModel,
  RunsViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
} from '@/types';

export function AnalyticsPage({
  model,
}: {
  readonly model: AnalyticsViewModel;
}) {
  const { status, activity } = model;
  const [startDate, setStartDate] = useState(() =>
    formatIsoDateForDisplay(activity.start),
  );
  const [endDate, setEndDate] = useState(() =>
    formatIsoDateForDisplay(activity.end),
  );
  const [dateError, setDateError] = useState<string | null>(null);

  useEffect(() => {
    setStartDate(formatIsoDateForDisplay(activity.start));
    setEndDate(formatIsoDateForDisplay(activity.end));
    setDateError(null);
  }, [activity.start, activity.end]);

  const handleDateSubmit = (event: FormEvent<HTMLFormElement>) => {
    const start = parseDisplayDate(startDate);
    const end = parseDisplayDate(endDate);
    if (!start || !end) {
      event.preventDefault();
      setDateError('Enter both dates as DD/MM/YYYY.');
      return;
    }
    if (start > end) {
      event.preventDefault();
      setDateError('Start date must be on or before end date.');
      return;
    }
    setDateError(null);
  };

  return (
    <main className="page-content reporting-page analytics-page" id="main">
      <h1 className="page-title">{model.title}</h1>
      <section
        className="analytics-status"
        aria-labelledby="analytics-status-title"
      >
        <div className="report-heading-row">
          <div>
            <h2 id="analytics-status-title">{status.heading}</h2>
            <p className="report-supporting-line">{status.all_dates_label}</p>
          </div>
          <InfoPopover
            title="Application status counts"
            ariaLabel="Information about application status counts"
          >
            {status.info}
          </InfoPopover>
        </div>
        {status.groups.length ? (
          <div className="analytics-status-groups">
            {status.groups.map((group) => (
              <section className="analytics-status-group" key={group.label}>
                <div className="analytics-group-heading">
                  <h3>{group.label}</h3>
                  <span>{group.total_label}</span>
                </div>
                <ul className="analytics-status-list">
                  {group.rows.map((row) => (
                    <li key={row.label}>
                      <span className="analytics-status-label">
                        <StatusIconView name={row.icon} />
                        {row.href ? (
                          <a href={row.href}>{row.label}</a>
                        ) : (
                          row.label
                        )}
                      </span>
                      <span
                        className="analytics-status-track"
                        aria-hidden="true"
                      >
                        <span
                          data-positive={row.count > 0 ? 'true' : undefined}
                          style={{
                            width: `${row.bar_width}%`,
                            minWidth: row.count > 0 ? '6px' : '0px',
                          }}
                        />
                      </span>
                      <span className="numeric">{row.count}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        ) : (
          <p className="report-empty" role="status">
            <CircleHelp aria-hidden="true" />
            <span>{status.empty_label}</span>
          </p>
        )}
      </section>

      <section
        className="analytics-activity"
        aria-labelledby="analytics-activity-title"
      >
        <div className="report-heading-row">
          <h2 id="analytics-activity-title">{activity.heading}</h2>
        </div>
        <nav className="analytics-range-options" aria-label="Time range">
          {activity.ranges.map((range) => (
            <a
              href={range.href}
              aria-current={range.current ? 'true' : undefined}
              key={range.label}
            >
              {range.label}
            </a>
          ))}
        </nav>
        <details
          className="analytics-custom-dates"
          open={activity.query.period === 'custom'}
        >
          <DisclosureSummary>Custom dates</DisclosureSummary>
          <form
            method="get"
            action="/jobs/analytics/"
            onSubmit={handleDateSubmit}
          >
            <input type="hidden" name="period" value="custom" />
            <input
              type="hidden"
              name="start"
              value={parseDisplayDate(startDate) ?? ''}
            />
            <input
              type="hidden"
              name="end"
              value={parseDisplayDate(endDate) ?? ''}
            />
            {activity.query.company ? (
              <input
                type="hidden"
                name="company"
                value={activity.query.company}
              />
            ) : null}
            <label>
              Start date (DD/MM/YYYY)
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                placeholder="DD/MM/YYYY"
                value={startDate}
                aria-invalid={dateError ? true : undefined}
                onChange={(event) => {
                  setStartDate(event.currentTarget.value);
                  setDateError(null);
                }}
              />
            </label>
            <label>
              End date (DD/MM/YYYY)
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                placeholder="DD/MM/YYYY"
                value={endDate}
                aria-invalid={dateError ? true : undefined}
                onChange={(event) => {
                  setEndDate(event.currentTarget.value);
                  setDateError(null);
                }}
              />
            </label>
            {dateError ? (
              <p className="analytics-date-error" role="alert">
                {dateError}
              </p>
            ) : null}
            <button type="submit">Apply range</button>
          </form>
        </details>
        <p className="report-supporting-line">
          {activity.selected_dates_label}
        </p>
        <AnalyticsChart chart={activity.charts[0]!} />
        <details className="analytics-more-activity">
          <DisclosureSummary>More activity</DisclosureSummary>
          <div className="analytics-more-grid">
            {activity.charts.slice(1, 4).map((chart) => (
              <AnalyticsChart key={chart.title} chart={chart} />
            ))}
          </div>
          {activity.charts[4] ? (
            <AnalyticsChart chart={activity.charts[4]} />
          ) : null}
        </details>
      </section>
      <details className="report-disclosure why-counts-differ">
        <DisclosureSummary>{model.why_counts_differ.label}</DisclosureSummary>
        <p>{model.why_counts_differ.text}</p>
      </details>
    </main>
  );
}

function AnalyticsChart({
  chart,
}: {
  readonly chart: AnalyticsViewModel['activity']['charts'][number];
}) {
  return (
    <section className="analytics-chart" aria-label={chart.title}>
      <h3>{chart.title}</h3>
      {chart.notice ? (
        <p className="chart-notice" role="status">
          {chart.notice}
          {!chart.bars.length && !chart.points.length ? (
            <>
              {' '}
              <a href={chart.notice_href}>{chart.notice_link_label}</a>
            </>
          ) : null}
        </p>
      ) : null}
      {chart.trend && chart.points.length ? (
        <TrendChart
          points={chart.points}
          segments={chart.segments}
          textAlternative={chart.text_alternative}
        />
      ) : !chart.trend && chart.bars.length ? (
        <>
          <ul className="analytics-chart-bars" aria-label={chart.title}>
            {chart.bars.map((bar) => (
              <AnalyticsBarRow key={bar.title} bar={bar} />
            ))}
          </ul>
          <p className="sr-only">{chart.text_alternative}</p>
        </>
      ) : null}
      {chart.data.length ? (
        <details className="analytics-chart-data">
          <DisclosureSummary>Chart data</DisclosureSummary>
          <div className="analytics-data-table-wrap">
            <table>
              <caption>{chart.title} · Singapore dates</caption>
              <thead>
                <tr>
                  <th scope="col">Interval</th>
                  <th scope="col">Observed</th>
                  <th scope="col">Applications</th>
                </tr>
              </thead>
              <tbody>
                {chart.data.map((bar) => (
                  <tr key={bar.title}>
                    <th scope="row">{bar.label}</th>
                    <td className="numeric">{bar.count_label}</td>
                    <td className="numeric">
                      {bar.href ? (
                        <a href={bar.href}>{bar.applications} applications</a>
                      ) : (
                        `${bar.applications} applications`
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </section>
  );
}

function AnalyticsBarRow({ bar }: { readonly bar: AnalyticsBar }) {
  const label = bar.href ? <a href={bar.href}>{bar.label}</a> : bar.label;
  return (
    <li
      title={bar.title}
      data-unknown={bar.value === null ? 'true' : undefined}
    >
      <span className="analytics-bar-label">{label}</span>
      <span className="analytics-bar-track" aria-hidden="true">
        {bar.value !== null ? (
          <span
            data-positive={
              bar.value !== null && bar.value > 0 ? 'true' : undefined
            }
            style={{
              width: `${bar.bar_width}%`,
              minWidth: bar.value !== null && bar.value > 0 ? '6px' : '0px',
            }}
          />
        ) : null}
      </span>
      <span className="numeric">{bar.count_label}</span>
    </li>
  );
}

function TrendChart({
  points,
  segments,
  textAlternative,
}: {
  readonly points: readonly AnalyticsPoint[];
  readonly segments: AnalyticsViewModel['activity']['charts'][number]['segments'];
  readonly textAlternative: string;
}) {
  return (
    <>
      <svg
        className="analytics-trend-chart"
        role="img"
        aria-label={textAlternative}
        viewBox="0 0 760 190"
      >
        <line x1="42" y1="142" x2="718" y2="142" />
        {segments.map((segment, index) => (
          <polyline
            key={index}
            points={segment.map((point) => `${point.x},${point.y}`).join(' ')}
          />
        ))}
        {points.map((point, index) => (
          <g key={`${point.label}-${index}`}>
            {point.value === null ? (
              <text
                className="unknown-interval"
                x={point.x}
                y={index % 2 ? 46 : 30}
                textAnchor="middle"
              >
                ?
              </text>
            ) : point.href ? (
              <a
                href={point.href}
                aria-label={`${point.label}: ${point.count_label}; ${point.applications} applications`}
              >
                <circle cx={point.x} cy={point.y!} r="6">
                  <title>
                    {point.label}: {point.count_label}
                  </title>
                </circle>
                <text x={point.x} y={point.y! - 13} textAnchor="middle">
                  {point.count_label}
                </text>
              </a>
            ) : (
              <>
                <circle cx={point.x} cy={point.y!} r="6">
                  <title>
                    {point.label}: {point.count_label}
                  </title>
                </circle>
                <text x={point.x} y={point.y! - 13} textAnchor="middle">
                  {point.count_label}
                </text>
              </>
            )}
            <text x={point.x} y="176" textAnchor="middle">
              {point.label}
            </text>
          </g>
        ))}
      </svg>
      <p className="sr-only">{textAlternative}</p>
    </>
  );
}

export function TailoringPage({
  model,
}: {
  readonly model: TailoringViewModel;
}) {
  return (
    <main className="page-content reporting-page tailoring-page" id="main">
      <h1 className="page-title">{model.title}</h1>
      <p className="tailoring-summary" role="status">
        {model.summary}
      </p>
      <section
        className="tailoring-comparison"
        aria-labelledby="tailoring-comparison-title"
      >
        <div className="report-heading-row">
          <h2 id="tailoring-comparison-title">
            Potential tailoring mismatches
          </h2>
          <InfoPopover
            title="Paired review comparison"
            ariaLabel="Information about the paired review comparison"
          >
            {model.comparison.meaning}
          </InfoPopover>
        </div>
        <p className="tailoring-comparison-value">
          {model.comparison.available ? model.comparison.label : 'Unavailable'}
        </p>
        {model.comparison.available ? (
          <p className="report-supporting-line">
            Model accepted, owner decision unknown:{' '}
            {model.comparison.unknown_owner}.
          </p>
        ) : null}
      </section>
      <details className="report-disclosure tailoring-counts">
        <DisclosureSummary>Review counts</DisclosureSummary>
        <div className="analytics-data-table-wrap">
          <table>
            <caption>Recorded review decisions</caption>
            <thead>
              <tr>
                <th scope="col">Decision</th>
                <th scope="col" className="numeric">
                  Model review
                </th>
                <th scope="col" className="numeric">
                  Your review
                </th>
              </tr>
            </thead>
            <tbody>
              {model.review_counts.map((row) => (
                <tr key={row.decision}>
                  <th scope="row">{row.decision}</th>
                  <td className="numeric">
                    {row.model}
                    {row.model_rate ? <small>{row.model_rate}</small> : null}
                  </td>
                  <td className="numeric">
                    {row.owner}
                    {row.owner_rate ? <small>{row.owner_rate}</small> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <details className="report-disclosure tailoring-evidence">
        <DisclosureSummary>
          Collection freshness, methodology and evidence
        </DisclosureSummary>
        <ul className="tailoring-freshness">
          {model.freshness.map((row) => (
            <li key={row.label}>
              <StatusIconView name={row.icon} />
              <span>{row.label}</span>
              <strong>{row.state_label}</strong>
              <span>{row.age}</span>
            </li>
          ))}
        </ul>
        <p>{model.methodology}</p>
        <p>
          Review or pre-submission records without a usable CV version:{' '}
          {model.evidence.without_artifact_head}.
        </p>
        {model.evidence.provenance.length ? (
          <ul className="evidence-counts">
            {model.evidence.provenance.map((row) => (
              <li key={row.label}>
                {row.label} · {row.count}
              </li>
            ))}
          </ul>
        ) : (
          <p>Artifact provenance counts are unavailable.</p>
        )}
        {model.evidence.rework_reasons.length ? (
          <>
            <h3>Recorded rework reasons</h3>
            <ul className="evidence-counts">
              {model.evidence.rework_reasons.map((row) => (
                <li key={row.label}>
                  {row.label} · {row.count}
                </li>
              ))}
            </ul>
          </>
        ) : null}
        <p>{model.evidence.identifiers_label}</p>
      </details>
    </main>
  );
}

export function RunsPage({ model }: { readonly model: RunsViewModel }) {
  return (
    <main className="page-content reporting-page runs-page" id="main">
      <h1 className="page-title">{model.title}</h1>
      {model.empty_label ? (
        <p className="report-empty" role="status">
          <CircleHelp aria-hidden="true" />
          <span>
            {model.empty_label} <a href={model.empty_href}>Source evidence</a>
          </span>
        </p>
      ) : (
        <>
          <div className="report-heading-row run-list-heading">
            <h2>Run history</h2>
            <span className={`state-word state-${model.source_state}`}>
              <StatusIconView
                name={
                  model.source_state === 'fresh'
                    ? 'check'
                    : model.source_state === 'stale'
                      ? 'clock'
                      : model.source_state === 'unavailable'
                        ? 'circle-alert'
                        : 'circle-help'
                }
              />
              {model.source_state_label}
            </span>
          </div>
          <p className="report-supporting-line">
            {model.pagination.total} recorded runs · {model.pagination.label}
          </p>
          <ul className="run-list">
            {model.rows.map((row, index) => (
              <li className="run-row" key={`${row.job}-${row.run_id}-${index}`}>
                <div className="run-row-heading">
                  <StatusIconView name={row.icon} />
                  <span className="run-row-state">{row.label}</span>
                  <span className="run-row-identity">
                    {row.href ? (
                      <a href={row.href}>
                        {row.job} · {row.run_id}
                      </a>
                    ) : (
                      `${row.job} · ${row.run_id}`
                    )}
                  </span>
                </div>
                <dl className="run-summary-grid">
                  <div>
                    <dt>Execution</dt>
                    <dd>{row.execution}</dd>
                  </div>
                  <div>
                    <dt>Completion</dt>
                    <dd>{row.completion}</dd>
                  </div>
                  <div>
                    <dt>Tool trace</dt>
                    <dd>{row.tool_trace}</dd>
                  </div>
                  <div>
                    <dt>Finished</dt>
                    <dd>{row.finished}</dd>
                  </div>
                </dl>
                <details>
                  <DisclosureSummary>Additional run evidence</DisclosureSummary>
                  <dl className="run-detail-grid">
                    <div>
                      <dt>Started</dt>
                      <dd>{row.started}</dd>
                    </div>
                    <div>
                      <dt>Run duration (ms)</dt>
                      <dd>{row.duration_ms ?? 'Unknown'}</dd>
                    </div>
                    <div>
                      <dt>Attention codes</dt>
                      <dd>{row.attention}</dd>
                    </div>
                    <div>
                      <dt>Business result</dt>
                      <dd>{row.business_result}</dd>
                    </div>
                    <div>
                      <dt>Application join</dt>
                      <dd>{row.application_join}</dd>
                    </div>
                    <div>
                      <dt>Artifact join</dt>
                      <dd>{row.artifact_join}</dd>
                    </div>
                    <div>
                      <dt>Delivery</dt>
                      <dd>{row.delivery}</dd>
                    </div>
                  </dl>
                </details>
              </li>
            ))}
          </ul>
          <nav className="report-pagination" aria-label="Run pages">
            {model.pagination.previous_href ? (
              <a href={model.pagination.previous_href}>Previous</a>
            ) : (
              <span>Previous</span>
            )}
            <span>{model.pagination.label}</span>
            {model.pagination.next_href ? (
              <a href={model.pagination.next_href}>Next</a>
            ) : (
              <span>Next</span>
            )}
          </nav>
        </>
      )}
      <details className="report-disclosure run-methodology">
        <DisclosureSummary>How run history is collected</DisclosureSummary>
        <p>{model.methodology}</p>
        {model.empty_label ? (
          <p>
            Collection status: {model.collection_status}
            {model.source_error ? ` · ${model.source_error}` : ''}
          </p>
        ) : null}
      </details>
    </main>
  );
}

export function SystemHealthPage({
  model,
}: {
  readonly model: SystemHealthViewModel;
}) {
  useEffect(() => {
    const fragment = window.location.hash.slice(1);
    if (!fragment) return;
    window.requestAnimationFrame(() => {
      const target = document.getElementById(fragment);
      if (target instanceof HTMLDetailsElement) target.open = true;
      target?.scrollIntoView({ block: 'start' });
    });
  }, []);

  return (
    <main className="page-content reporting-page system-health-page" id="main">
      <h1 className="page-title">{model.title}</h1>
      {model.rows.length ? (
        <>
          <div className="health-ledger-heading" aria-hidden="true">
            {model.columns.map((column) => (
              <span key={column}>{column}</span>
            ))}
          </div>
          <div className="health-ledger">
            {model.rows.map((row) => (
              <details className="health-source-row" id={row.id} key={row.id}>
                <summary className="health-source-summary">
                  <span className="health-source-name">
                    <ChevronRight
                      aria-hidden="true"
                      className="disclosure-chevron"
                    />
                    <span>{row.name}</span>
                  </span>
                  <span className="health-source-meta">
                    <span className={`health-source-state state-${row.state}`}>
                      <StatusIconView name={row.icon} />
                      <span>{row.state_label}</span>
                    </span>
                    <span className="health-source-age">{row.age}</span>
                  </span>
                </summary>
                <div className="health-source-details">
                  <p>{row.impact}</p>
                  <p>
                    <strong>Next step:</strong> {row.next_step}
                  </p>
                  <details>
                    <DisclosureSummary>Source provenance</DisclosureSummary>
                    <dl className="health-provenance">
                      {row.provenance.map((item) => (
                        <div key={item.label}>
                          <dt>{item.label}</dt>
                          <dd>{item.value}</dd>
                        </div>
                      ))}
                    </dl>
                  </details>
                </div>
              </details>
            ))}
          </div>
        </>
      ) : (
        <p className="report-empty" role="status">
          <CircleHelp aria-hidden="true" />
          {model.empty_label}
        </p>
      )}
    </main>
  );
}
