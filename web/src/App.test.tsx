import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/App';
import { clearDashboardViewCache } from '@/dashboard-view-cache';

const tabPaths = [
  ['/jobs/', 'Today'],
  ['/jobs/applications/', 'Applications'],
  ['/jobs/analytics/', 'Analytics'],
  ['/jobs/runs/', 'Runs'],
  ['/jobs/tailoring/', 'Tailoring'],
  ['/jobs/system-health/', 'System health'],
] as const;
const phoneLabels: Readonly<Record<string, string>> = {
  Today: 'Today',
  Applications: 'Apps',
  Analytics: 'Analytics',
  Runs: 'Runs',
  Tailoring: 'Tailoring',
  'System health': 'Health',
};

const statusIconGlyphs = String.fromCodePoint(
  0x2190,
  0x2192,
  0x2191,
  0x2193,
  0x2197,
  0x203a,
  0x2039,
  0x00bb,
  0x00ab,
  0x25b8,
  0x25b6,
  0x25be,
  0x25bc,
);

function shellView(currentPath: string) {
  return {
    navigation: {
      aria_label: 'Dashboard pages',
      items: tabPaths.map(([href, label]) => ({
        href,
        label,
        phone_label: phoneLabels[label]!,
        current: href === currentPath,
      })),
    },
    sync: {
      summary: 'Sources current',
      short_summary: 'Sources current',
      aria_label: 'Source status: Sources current',
      health_href: '/jobs/system-health/',
      health_label: 'System health',
      sources: [],
    },
  };
}

