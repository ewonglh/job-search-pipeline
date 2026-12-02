import { useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Calendar,
  ChevronLeft,
  ChevronDown,
  ChevronRight,
  ArrowUpDown,
  Check,
} from 'lucide-react';
import { InfoPopover } from '@/components/InfoPopover';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectGroupLabel,
  SelectIcon,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type {
  ApplicationLane,
  ApplicationListRow,
  ApplicationListViewModel,
  ApplicationStageFilterOption,
  StatusIcon,
} from '@/types';

export function ApplicationsPage({
  model,
}: {
  readonly model: ApplicationListViewModel;
}) {
  const filterFormRef = useRef<HTMLFormElement>(null);
  const stageInputRef = useRef<HTMLInputElement>(null);
  const stageItems = [
    model.filters.all_stages,
    ...model.filters.stage_groups.flatMap((group) => group.options),
  ].map(({ value, label }) => ({ value, label }));

  return (
    <main className="page-content applications-page" id="main">
      <h1 className="page-title">{model.title}</h1>
      <div className="applications-toolbar">
        <form
          className="applications-filters"
          method="get"
          action={model.filters.action}
          aria-label="Application filters"
          ref={filterFormRef}
        >
          <input
            type="search"
            name="q"
            maxLength={120}
            defaultValue={model.filters.search_value}
            aria-label={model.filters.search_label}
            placeholder={model.filters.search_label}
          />
          <Select
            key={model.filters.stage_value}
            defaultValue={model.filters.stage_value}
            items={stageItems}
            onValueChange={(value) => {
              if (typeof value !== 'string') return;
              if (stageInputRef.current) stageInputRef.current.value = value;
              filterFormRef.current?.requestSubmit();
            }}
          >
            <SelectTrigger
              className="applications-stage-select"
              aria-label={model.filters.stage_label}
            >
              <SelectValue />
              <SelectIcon>
                <ChevronDown aria-hidden="true" />
              </SelectIcon>
            </SelectTrigger>
            <SelectContent>
              <StageSelectItem option={model.filters.all_stages} />
              {model.filters.stage_groups.map((group) => (
                <SelectGroup key={group.label}>
                  <SelectGroupLabel>{group.label}</SelectGroupLabel>
                  {group.options.map((option) => (
                    <StageSelectItem key={option.value} option={option} />
                  ))}
                </SelectGroup>
              ))}
            </SelectContent>
          </Select>
          <input
            ref={stageInputRef}
            type="hidden"
            name="stage"
            defaultValue={model.filters.stage_value}
          />
          <input type="hidden" name="view" value={model.view} />
          {model.filters.hidden.map((field) => (
            <input
              key={field.name}
              type="hidden"
              name={field.name}
              value={field.value}
            />
          ))}
          <button className="sr-only" type="submit">
            Apply filters
          </button>
        </form>
        <nav
          className="application-view-toggle"
          aria-label={model.filters.view_label}
        >
          <a
            href={model.filters.table_href}
            aria-current={model.view === 'table' ? 'page' : undefined}
          >
            Table
          </a>
          <a
            href={model.filters.board_href}
            aria-current={model.view === 'board' ? 'page' : undefined}
          >
            Board
          </a>
        </nav>
      </div>

      <div className="application-count-line">
        <p role="status">{model.count_label}</p>
        {model.population_note ? (
          <InfoPopover
            title="Application counts"
            ariaLabel="Information about application counts"
          >
            {model.population_note}
          </InfoPopover>
        ) : null}
      </div>

      {model.total === 0 ? (
        <EmptyState label={model.empty_label} icon={model.empty_icon} />
      ) : model.view === 'table' ? (
        <>
          <ApplicationTable model={model} />
          <Pagination model={model} />
        </>
      ) : (
        <Board
          lanes={model.board_lanes}
          stageCountLabel={model.board_stage_count_label}
          navigationLabel={model.board_navigation_label}
          regionLabel={model.board_region_label}
          previousLabel={model.board_previous_label}
          nextLabel={model.board_next_label}
        />
      )}
    </main>
  );
}

function StageSelectItem({
  option,
}: {
  readonly option: ApplicationStageFilterOption;
}) {
  return (
    <SelectItem
      className="stage-select-item"
      value={option.value}
      label={option.label}
    >
      <StatusIconView name={option.icon} className="stage-select-icon" />
      <SelectItemText className="min-w-0 flex-1 truncate">
        {option.label}
      </SelectItemText>
      <span className="stage-select-count ml-auto shrink-0 tabular-nums text-muted-foreground">
        {option.count === null ? 'Unavailable' : option.count}
      </span>
      <SelectItemIndicator className="stage-select-indicator ml-0">
        <Check aria-hidden="true" />
      </SelectItemIndicator>
    </SelectItem>
  );
}

