import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  AnalyticsPage,
  RunsPage,
  SystemHealthPage,
  TailoringPage,
} from '@/components/dashboard/ReportingPages';
import type {
  AnalyticsViewModel,
  RunsViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
} from '@/types';

const analyticsModel: AnalyticsViewModel = {
  title: 'Analytics',
  status: {
    heading: 'Application status',
    all_dates_label: 'All dates · 10 unique tracked application records',
    info: 'All dates. Shared scale. Fresh tracker. Positive bars have a 6 px minimum visible fill.',
    groups: [
      {
        label: 'Hiring status',
        total: 8,
        total_label: '8 tracked application records',
        rows: [
          {
            label: 'Applied',
            count: 8,
            icon: 'check',
            href: '/jobs/applications/?stage=Applied',
            bar_width: 100,
          },
        ],
      },
      {
        label: 'Preparation and automation',
        total: 2,
        total_label: '2 tracked application records',
        rows: [
          {
            label: 'Tailored',
            count: 2,
            icon: 'check',
            href: '/jobs/applications/?stage=Tailored',
            bar_width: 25,
          },
        ],
      },
      {
        label: 'Unresolved',
        total: 0,
        total_label: '0 tracked application records',
        rows: [],
      },
    ],
    overall_total: 10,
    scale_max: 8,
    tracker_state: 'fresh',
    tracker_freshness: 'Fresh · less than 1 day',
    empty_label: 'No tracked application statuses are available.',
  },
  activity: {
    heading: 'Submission activity',
    query: { period: 'last12weeks', start: null, end: null, company: null },
    ranges: [
      {
        label: 'Last 12 weeks',
        href: '/jobs/analytics/?period=last12weeks',
        current: true,
      },
    ],
    custom_href: '/jobs/analytics/?period=custom',
    start: '',
    end: '',
    selected_dates_label:
      'Selected dates: 1 Sep 2026 to 23 Nov 2026 · Singapore',
    charts: [
      {
        title: 'Confirmed submissions',
        coverage: 'partial',
        notice: 'Partial coverage · observed counts only.',
        notice_href: '/jobs/system-health/#source-snapshots',
        notice_link_label: 'Review Submission snapshots source health',
        trend: false,
        bars: [
          {
            label: '16 Nov 2026',
            title: '2026-11-16',
            count_label: '≥ 2 observed',
            value: 2,
            bar_width: 100,
            granularity: 'week',
            start: '2026-11-16',
            end: '2026-11-22',
            applications: 2,
            href: null,
          },
          {
            label: '23 Nov 2026',
            title: '2026-11-23',
            count_label: 'Unknown',
            value: null,
            bar_width: 0,
            granularity: 'week',
            start: '2026-11-23',
            end: '2026-11-29',
            applications: 0,
            href: null,
          },
        ],
        points: [],
        segments: [],
        scale_max: 2,
        text_alternative: '16 Nov 2026: ≥ 2 observed; 23 Nov 2026: Unknown',
        data: [],
      },
    ],
  },
  why_counts_differ: {
    label: 'Why counts differ',
    text: 'Populations have different evidence scopes.',
  },
};

const tailoringModel: TailoringViewModel = {
  title: 'Tailoring',
  summary: 'Model and owner decisions are unknown.',
  all_decisions_unknown: true,
  freshness: [
    {
      label: 'Model reviews',
      state: 'fresh',
      state_label: 'Fresh',
      icon: 'check',
      age: 'less than 1 day',
    },
    {
      label: 'Your reviews',
      state: 'unknown',
      state_label: 'Unknown',
      icon: 'circle-help',
      age: 'Age unknown',
    },
  ],
  review_counts: [
    {
      decision: 'Accepted',
      model: '0',
      owner: '0',
      model_rate: null,
      owner_rate: null,
    },
    {
      decision: 'Not accepted',
      model: '0',
      owner: '0',
      model_rate: null,
      owner_rate: null,
    },
    {
      decision: 'No recorded decision',
      model: '3',
      owner: '3',
      model_rate: null,
      owner_rate: null,
    },
  ],
  comparison: {
    available: false,
    label: 'Unavailable',
    comparable_versions: 0,
    unknown_owner: '0',
    meaning: 'Both explicit decisions are needed.',
  },
  methodology: 'Paired decisions use the same CV version.',
  evidence: {
    without_artifact_head: 'Unavailable',
    provenance: [],
    rework_reasons: [],
    identifiers_label: 'Artifact identifiers are omitted.',
  },
};