function viewFor(url: URL): unknown {
  if (url.pathname.endsWith('/shell.json'))
    return shellView(url.searchParams.get('path') ?? '/jobs/');
  if (url.pathname.endsWith('/today.json')) {
    const stat = (label: string) => ({
      label,
      display: 'Not verified today',
      value: null,
      state: 'stale',
      state_label: 'Stale',
      info: 'Fixture information.',
      info_aria_label: `Information about ${label}`,
    });
    return {
      title: 'Today',
      tasks: {
        heading: 'Check applications',
        has_items: false,
        empty_text: 'No checks to show.',
        initial: [],
        more: [],
        more_label: null,
        less_label: 'Show fewer',
        unmatched: null,
      },
      stats: {
        submitted_today: stat('Submitted today'),
        daily_goal: stat('Daily goal'),
        queue: stat('Queue'),
      },
      recent: {
        heading: 'Recent applications',
        info: 'Recorded dates only.',
        info_aria_label: 'Information about recent application dates',
        has_rows: false,
        rows: [],
      },
    };
  }
  if (url.pathname.endsWith('/applications.json')) {
    return {
      title: 'Applications',
      rows: [],
      total: 0,
      count_label: '0 applications',
      population_note: null,
      selection_note: null,
      view: 'table',
      query: {
        q: '',
        stage: 'all',
        sort: 'company',
        dir: 'asc',
        page: 1,
        view: 'table',
      },
      filters: {
        action: '/jobs/applications/',
        search_label: 'Search applications',
        search_value: '',
        stage_label: 'Stage',
        stage_value: 'all',
        all_stages: {
          value: 'all',
          label: 'All stages',
          icon: 'circle-dashed',
          count: 0,
        },
        stage_groups: [
          { label: 'Hiring status', options: [] },
          { label: 'Preparation and automation', options: [] },
          { label: 'Unresolved', options: [] },
        ],
        view_label: 'Application view',
        table_href: '/jobs/applications/?view=table',
        board_href: '/jobs/applications/?view=board',
        sort: 'company',
        direction: 'asc',
        company_sort_href: '/jobs/applications/?sort=company&dir=asc',
        role_sort_href: '/jobs/applications/?sort=role&dir=asc',
        company_sort_aria_label: 'Sort by company ascending',
        role_sort_aria_label: 'Sort by role ascending',
        company_sort_aria: null,
        role_sort_aria: null,
        company_sort_indicator: null,
        role_sort_indicator: null,
        hidden: [],
      },
      pagination: {
        page: 1,
        pages: 1,
        label: 'Page 1 of 1',
        previous_href: null,
        next_href: null,
      },
      board_lanes: [],
      board_total: 0,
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
  if (url.pathname.endsWith('/analytics.json')) {
    return {
      title: 'Analytics',
      status: {
        heading: 'Application status',
        all_dates_label: 'All dates',
        info: 'Status count information.',
        groups: [],
        overall_total: 0,
        scale_max: 0,
        tracker_state: 'unknown',
        tracker_freshness: 'Unknown',
        empty_label: 'No status counts are available.',
      },
      activity: {
        heading: 'Submission activity',
        query: { period: 'all', start: null, end: null, company: null },
        ranges: [],
        custom_href: '/jobs/analytics/?period=custom',
        start: '',
        end: '',
        selected_dates_label: 'All available dates',
        charts: [
          {
            title: 'Applications submitted',
            coverage: 'Unknown',
            notice: null,
            notice_href: '/jobs/system-health/',
            notice_link_label: 'Source health',
            trend: false,
            bars: [],
            points: [],
            segments: [],
            scale_max: 0,
            text_alternative: 'No chart data.',
            data: [],
          },
        ],
      },
      why_counts_differ: {
        label: 'Why counts differ',
        text: 'Fixture explanation.',
      },
    };
  }
  if (url.pathname.endsWith('/runs.json')) {
    return {
      title: 'Runs',
      empty_label: 'Run history is unverified.',
      empty_icon: 'circle-help',
      empty_href: '/jobs/system-health/#source-traces',
      source_state: 'unknown',
      source_state_label: 'Unknown',
      collection_status: 'unknown',
      source_error: null,
      rows: [],
      pagination: {
        total: 0,
        label: 'Page 1 of 1',
        previous_href: null,
        next_href: null,
      },
      methodology: 'Fixture methodology.',
    };
  }
  if (url.pathname.endsWith('/tailoring.json')) {
    return {
      title: 'Tailoring',
      summary: 'No recorded decisions.',
      all_decisions_unknown: true,
      freshness: [],
      review_counts: [],
      comparison: {
        available: false,
        label: 'Unavailable',
        comparable_versions: null,
        unknown_owner: 'Unknown',
        meaning: 'Comparison information.',
      },
      methodology: 'Fixture methodology.',
      evidence: {
        without_artifact_head: '0 records',
        provenance: [],
        rework_reasons: [],
        identifiers_label: 'Identifiers',
      },
    };
  }
  if (url.pathname.endsWith('/system-health.json')) {
    return {
      title: 'System health',
      columns: ['Source', 'State', 'Last update'],
      rows: [],
      empty_label: 'No system health sources are available.',
    };
  }
  throw new Error(`Unexpected view request: ${url.pathname}`);
}

function installFetch() {
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), window.location.origin);
      if (new Headers(init?.headers).has('If-None-Match'))
        return jsonResponse(url, 304);
      return jsonResponse(url);
    },
  );
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('scrollTo', vi.fn());
  return fetchMock;
}

function jsonResponse(url: URL, status = 200) {
  return {
    ok: status === 200,
    status,
    headers: {
      get: (name: string) =>
        name === 'ETag'
          ? `"${url.pathname}"`
          : name === 'Last-Modified'
            ? 'Wed, 01 Jan 2025 00:00:00 GMT'
            : null,
    },
    json: async () => viewFor(url),
  };
}

afterEach(() => {
  clearDashboardViewCache();
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/jobs/');
});