function ApplicationTable({
  model,
}: {
  readonly model: ApplicationListViewModel;
}) {
  const { filters } = model;
  return (
    <>
      <div className="applications-table-wrap">
        <table className="applications-table">
          <caption className="sr-only">Applications</caption>
          <thead>
            <tr>
              <th
                scope="col"
                aria-sort={filters.company_sort_aria ?? undefined}
              >
                <a
                  href={filters.company_sort_href}
                  aria-label={filters.company_sort_aria_label}
                >
                  Company
                  <SortIndicator value={filters.company_sort_indicator} />
                </a>
              </th>
              <th scope="col" aria-sort={filters.role_sort_aria ?? undefined}>
                <a
                  href={filters.role_sort_href}
                  aria-label={filters.role_sort_aria_label}
                >
                  Role
                  <SortIndicator value={filters.role_sort_indicator} />
                </a>
              </th>
              <th scope="col">Stage</th>
              <th scope="col">Source</th>
              <th scope="col">
                <span className="recorded-column-heading">
                  <span>{model.recorded_date_column_label}</span>
                  <InfoPopover
                    title={model.recorded_date_column_label}
                    ariaLabel={model.recorded_date_column_info_aria_label}
                  >
                    {model.recorded_date_column_info}
                  </InfoPopover>
                </span>
              </th>
            </tr>
          </thead>
          <tbody>
            {model.rows.map((row) => (
              <ApplicationTableRow
                key={row.application_key ?? row.company + row.role}
                row={row}
              />
            ))}
          </tbody>
        </table>
      </div>
      <ul className="applications-phone-list" aria-label="Applications">
        {model.rows.map((row) => (
          <PhoneApplicationRow
            key={row.application_key ?? row.company + row.role}
            row={row}
          />
        ))}
      </ul>
    </>
  );
}

function ApplicationTableRow({ row }: { readonly row: ApplicationListRow }) {
  return (
    <tr>
      <td className="application-company-cell">
        {row.href ? <a href={row.href}>{row.company}</a> : row.company}
      </td>
      <td className="application-role-cell">{row.role}</td>
      <td>
        <StageBadge label={row.status} icon={row.status_icon} />
      </td>
      <td>{row.source}</td>
      <td>
        <RecordedDate row={row} />
      </td>
    </tr>
  );
}

function PhoneApplicationRow({ row }: { readonly row: ApplicationListRow }) {
  const content = (
    <>
      <span className="phone-application-identity">
        <strong>{row.company}</strong>
        <span>{row.role}</span>
      </span>
      <span className="phone-application-meta">
        <StageBadge label={row.status} icon={row.status_icon} />
        <RecordedDate row={row} phone />
      </span>
      {row.href ? <ChevronRight aria-hidden="true" /> : null}
    </>
  );
  return (
    <li>
      {row.href ? (
        <a className="phone-application-row" href={row.href}>
          {content}
        </a>
      ) : (
        <div className="phone-application-row" data-unmatched="true">
          {content}
        </div>
      )}
    </li>
  );
}

function RecordedDate({
  row,
  phone = false,
}: {
  readonly row: ApplicationListRow;
  readonly phone?: boolean;
}) {
  const date = row.applied_date;
  if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date))
    return phone ? (
      <span
        className="phone-recorded-date"
        role="group"
        aria-label={row.recorded_aria_label}
      >
        <Calendar aria-hidden="true" />
        <span>{row.recorded_label}</span>
      </span>
    ) : (
      <>{row.recorded_label}</>
    );
  const parsed = new Date(`${date}T00:00:00.000Z`);
  if (
    !Number.isFinite(parsed.getTime()) ||
    parsed.toISOString().slice(0, 10) !== date
  )
    return <>{row.recorded_label}</>;
  return (
    <time
      className={phone ? 'phone-recorded-date' : undefined}
      dateTime={date}
      aria-label={phone ? row.recorded_aria_label : undefined}
    >
      {phone ? <Calendar aria-hidden="true" /> : null}
      <span>{row.recorded_label}</span>
    </time>
  );
}

function StageBadge({
  label,
  icon,
}: {
  readonly label: string;
  readonly icon: StatusIcon;
}) {
  return (
    <span className="stage-badge">
      <StatusIconView name={icon} />
      <span>{label}</span>
    </span>
  );
}

function SortIndicator({ value }: { readonly value: string | null }) {
  if (value === 'asc') return <ArrowUp aria-hidden="true" />;
  if (value === 'desc') return <ArrowDown aria-hidden="true" />;
  return <ArrowUpDown aria-hidden="true" />;
}

