import { CircleHelp, CircleSlash, Clock } from 'lucide-react';
import { InfoPopover } from '@/components/InfoPopover';
import type { StatModel } from '@/types';

export function TodayStat({ stat }: { readonly stat: StatModel }) {
  const ValueStateIcon =
    stat.value_state === 'stale'
      ? Clock
      : stat.value_state === 'unavailable'
        ? CircleSlash
        : stat.value_state === 'unknown' || stat.value_state === 'partial'
          ? CircleHelp
          : null;

  return (
    <article className="today-stat" data-state={stat.state}>
      <div className="today-stat-main">
        <div className="today-stat-heading">
          <h2>{stat.label}</h2>
          <InfoPopover title={stat.label} ariaLabel={stat.info_aria_label}>
            {stat.info}
          </InfoPopover>
        </div>
        <div className="today-stat-values">
          <p
            className="today-stat-value"
            data-value-state={stat.value_state}
          >
            {ValueStateIcon ? <ValueStateIcon aria-hidden="true" /> : null}
            <span>{stat.display}</span>
          </p>
          {stat.state_label ? (
            <p className="today-stat-state" data-state={stat.state}>
              {stat.state_label}
            </p>
          ) : null}
        </div>
      </div>
      {stat.note ? <p className="today-stat-note">{stat.note}</p> : null}
    </article>
  );
}
