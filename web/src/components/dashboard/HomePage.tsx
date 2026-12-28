import { ChevronRight } from 'lucide-react';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import { formatDate } from '@/lib/format';
import type { V1HomeViewModel } from '@/types';

export function HomePage({ home }: { readonly home: V1HomeViewModel }) {
  const { setup_summary: setup, needs_you_count: needsYou } = home;
  const primaryAction =
    setup.failed > 0
      ? {
          href: home.links.setup,
          label:
            setup.failed === 1
              ? 'Fix 1 setup item'
              : `Fix ${setup.failed} setup items`,
        }
      : needsYou > 0
        ? {
            href: home.links.needs_you,
            label:
              needsYou === 1
                ? 'Review 1 item that needs you'
                : `Review ${needsYou} items that need you`,
          }
        : null;

  return (
    <main className="page-content home-page" id="main">
      <div className="page-header-row">
        <h1 className="page-title">Home</h1>
        <span className="pipeline-pill" data-state={home.pipeline_status.state}>
          <StatusIconView
            name={
              home.pipeline_status.state === 'needs_setup'
                ? 'circle-alert'
                : 'circle-check'
            }
          />
          <span>{home.pipeline_status.label}</span>
        </span>
      </div>

      <div className="home-primary">
        {primaryAction ? (
          <a
            className="action-link action-link-primary"
            href={primaryAction.href}
          >
            {primaryAction.label}
            <ChevronRight aria-hidden="true" />
          </a>
        ) : (
          <p className="home-clear" role="status">
            <StatusIconView name="circle-check" />
            <span>Nothing needs you right now.</span>
          </p>
        )}
      </div>

      <section className="home-section" aria-labelledby="funnel-heading">
        <h2 className="section-title" id="funnel-heading">
          Pipeline
        </h2>
        <ul className="funnel-grid">
          {home.funnel.map((entry) => (
            <li key={entry.key} data-stage={entry.key}>
              <a href={entry.href}>
                <StatusIconView name={entry.icon} />
                <span className="funnel-count">{entry.count}</span>
                <span className="funnel-label">{entry.stage}</span>
              </a>
            </li>
          ))}
        </ul>
      </section>

      <section className="home-section" aria-label="Today">
        <ul className="home-stats">
          <HomeStat
            label="Recorded as sent today"
            value={home.today.recorded_sent_display}
            state={home.today.recorded_sent_state}
          />
          <HomeStat
            label="Daily goal"
            value={home.today.goal_display}
            state={home.today.goal_state}
          />
          <HomeStat
            label="Ready to send"
            value={home.today.ready_display}
            state={home.today.ready_state}
          />
        </ul>
      </section>

      <section className="home-section" aria-labelledby="activity-heading">
        <h2 className="section-title" id="activity-heading">
          What happened recently
        </h2>
        {home.recent_activity.length ? (
          <ol className="activity-list">
            {home.recent_activity.map((item) => (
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
            <span>No recent activity yet.</span>
          </p>
        )}
      </section>
    </main>
  );
}

function HomeStat({
  label,
  value,
  state,
}: {
  readonly label: string;
  readonly value: string;
  readonly state: string;
}) {
  return (
    <li className="home-stat" data-state={state}>
      <span className="home-stat-label">{label}</span>
      <strong className="home-stat-value">{value}</strong>
    </li>
  );
}