function Board({
  lanes,
  stageCountLabel,
  navigationLabel,
  regionLabel,
  previousLabel,
  nextLabel,
}: {
  readonly lanes: readonly ApplicationLane[];
  readonly stageCountLabel: string;
  readonly navigationLabel: string;
  readonly regionLabel: string;
  readonly previousLabel: string;
  readonly nextLabel: string;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState({ left: false, right: false });

  useEffect(() => {
    const viewport = scrollRef.current;
    if (!viewport) return;
    const updateOverflow = () => {
      const maxScroll = Math.max(
        0,
        viewport.scrollWidth - viewport.clientWidth,
      );
      setOverflow({
        left: viewport.scrollLeft > 1,
        right: viewport.scrollLeft < maxScroll - 1,
      });
    };
    const observer =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(updateOverflow);
    observer?.observe(viewport);
    if (viewport.firstElementChild instanceof HTMLElement)
      observer?.observe(viewport.firstElementChild);
    viewport.addEventListener('scroll', updateOverflow, { passive: true });
    window.addEventListener('resize', updateOverflow, { passive: true });
    updateOverflow();
    return () => {
      observer?.disconnect();
      viewport.removeEventListener('scroll', updateOverflow);
      window.removeEventListener('resize', updateOverflow);
    };
  }, [lanes]);

  const scrollOneLane = (direction: -1 | 1) => {
    const viewport = scrollRef.current;
    const board = viewport?.querySelector<HTMLElement>('.applications-board');
    const firstLane = board?.querySelector<HTMLElement>('.applications-lane');
    if (!viewport || !board || !firstLane) return;
    const styles = window.getComputedStyle(board);
    const gap = Number.parseFloat(styles.columnGap || styles.gap || '0') || 0;
    viewport.scrollBy({
      left: direction * (firstLane.getBoundingClientRect().width + gap),
      behavior: 'smooth',
    });
  };

  const renderLane = (lane: ApplicationLane) => (
    <section
      className={
        lane.rows.length
          ? 'applications-lane'
          : 'applications-lane applications-lane-empty'
      }
      key={lane.stage}
      aria-label={lane.aria_label}
    >
      <h2>
        <StatusIconView name={lane.icon} className="lane-icon" />
        <span className="lane-name">{lane.stage}</span>
        <span className="lane-count">{lane.count}</span>
      </h2>
      {lane.rows.length ? (
        <ul className="lane-cards">
          {lane.rows.map((row) => (
            <li key={row.application_key ?? row.company + row.role}>
              {row.href ? (
                <a href={row.href}>
                  <strong>{row.company}</strong>
                  <span>{row.role}</span>
                </a>
              ) : (
                <div data-unmatched="true">
                  <strong>{row.company}</strong>
                  <span>{row.role}</span>
                </div>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {lane.load_more_href ? (
        <a className="lane-load-more" href={lane.load_more_href}>
          Load 10 more ({lane.remaining} remaining)
        </a>
      ) : null}
    </section>
  );

  return (
    <>
      <div className="applications-board-heading">
        <p>{stageCountLabel}</p>
        <div
          className="applications-board-controls"
          role="group"
          aria-label={navigationLabel}
          hidden={!overflow.left && !overflow.right}
        >
          <button
            type="button"
            aria-label={previousLabel}
            disabled={!overflow.left}
            onClick={() => scrollOneLane(-1)}
          >
            <ChevronLeft aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label={nextLabel}
            disabled={!overflow.right}
            onClick={() => scrollOneLane(1)}
          >
            <ChevronRight aria-hidden="true" />
          </button>
        </div>
      </div>
      <div
        className="applications-board-frame"
        data-overflow-left={String(overflow.left)}
        data-overflow-right={String(overflow.right)}
      >
        <div
          ref={scrollRef}
          className="applications-board-scroll"
          role="region"
          aria-label={regionLabel}
          tabIndex={0}
        >
          <div className="applications-board">
            {groupEmptyLanes(lanes).map((group) =>
              group.length > 1 ? (
                <div
                  className="applications-lane-stack"
                  key={group.map((lane) => lane.stage).join('|')}
                >
                  {group.map(renderLane)}
                </div>
              ) : (
                group.map(renderLane)
              ),
            )}
          </div>
        </div>
        <span
          className="applications-board-fade applications-board-fade-left"
          aria-hidden="true"
        />
        <span
          className="applications-board-fade applications-board-fade-right"
          aria-hidden="true"
        />
      </div>
    </>
  );
}

function EmptyState({
  label,
  icon,
}: {
  readonly label: string;
  readonly icon: StatusIcon;
}) {
  return (
    <p className="applications-empty" role="status">
      <StatusIconView name={icon} />
      <span>{label}</span>
    </p>
  );
}

function Pagination({ model }: { readonly model: ApplicationListViewModel }) {
  return (
    <nav className="application-pagination" aria-label="Application pages">
      {model.pagination.previous_href ? (
        <a href={model.pagination.previous_href}>
          <ChevronLeft aria-hidden="true" />
          <span>Previous</span>
        </a>
      ) : (
        <span aria-disabled="true">
          <ChevronLeft aria-hidden="true" />
          <span>Previous</span>
        </span>
      )}
      <span className="application-page-label">{model.pagination.label}</span>
      {model.pagination.next_href ? (
        <a href={model.pagination.next_href}>
          <span>Next</span>
          <ChevronRight aria-hidden="true" />
        </a>
      ) : (
        <span aria-disabled="true">
          <span>Next</span>
          <ChevronRight aria-hidden="true" />
        </span>
      )}
    </nav>
  );
}

/** Runs of consecutive empty stages share one column, keeping stage order. */
function groupEmptyLanes(
  lanes: readonly ApplicationLane[],
): ApplicationLane[][] {
  const groups: ApplicationLane[][] = [];
  for (const lane of lanes) {
    const previous = groups.at(-1);
    if (!lane.rows.length && previous?.every((item) => !item.rows.length)) {
      previous.push(lane);
    } else {
      groups.push([lane]);
    }
  }
  return groups;
}