const runsModel: RunsViewModel = {
  title: 'Runs',
  empty_label: 'Run history is unverified.',
  empty_icon: 'circle-help',
  empty_href: '/jobs/system-health/#source-traces',
  source_state: 'unavailable',
  source_state_label: 'Unavailable',
  collection_status: 'unknown',
  source_error: null,
  rows: [],
  pagination: {
    page: 1,
    pages: 1,
    label: 'Page 1 of 1',
    previous_href: null,
    next_href: null,
    total: 0,
  },
  methodology: 'Run details are sanitized.',
};

const healthModel: SystemHealthViewModel = {
  title: 'System health',
  columns: ['Source', 'State', 'Last update'],
  rows: [
    {
      id: 'source-queue',
      name: 'Submission records',
      state: 'stale',
      state_label: 'Stale',
      icon: 'clock',
      age: '6 days',
      impact: 'Queue outcomes may be out of date.',
      next_step: 'Review the source.',
      provenance: [{ label: 'Source identifier', value: 'queue' }],
    },
  ],
  empty_label: 'No source health records in this snapshot.',
};

describe('reporting pages', () => {
  it('shows DD/MM/YYYY while keeping the GET values in ISO form', () => {
    const customDates: AnalyticsViewModel = {
      ...analyticsModel,
      activity: {
        ...analyticsModel.activity,
        query: { ...analyticsModel.activity.query, period: 'custom' },
        start: '2026-11-01',
        end: '2026-11-16',
      },
    };
    render(<AnalyticsPage model={customDates} />);
    expect(screen.getByLabelText('Start date (DD/MM/YYYY)')).toHaveValue(
      '01/11/2026',
    );
    expect(screen.getByLabelText('End date (DD/MM/YYYY)')).toHaveValue(
      '16/11/2026',
    );
    expect(
      document.querySelector<HTMLInputElement>(
        '.analytics-custom-dates input[name="start"]',
      ),
    ).toHaveValue('2026-11-01');
    expect(
      document.querySelector<HTMLInputElement>(
        '.analytics-custom-dates input[name="end"]',
      ),
    ).toHaveValue('2026-11-16');
  });

  it('shows a short inline message for invalid custom dates', async () => {
    const user = userEvent.setup();
    const customDates: AnalyticsViewModel = {
      ...analyticsModel,
      activity: {
        ...analyticsModel.activity,
        query: { ...analyticsModel.activity.query, period: 'custom' },
        start: '2026-11-01',
        end: '2026-11-16',
      },
    };
    render(<AnalyticsPage model={customDates} />);
    const start = screen.getByLabelText('Start date (DD/MM/YYYY)');
    await user.clear(start);
    await user.type(start, '31/02/2026');
    await user.click(screen.getByRole('button', { name: 'Apply range' }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Enter both dates as DD/MM/YYYY.',
    );
    expect(start).toHaveAttribute('aria-invalid', 'true');
  });

  it('renders status bars on the shared Python-computed scale', () => {
    render(<AnalyticsPage model={analyticsModel} />);
    expect(
      screen
        .getByText('Applied')
        .closest('li')
        ?.querySelector('.analytics-status-track > span'),
    ).toHaveStyle({ width: '100%' });
    expect(
      screen
        .getByText('Tailored')
        .closest('li')
        ?.querySelector('.analytics-status-track > span'),
    ).toHaveStyle({ width: '25%' });
  });

  it('keeps a count of one visible against a scale maximum of 124', () => {
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      value: 390,
    });
    const oneOf124: AnalyticsViewModel = {
      ...analyticsModel,
      status: {
        ...analyticsModel.status,
        scale_max: 124,
        groups: [
          {
            ...analyticsModel.status.groups[0]!,
            rows: [
              {
                ...analyticsModel.status.groups[0]!.rows[0]!,
                count: 1,
                bar_width: (1 / 124) * 100,
              },
            ],
          },
        ],
      },
      activity: {
        ...analyticsModel.activity,
        charts: [
          {
            ...analyticsModel.activity.charts[0]!,
            bars: [
              {
                ...analyticsModel.activity.charts[0]!.bars[0]!,
                value: 1,
                bar_width: (1 / 124) * 100,
              },
            ],
          },
        ],
      },
    };
    render(<AnalyticsPage model={oneOf124} />);
    const statusFill = document.querySelector(
      '.analytics-status-track > span[data-positive="true"]',
    ) as HTMLElement;
    const activityFill = document.querySelector(
      '.analytics-bar-track > span[data-positive="true"]',
    ) as HTMLElement;
    expect(Number.parseFloat(statusFill.style.width)).toBeCloseTo(
      (1 / 124) * 100,
      5,
    );
    expect(statusFill.style.minWidth).toBe('6px');
    expect(activityFill.style.minWidth).toBe('6px');
  });

  it('puts the minimum-fill explanation in the existing status info popover', async () => {
    const user = userEvent.setup();
    render(<AnalyticsPage model={analyticsModel} />);
    await user.click(
      screen.getByRole('button', {
        name: 'Information about application status counts',
      }),
    );
    expect(
      await screen.findByText(
        /Positive bars have a 6 px minimum visible fill\./,
      ),
    ).toBeInTheDocument();
  });

  it('does not draw a bar for an unknown partial interval', () => {
    render(<AnalyticsPage model={analyticsModel} />);
    const unknownRow = document.querySelector(
      '.analytics-chart-bars li[data-unknown="true"]',
    );
    expect(unknownRow).toHaveTextContent('Unknown');
    expect(
      unknownRow?.querySelector('.analytics-bar-track')?.children,
    ).toHaveLength(0);
  });

  it('says Unavailable when Tailoring has no comparable decisions', () => {
    render(<TailoringPage model={tailoringModel} />);
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
    expect(
      screen.getByText(/model and owner decisions are unknown/i),
    ).toBeInTheDocument();
  });

  it('keeps missing run history as an evidence-linked empty state, not a zero', () => {
    render(<RunsPage model={runsModel} />);
    expect(screen.getByRole('status')).toHaveTextContent(
      'Run history is unverified',
    );
    expect(
      screen.getByRole('link', { name: 'Source evidence' }),
    ).toHaveAttribute('href', '/jobs/system-health/#source-traces');
    expect(document.body.textContent).not.toMatch(/0 runs/i);
  });

  it('renders the source anchor used by queue evidence links', () => {
    render(<SystemHealthPage model={healthModel} />);
    expect(document.getElementById('source-queue')).toBeInTheDocument();
    expect(screen.getByText('Submission records')).toBeInTheDocument();
    const summary = document.querySelector(
      '#source-queue > summary',
    ) as HTMLElement;
    expect(summary).toHaveTextContent('Stale');
    expect(summary).toHaveTextContent('6 days');
    expect(summary).not.toHaveTextContent('Source:');
    expect(summary).not.toHaveTextContent('Freshness:');
    expect(summary).not.toHaveTextContent('Last update:');
    expect(summary.querySelector('.disclosure-chevron')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    expect(summary.querySelector('.health-source-state svg')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    expect(screen.getByText('State')).toBeInTheDocument();
  });
});
