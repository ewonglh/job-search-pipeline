import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  Select,
  SelectContent,
  SelectIcon,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { formatDate } from '@/lib/format';
import type {
  V1ApplicationRow,
  V1ApplicationsViewModel,
  V1BoardLane,
} from '@/types';

type ListOverrides = {
  readonly q?: string;
  readonly stage?: string;
  readonly view?: 'table' | 'board';
  readonly page?: number;
};

function listHref(
  model: V1ApplicationsViewModel,
  overrides: ListOverrides = {},
): string {
  const { filters } = model;
  const params = new URLSearchParams();
  const q = overrides.q ?? filters.q;
  const stage = overrides.stage ?? filters.stage;
  const view = overrides.view ?? model.view;
  const page = overrides.page ?? 1;
  if (q) params.set('q', q);
  if (stage && stage !== 'all') params.set('stage', stage);
  if (filters.company) params.set('company', filters.company);
  params.set('sort', filters.sort);
  params.set('dir', filters.dir);
  if (view !== 'table') params.set('view', view);
  if (page > 1) params.set('page', String(page));
  return `/jobs/applications/?${params.toString()}`;
}

export function ApplicationsPage({
  model,
}: {
  readonly model: V1ApplicationsViewModel;
}) {
  const filterFormRef = useRef<HTMLFormElement>(null);
  const stageInputRef = useRef<HTMLInputElement>(null);
  const stageItems = model.filters.stages.map(({ key, label }) => ({
    value: key,
    label,
  }));

  return (
    <main className="page-content applications-page" id="main">
      <h1 className="page-title">Applications</h1>
      <div className="applications-toolbar">
        <form
          className="applications-filters"
          method="get"
          action="/jobs/applications/"
          aria-label="Application filters"
          ref={filterFormRef}
        >
          <input
            type="search"
            name="q"
            maxLength={120}
            defaultValue={model.filters.q}
            aria-label="Search applications"
            placeholder="Search company or role"
          />
          <Select
            key={model.filters.stage}
            defaultValue={model.filters.stage}
            items={stageItems}
            onValueChange={(value) => {
              if (typeof value !== 'string') return;
              if (stageInputRef.current) stageInputRef.current.value = value;
              filterFormRef.current?.requestSubmit();
            }}
          >
            <SelectTrigger
              className="applications-stage-select"
              aria-label="Stage"
            >
              <SelectValue />
              <SelectIcon>
                <ChevronDown aria-hidden="true" />
              </SelectIcon>
            </SelectTrigger>
            <SelectContent>
              {model.filters.stages.map((option) => (
                <SelectItem
                  key={option.key}
                  className="stage-select-item"
                  value={option.key}
                  label={option.label}
                >
                  <SelectItemText className="min-w-0 flex-1 truncate">
                    {option.label}
                  </SelectItemText>
                  <span className="stage-select-count ml-auto shrink-0 text-muted-foreground tabular-nums">
                    {option.count}
                  </span>
                  <SelectItemIndicator className="stage-select-indicator ml-0">
                    <Check aria-hidden="true" />
                  </SelectItemIndicator>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <input
            ref={stageInputRef}
            type="hidden"
            name="stage"
            defaultValue={model.filters.stage}
          />
          <input type="hidden" name="sort" value={model.filters.sort} />
          <input type="hidden" name="dir" value={model.filters.dir} />
          {model.filters.view !== 'table' ? (
            <input type="hidden" name="view" value={model.filters.view} />
          ) : null}
          {model.filters.company ? (
            <input type="hidden" name="company" value={model.filters.company} />
          ) : null}
          <button className="sr-only" type="submit">
            Apply filters
          </button>
        </form>
        <nav className="application-view-toggle" aria-label="Application view">
          <a
            href={listHref(model, { view: 'table' })}
            aria-current={model.view === 'table' ? 'page' : undefined}
          >
            Table
          </a>
          <a
            href={listHref(model, { view: 'board' })}
            aria-current={model.view === 'board' ? 'page' : undefined}
          >
            Board
          </a>
        </nav>
      </div>

      <div className="application-count-line">
        <p role="status">
          {model.total === 1 ? '1 application' : `${model.total} applications`}
        </p>
      </div>

      {model.total === 0 ? (
        <p className="applications-empty" role="status">
          <StatusIconView name="circle-help" />
          <span>No applications match these filters.</span>
        </p>
      ) : model.view === 'table' ? (
        <>
          <ApplicationTable rows={model.rows} />
          <Pagination model={model} />
        </>
      ) : (
        <Board lanes={model.board_lanes} />
      )}
    </main>
  );
}

function ApplicationTable({
  rows,
}: {
  readonly rows: readonly V1ApplicationRow[];
}) {
  return (
    <>
      <div className="applications-table-wrap">
        <table className="applications-table">
          <caption className="sr-only">Applications</caption>
          <thead>
            <tr>
              <th scope="col">Company</th>
              <th scope="col">Role</th>
              <th scope="col">Stage</th>
              <th scope="col">Next step</th>
              <th scope="col">Last update</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <ApplicationTableRow
                key={row.key ?? row.company + row.role}
                row={row}
              />
            ))}
          </tbody>
        </table>
      </div>
      <ul className="applications-phone-list" aria-label="Applications">
        {rows.map((row) => (
          <PhoneApplicationRow
            key={row.key ?? row.company + row.role}
            row={row}
          />
        ))}
      </ul>
    </>
  );
}

