import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApplicationDetailPage } from '@/components/dashboard/ApplicationDetailPage';
import { ApplicationsPage } from '@/components/dashboard/ApplicationsPage';
import type {
  ApplicationDetailViewModel,
  ApplicationListRow,
  ApplicationListViewModel,
} from '@/types';

const applicationKey = 'a'.repeat(64);

const linkedRow: ApplicationListRow = {
  company: 'Example Systems',
  role: 'Research Engineer',
  status: 'Applied',
  status_icon: 'check',
  source: 'Company site',
  applied_date: '2026-11-23',
  recorded_label: '23 Nov 2026',
  recorded_aria_label: 'Recorded 23 Nov 2026',
  application_key: applicationKey,
  href: `/jobs/applications/${applicationKey}?from=%2Fjobs%2Fnext%2Fapplications%2F%3Fq%3DExample`,
};

const unmatchedRow: ApplicationListRow = {
  company: 'Loose attempt',
  role: 'Role unknown',
  status: 'Unknown / unmatched',
  status_icon: 'circle-help',
  source: 'Queue',
  applied_date: null,
  recorded_label: 'Date not recorded',
  recorded_aria_label: 'Recorded date not recorded',
  application_key: null,
  href: null,
};

function listModel(): ApplicationListViewModel {
  return {
    title: 'Applications',
    rows: [linkedRow, unmatchedRow],
    total: 269,
    count_label: '269 applications',
    population_note:
      'Rows include 261 tracker records and 8 unmatched queue attempts. Analytics status groups count 260 unique tracked records.',
    selection_note: null,
    view: 'table',
    query: {
      q: 'Example',
      stage: 'Applied',
      sort: 'company',
      dir: 'asc',
      page: 2,
      view: 'table',
    },
    filters: {
      action: '/jobs/applications/',
      search_label: 'Search',
      search_value: 'Example',
      stage_label: 'Stage',
      stage_value: 'Applied',
      all_stages: {
        value: 'all',
        label: 'All stages',
        icon: 'circle-dashed',
        count: 2,
      },
      stage_groups: [
        {
          label: 'Hiring status',
          options: [
            {
              value: 'Applied',
              label: 'Applied',
              icon: 'circle-check',
              count: 1,
            },
          ],
        },
        {
          label: 'Preparation and automation',
          options: [
            {
              value: 'Failed',
              label: 'Failed',
              icon: 'triangle-alert',
              count: 0,
            },
          ],
        },
        {
          label: 'Unresolved',
          options: [
            {
              value: 'Outcome unverified',
              label: 'Outcome unverified',
              icon: 'circle-help',
              count: 0,
            },
            {
              value: 'unmatched_queue_attempts',
              label: 'Unmatched queue attempts',
              icon: 'circle-dashed',
              count: 1,
            },
          ],
        },
      ],
      view_label: 'Application view',
      table_href:
        '/jobs/applications/?q=Example&stage=Applied&sort=company&dir=asc&page=1&view=table',
      board_href:
        '/jobs/applications/?q=Example&stage=Applied&sort=company&dir=asc&page=1&view=board',
      sort: 'company',
      direction: 'asc',
      company_sort_href:
        '/jobs/applications/?q=Example&stage=Applied&sort=company&dir=desc&page=1&view=table',
      role_sort_href:
        '/jobs/applications/?q=Example&stage=Applied&sort=role&dir=asc&page=1&view=table',
      company_sort_aria_label:
        'Company, sorted ascending. Activate to sort descending.',
      role_sort_aria_label: 'Sort by role ascending',
      company_sort_aria: 'ascending',
      role_sort_aria: null,
      company_sort_indicator: 'asc',
      role_sort_indicator: null,
      hidden: [
        { name: 'sort', value: 'company' },
        { name: 'dir', value: 'asc' },
      ],
    },
    pagination: {
      page: 2,
      pages: 11,
      label: 'Page 2 of 11',
      previous_href: '/jobs/applications/?page=1',
      next_href: '/jobs/applications/?page=3',
    },
    board_lanes: [
      {
        stage: 'Applied',
        icon: 'circle-check',
        aria_label: 'Applied: 1 tracked application record',
        rows: [linkedRow],
        count: 1,
        load_more_href: null,
        remaining: 0,
      },
    ],
    board_total: 1,
    board_stage_count_label: '13 stages',
    board_navigation_label: 'Application stage navigation',
    board_region_label: 'Application stages',
    board_previous_label: 'Previous stage',
    board_next_label: 'Next stage',
    recorded_date_column_label: 'Recorded',
    recorded_date_column_info:
      'Dates are recorded application dates, not confirmed submissions.',
    recorded_date_column_info_aria_label:
      'Information about recorded application dates',
    empty_label: 'No applications match these filters.',
    empty_icon: 'circle-help',
  };
}