describe('App loading and route data', () => {
  it('shows a one-line error when the initial view request fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    render(<App />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading Today');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Today data could not be loaded.',
    );
  });

  it('renders each tab without arrow glyphs in page text', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    installFetch();
    const user = userEvent.setup();
    render(<App />);
    const navigation = await screen.findByRole('navigation', {
      name: 'Dashboard pages',
    });

    for (const [path, label] of tabPaths) {
      if (path !== '/jobs/') {
        await user.click(within(navigation).getByRole('link', { name: label }));
        await screen.findByRole('heading', { name: label, level: 1 });
      }
      expect(
        [...(document.querySelector('main')?.textContent ?? '')].some((char) =>
          statusIconGlyphs.includes(char),
        ),
      ).toBe(false);
    }
  });

  it('renders six accessible navigation items with the active page marked', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    const fetchMock = installFetch();
    render(<App />);
    const navigation = await screen.findByRole('navigation', {
      name: 'Dashboard pages',
    });
    const links = within(navigation).getAllByRole('link');
    expect(links).toHaveLength(6);
    expect(links.map((link) => link.getAttribute('aria-label'))).toEqual(
      tabPaths.map(([, label]) => label),
    );
    expect(links[0]).toHaveAttribute('title', 'Today');
    expect(links[0]).toHaveAttribute('aria-current', 'page');
    expect(links[1]).not.toHaveAttribute('aria-current');
    expect(within(links[1]!).getByText('Apps')).toBeInTheDocument();
    expect(within(links[5]!).getByText('Health')).toBeInTheDocument();
    fetchMock.mockClear();
    fireEvent.touchStart(links[2]!);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('/jobs/api/view/analytics.json'),
        ),
      ).toBe(true),
    );
  });

  it('uses client routes and responds to browser back and forward', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    const fetchMock = installFetch();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('heading', { name: 'Today', level: 1 });
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });
    await user.click(
      within(navigation).getByRole('link', { name: 'Applications' }),
    );
    await screen.findByRole('heading', { name: 'Applications', level: 1 });
    expect(window.location.pathname).toBe('/jobs/applications/');
    expect(document.title).toBe('Applications | Jobs');
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/jobs/applications/'),
      ),
    ).toBe(false);

    await act(async () => {
      window.history.back();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
    });
    await screen.findByRole('heading', { name: 'Today', level: 1 });
    expect(window.location.pathname).toBe('/jobs/');
    expect(document.title).toBe('Today | Jobs');
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([, init]) =>
          new Headers(init?.headers).has('If-None-Match'),
        ),
      ).toBe(true);
    });

    await act(async () => {
      window.history.forward();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
    });
    await screen.findByRole('heading', { name: 'Applications', level: 1 });
    expect(window.location.pathname).toBe('/jobs/applications/');
  });

  it('shows cached content while revalidating and prefetches hovered routes', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    let holdToday = false;
    const releaseToday: { current?: () => void } = {};
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), window.location.origin);
      if (
        holdToday &&
        url.pathname.endsWith('/today.json') &&
        new Headers(init?.headers).has('If-None-Match')
      )
        return new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
          releaseToday.current = () => resolve(jsonResponse(url, 304));
        });
      if (new Headers(init?.headers).has('If-None-Match'))
        return Promise.resolve(jsonResponse(url, 304));
      return Promise.resolve(jsonResponse(url));
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('scrollTo', vi.fn());
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('heading', { name: 'Today', level: 1 });
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });
    const analyticsLink = within(navigation).getByRole('link', {
      name: 'Analytics',
    });
    await user.hover(analyticsLink);
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('/jobs/api/view/analytics.json'),
        ),
      ).toBe(true);
    });

    await user.click(
      within(navigation).getByRole('link', { name: 'Applications' }),
    );
    await screen.findByRole('heading', { name: 'Applications', level: 1 });
    holdToday = true;
    await user.click(screen.getByRole('link', { name: 'Jobs, home' }));
    await screen.findByRole('heading', { name: 'Today', level: 1 });
    expect(releaseToday.current).toBeTypeOf('function');
    releaseToday.current?.();
  });
});