function ApplicationTableRow({ row }: { readonly row: V1ApplicationRow }) {
  return (
    <tr>
      <td className="application-company-cell">
        {row.href ? <a href={row.href}>{row.company}</a> : row.company}
      </td>
      <td className="application-role-cell">{row.role}</td>
      <td>
        <StageBadge row={row} />
      </td>
      <td>
        <NextStep row={row} />
      </td>
      <td>
        <LastUpdate row={row} />
      </td>
    </tr>
  );
}

function PhoneApplicationRow({ row }: { readonly row: V1ApplicationRow }) {
  const content = (
    <>
      <span className="phone-application-identity">
        <strong>{row.company}</strong>
        <span>{row.role}</span>
      </span>
      <span className="phone-application-meta">
        <StageBadge row={row} />
        <NextStep row={row} />
        <LastUpdate row={row} phone />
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
        <div className="phone-application-row">{content}</div>
      )}
    </li>
  );
}

function StageBadge({ row }: { readonly row: V1ApplicationRow }) {
  return (
    <span className="stage-badge">
      <StatusIconView name={row.stage_icon} />
      <span>{row.stage_label}</span>
    </span>
  );
}

function NextStep({ row }: { readonly row: V1ApplicationRow }) {
  return (
    <span className="application-next-step">
      {row.needs_you ? <span className="needs-badge">Needs you</span> : null}
      <span>{row.next_step}</span>
    </span>
  );
}

function LastUpdate({
  row,
  phone = false,
}: {
  readonly row: V1ApplicationRow;
  readonly phone?: boolean;
}) {
  if (!row.last_update) {
    return (
      <span className={phone ? 'phone-recorded-date' : undefined}>
        Not recorded
      </span>
    );
  }
  return (
    <time
      className={phone ? 'phone-recorded-date' : undefined}
      dateTime={row.last_update}
    >
      {formatDate(row.last_update, 'Not recorded')}
    </time>
  );
}

function Board({ lanes }: { readonly lanes: readonly V1BoardLane[] }) {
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

  return (
    <>
      <div className="applications-board-heading">
        <p>{lanes.length} stages</p>
        <div
          className="applications-board-controls"
          role="group"
          aria-label="Application stage navigation"
          hidden={!overflow.left && !overflow.right}
        >
          <button
            type="button"
            aria-label="Previous stage"
            disabled={!overflow.left}
            onClick={() => scrollOneLane(-1)}
          >
            <ChevronLeft aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="Next stage"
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
          aria-label="Application stages"
          tabIndex={0}
        >
          <div className="applications-board">
            {lanes.map((lane) => (
              <section
                className={
                  lane.rows.length
                    ? 'applications-lane'
                    : 'applications-lane applications-lane-empty'
                }
                key={lane.key}
                aria-label={`${lane.label}: ${lane.count}`}
              >
                <h2>
                  <StatusIconView name={lane.icon} className="lane-icon" />
                  <span className="lane-name">{lane.label}</span>
                  <span className="lane-count">{lane.count}</span>
                </h2>
                {lane.rows.length ? (
                  <ul className="lane-cards">
                    {lane.rows.map((row) => (
                      <li key={row.key ?? row.company + row.role}>
                        {row.href ? (
                          <a href={row.href}>
                            <strong>{row.company}</strong>
                            <span>{row.role}</span>
                            {row.needs_you ? (
                              <span className="needs-badge">Needs you</span>
                            ) : null}
                          </a>
                        ) : (
                          <div>
                            <strong>{row.company}</strong>
                            <span>{row.role}</span>
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </section>
            ))}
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

function Pagination({ model }: { readonly model: V1ApplicationsViewModel }) {
  const previous = model.page > 1 ? model.page - 1 : null;
  const next = model.page < model.pages ? model.page + 1 : null;
  return (
    <nav className="application-pagination" aria-label="Application pages">
      {previous ? (
        <a href={listHref(model, { page: previous })}>
          <ChevronLeft aria-hidden="true" />
          <span>Previous</span>
        </a>
      ) : (
        <span aria-disabled="true">
          <ChevronLeft aria-hidden="true" />
          <span>Previous</span>
        </span>
      )}
      <span className="application-page-label">
        Page {model.page} of {model.pages}
      </span>
      {next ? (
        <a href={listHref(model, { page: next })}>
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