function detailModel(): ApplicationDetailViewModel {
  return {
    company: 'Example Systems',
    role: 'Research Engineer',
    status: 'Outcome unverified',
    status_meaning:
      'A recorded queue attempt does not confirm what happened after submission.',
    status_icon: 'circle-help',
    status_info_aria_label: 'Information about Outcome unverified status',
    stage_code: 'applied',
    applied_date: '2026-11-23',
    stage_since: null,
    source: 'Company site',
    source_code: 'company_site',
    link: null,
    pr: null,
    timeline: ['Current hiring stage: Applied · stage date unknown'],
    next_check: 'Check the recorded queue evidence.',
    next_check_info:
      "Use the queue's reconcile step to update the recorded outcome after checking.",
    next_check_info_aria_label: 'Information about the next check',
    needs_outcome_check: true,
    needs_queue_evidence_link: true,
    attempt_details: [
      { status: 'outcome_unknown', attempt_state: '', blocker_code: '' },
    ],
    event_details: [],
    provenance: 'Tracked application record · source Company site',
    title: 'Example Systems',
    back_href:
      '/jobs/applications/?q=Example&stage=Applied&sort=company&dir=asc&page=3&view=table',
  };
}

describe('Applications page', () => {
  it('round-trips filters through a real GET form and view links', () => {
    render(<ApplicationsPage model={listModel()} />);
    const form = screen.getByRole('form', { name: 'Application filters' });
    expect(form).toHaveAttribute('method', 'get');
    expect(form).toHaveAttribute('action', '/jobs/applications/');
    const values = new FormData(form as HTMLFormElement);
    expect(values.get('q')).toBe('Example');
    expect(values.get('stage')).toBe('Applied');
    expect(values.get('sort')).toBe('company');
    expect(values.get('dir')).toBe('asc');
    const boardUrl = new URL(
      screen.getByRole('link', { name: 'Board' }).getAttribute('href')!,
      'https://local.test',
    );
    expect(boardUrl.searchParams.get('q')).toBe('Example');
    expect(boardUrl.searchParams.get('stage')).toBe('Applied');
    expect(boardUrl.searchParams.get('sort')).toBe('company');
    expect(boardUrl.searchParams.get('view')).toBe('board');
  });

  it('renders the server-provided stage groups and visible zero counts', async () => {
    const user = userEvent.setup();
    render(<ApplicationsPage model={listModel()} />);
    await user.click(screen.getByRole('combobox', { name: 'Stage' }));
    expect(screen.getByText('Hiring status')).toBeInTheDocument();
    expect(screen.getByText('Preparation and automation')).toBeInTheDocument();
    expect(screen.getByText('Unresolved')).toBeInTheDocument();
    const failed = await screen.findByRole('option', { name: /Failed\s*0/ });
    expect(failed).toBeInTheDocument();
    expect(failed.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(screen.queryByRole('listbox')).not.toBeInTheDocument(),
    );
  });

  it('selecting a stage submits the current GET filters and resets the page', async () => {
    const user = userEvent.setup();
    render(<ApplicationsPage model={listModel()} />);
    const form = screen.getByRole('form', {
      name: 'Application filters',
    }) as HTMLFormElement;
    const submit = vi.fn((event: Event) => event.preventDefault());
    form.addEventListener('submit', submit);
    const requestSubmit = vi.spyOn(form, 'requestSubmit');
    await user.click(screen.getByRole('combobox', { name: 'Stage' }));
    await user.click(await screen.findByRole('option', { name: /Failed\s*0/ }));
    expect(requestSubmit).toHaveBeenCalledOnce();
    expect(submit).toHaveBeenCalledOnce();

    const params = new URLSearchParams();
    for (const [name, value] of new FormData(form).entries()) {
      params.append(name, String(value));
    }
    const submitted = new URL(form.action, 'http://example.test');
    submitted.search = params.toString();
    expect(submitted.pathname).toBe('/jobs/applications/');
    expect(submitted.searchParams.get('q')).toBe('Example');
    expect(submitted.searchParams.get('stage')).toBe('Failed');
    expect(submitted.searchParams.get('view')).toBe('table');
    expect(submitted.searchParams.get('sort')).toBe('company');
    expect(submitted.searchParams.get('dir')).toBe('asc');
    expect(submitted.searchParams.has('page')).toBe(false);
  });

  it('exposes the active sort direction through aria-sort and an indicator', () => {
    render(<ApplicationsPage model={listModel()} />);
    const company = screen.getByRole('columnheader', { name: /Company/ });
    expect(company).toHaveAttribute('aria-sort', 'ascending');
    expect(
      within(company).getByLabelText(
        'Company, sorted ascending. Activate to sort descending.',
      ),
    ).toBeInTheDocument();
    expect(
      within(company).getByRole('link').querySelector('svg'),
    ).toHaveAttribute('aria-hidden', 'true');
    expect(document.querySelectorAll('th').item(1)).not.toHaveAttribute(
      'aria-sort',
    );
  });

  it('renders a desktop table and full-width phone rows', () => {
    render(<ApplicationsPage model={listModel()} />);
    expect(
      screen.getByRole('table', { name: 'Applications' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('list', { name: 'Applications' }),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Example Systems')).toHaveLength(2);
    const dates = document.querySelectorAll('time[datetime="2026-11-23"]');
    expect(dates).toHaveLength(2);
    for (const date of dates) expect(date).toHaveTextContent('23 Nov 2026');
    expect(screen.getByLabelText('Recorded 23 Nov 2026')).toHaveClass(
      'phone-recorded-date',
    );
  });

  it('labels the application date as recorded and explains its meaning', async () => {
    const user = userEvent.setup();
    const { container } = render(<ApplicationsPage model={listModel()} />);
    const dateHeader = screen.getByRole('columnheader', { name: /Recorded/ });
    expect(
      within(dateHeader).getByRole('button', {
        name: 'Information about recorded application dates',
      }),
    ).toBeInTheDocument();
    expect(container.querySelector('th')?.textContent).not.toContain(
      'Submitted',
    );
    await user.click(
      within(dateHeader).getByRole('button', {
        name: 'Information about recorded application dates',
      }),
    );
    expect(
      await screen.findByText(
        'Dates are recorded application dates, not confirmed submissions.',
      ),
    ).toBeInTheDocument();
  });

  it('renders board lanes with counts and keeps unmatched cards static', () => {
    const model = {
      ...listModel(),
      view: 'board' as const,
      count_label: '2 tracked application records',
      board_total: 2,
      board_lanes: [
        {
          stage: 'Applied',
          icon: 'circle-check' as const,
          aria_label: 'Applied: 2 tracked application records',
          rows: [linkedRow, unmatchedRow],
          count: 2,
          load_more_href: null,
          remaining: 0,
        },
        {
          stage: 'Callback',
          icon: 'phone' as const,
          aria_label: 'Callback: 0 tracked application records',
          rows: [],
          count: 0,
          load_more_href: null,
          remaining: 0,
        },
      ],
    };
    render(<ApplicationsPage model={model} />);
    const lane = screen.getByRole('region', {
      name: 'Applied: 2 tracked application records',
    });
    expect(within(lane).getByText('Example Systems')).toBeInTheDocument();
    expect(within(lane).getByText('Research Engineer')).toBeInTheDocument();
    expect(screen.getByText('13 stages')).toBeInTheDocument();
    expect(screen.getByText('0')).toBeInTheDocument();
    expect(screen.queryByText('None in this stage')).not.toBeInTheDocument();
    expect(
      within(lane).getByText('Loose attempt').closest('li')?.querySelector('a'),
    ).toBeNull();
  });

  it('shows compact zero lanes with their label and status icon', () => {
    const model = {
      ...listModel(),
      view: 'board' as const,
      count_label: '0 tracked application records',
      board_total: 0,
      board_lanes: [
        {
          stage: 'OA',
          icon: 'file-code' as const,
          aria_label: 'OA: 0 tracked application records',
          rows: [],
          count: 0,
          load_more_href: null,
          remaining: 0,
        },
      ],
    };
    render(<ApplicationsPage model={model} />);
    const lane = screen.getByRole('region', {
      name: 'OA: 0 tracked application records',
    });
    expect(within(lane).getByText('OA')).toBeInTheDocument();
    expect(within(lane).getByText('0')).toBeVisible();
    expect(lane.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    expect(within(lane).queryByText('None in this stage')).not.toBeInTheDocument();
  });

  it('scrolls by one lane and disables board controls at each edge', async () => {
    const user = userEvent.setup();
    render(<ApplicationsPage model={{ ...listModel(), view: 'board' }} />);
    const viewport = document.querySelector<HTMLDivElement>(
      '.applications-board-scroll',
    )!;
    const firstLane =
      document.querySelector<HTMLElement>('.applications-lane')!;
    const board = document.querySelector<HTMLElement>('.applications-board')!;
    Object.defineProperties(viewport, {
      scrollWidth: { configurable: true, value: 900 },
      clientWidth: { configurable: true, value: 500 },
      scrollLeft: { configurable: true, value: 0 },
      scrollBy: { configurable: true, value: vi.fn() },
    });
    vi.spyOn(firstLane, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      width: 300,
      height: 200,
      top: 0,
      right: 300,
      bottom: 200,
      left: 0,
      toJSON: () => ({}),
    });
    expect(
      screen.queryByRole('button', { name: 'Next stage' }),
    ).not.toBeInTheDocument();
    fireEvent.scroll(viewport);
    const next = screen.getByRole('button', { name: 'Next stage' });
    await waitFor(() => expect(next).toBeEnabled());
    expect(
      screen.getByRole('button', { name: 'Previous stage' }),
    ).toBeDisabled();
    await user.click(next);
    const gap =
      Number.parseFloat(window.getComputedStyle(board).columnGap) || 0;
    expect(viewport.scrollBy).toHaveBeenCalledWith({
      left: 300 + gap,
      behavior: 'smooth',
    });

    Object.defineProperty(viewport, 'scrollLeft', {
      configurable: true,
      value: 400,
    });
    fireEvent.scroll(viewport);
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Previous stage' }),
      ).toBeEnabled(),
    );
  });

  it('renders stage words with icons and keeps unmatched rows static', () => {
    render(<ApplicationsPage model={listModel()} />);
    const badges = document.querySelectorAll('.stage-badge');
    expect(badges.length).toBeGreaterThan(0);
    expect(screen.getAllByText('Applied').length).toBeGreaterThan(0);
    for (const badge of badges) {
      expect(badge.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
      expect(badge.textContent?.trim()).not.toBe('');
    }
    const unmatchedNodes = screen.getAllByText('Loose attempt');
    expect(unmatchedNodes).toHaveLength(2);
    const desktopRow = unmatchedNodes[0]!.closest('tr');
    const phoneRow = unmatchedNodes[1]!.closest('li');
    expect(desktopRow).not.toBeNull();
    expect(phoneRow).not.toBeNull();
    expect(desktopRow?.querySelector('a')).toBeNull();
    expect(phoneRow?.querySelector('a')).toBeNull();
  });
});

describe('Application detail page', () => {
  it('restores the filtered list URL from the back link', () => {
    render(<ApplicationDetailPage detail={detailModel()} />);
    expect(screen.getByRole('link', { name: 'Applications' })).toHaveAttribute(
      'href',
      '/jobs/applications/?q=Example&stage=Applied&sort=company&dir=asc&page=3&view=table',
    );
  });

  it('shows the status meaning in an info popover and raw codes in details', () => {
    render(<ApplicationDetailPage detail={detailModel()} />);
    expect(
      screen.getByRole('button', {
        name: 'Information about Outcome unverified status',
      }),
    ).toBeInTheDocument();
    expect(screen.getByText('Outcome unverified')).toBeInTheDocument();
    expect(screen.getByText('Record details')).toBeInTheDocument();
  });

  it('keeps the queue reconcile instruction in next-check information', async () => {
    const user = userEvent.setup();
    render(<ApplicationDetailPage detail={detailModel()} />);
    await user.click(
      screen.getByRole('button', {
        name: 'Information about the next check',
      }),
    );
    expect(
      await screen.findByText(
        "Use the queue's reconcile step to update the recorded outcome after checking.",
      ),
    ).toBeInTheDocument();
  });
});
