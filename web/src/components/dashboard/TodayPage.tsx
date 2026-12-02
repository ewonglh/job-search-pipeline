import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { TodayStat } from '@/components/dashboard/TodayStat';
import { InfoPopover } from '@/components/InfoPopover';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import type { ApplicationTask, TaskStatus, TodayViewModel } from '@/types';

export function TodayPage({ today }: { readonly today: TodayViewModel }) {
  const [showMore, setShowMore] = useState(false);
  const tasks = showMore
    ? [...today.tasks.initial, ...today.tasks.more]
    : today.tasks.initial;

  return (
    <main className="page-content" id="main">
      <h1 className="page-title">{today.title}</h1>

      <section className="task-section" aria-labelledby="task-heading">
        <h2 className="section-title" id="task-heading">
          {today.tasks.heading}
        </h2>
        {today.tasks.has_items ? (
          <ol className="task-list">
            {tasks.map((task) => (
              <TaskRow key={task.href} task={task} />
            ))}
          </ol>
        ) : (
          <p className="empty-task-text">{today.tasks.empty_text}</p>
        )}
        {today.tasks.more_label ? (
          <button
            className="show-more"
            type="button"
            aria-expanded={showMore}
            onClick={() => setShowMore((value) => !value)}
          >
            {showMore ? today.tasks.less_label : today.tasks.more_label}
          </button>
        ) : null}
        {today.tasks.unmatched ? (
          <UnmatchedTaskRow task={today.tasks.unmatched} />
        ) : null}
      </section>

      <section className="stats-section" aria-label="Daily summary">
        <TodayStat stat={today.stats.submitted_today} />
        <TodayStat stat={today.stats.daily_goal} />
        <TodayStat stat={today.stats.queue} />
      </section>

      {today.recent.has_rows ? (
        <section className="recent-section" aria-labelledby="recent-heading">
          <div className="recent-heading-group">
            <h2 className="section-title" id="recent-heading">
              {today.recent.heading}
            </h2>
            <InfoPopover
              title={today.recent.heading}
              ariaLabel={today.recent.info_aria_label}
            >
              {today.recent.info}
            </InfoPopover>
          </div>
          <ol className="recent-list">
            {today.recent.rows.map((row) => (
              <li key={row.href}>
                <div className="recent-identity">
                  <a href={row.react_href} aria-label={row.link_label}>
                    {row.company}
                  </a>
                  <span>{row.role}</span>
                </div>
                <time>{row.display_date}</time>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </main>
  );
}

function UnmatchedTaskRow({
  task,
}: {
  readonly task: NonNullable<TodayViewModel['tasks']['unmatched']>;
}) {
  return (
    <div className="unmatched-task" data-state={task.state}>
      <StatusIconView name={task.icon} />
      <span>{task.label}</span>
      <a href={task.href}>
        {task.link_label}
        <ChevronRight aria-hidden="true" />
      </a>
    </div>
  );
}

function TaskRow({ task }: { readonly task: ApplicationTask }) {
  return (
    <li className="task-row">
      <div className="task-identity">
        <strong>{task.company}</strong>
        <span>{task.role}</span>
      </div>
      <ul className="task-statuses">
        {task.statuses.map((status) => (
          <TaskStatus key={`${status.state}-${status.label}`} status={status} />
        ))}
      </ul>
      <a className="task-link" href={task.href} aria-label={task.link_label}>
        <span className="task-link-label">{task.link_label}</span>
        <ChevronRight aria-hidden="true" />
      </a>
    </li>
  );
}

function TaskStatus({ status }: { readonly status: TaskStatus }) {
  return (
    <li data-state={status.state}>
      <StatusIconView name={status.icon} />
      <span>{status.label}</span>
    </li>
  );
}
