import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { AdvancedPage } from '@/components/dashboard/AdvancedPage';
import {
  AnalyticsView,
  SourcesView,
  TailoringView,
} from '@/components/dashboard/ReportingPages';
import {
  activityModel,
  analyticsModel,
  sourcesModel,
  tailoringModel,
} from '@/test/fixtures';
import type { AnalyticsViewModel } from '@/types';

const detailedAnalytics: AnalyticsViewModel = {
  ...analyticsModel(),
  status: {
    ...analyticsModel().status,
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
            href: '/jobs/applications/?stage=applied',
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
            href: '/jobs/applications/?stage=tailored',
            bar_width: 25,
          },
        ],
      },
    ],
    overall_total: 10,
    scale_max: 8,
  },
  activity: {
    ...analyticsModel().activity,
    charts: [
      {
        ...analyticsModel().activity.charts[0]!,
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
        text_alternative: '16 Nov 2026: ≥ 2 observed; 23 Nov 2026: Unknown',
      },
    ],
  },
};

describe('reporting views', () => {
  it('shows DD/MM/YYYY while keeping the GET values in ISO form', () => {
    const customDates: AnalyticsViewModel = {
      ...detailedAnalytics,
      activity: {
        ...detailedAnalytics.activity,
        query: { ...detailedAnalytics.activity.query, period: 'custom' },
        start: '2026-11-01',
        end: '2026-11-16',
      },
    };
    render(<AnalyticsView model={customDates} />);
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
  });

  it('shows a short inline message for invalid custom dates', async () => {
    const user = userEvent.setup();
    const customDates: AnalyticsViewModel = {
      ...detailedAnalytics,
      activity: {
        ...detailedAnalytics.activity,
        query: { ...detailedAnalytics.activity.query, period: 'custom' },
        start: '2026-11-01',
        end: '2026-11-16',
      },
    };
    render(<AnalyticsView model={customDates} />);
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
    render(<AnalyticsView model={detailedAnalytics} />);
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
    const oneOf124: AnalyticsViewModel = {
      ...detailedAnalytics,
      status: {
        ...detailedAnalytics.status,
        scale_max: 124,
        groups: [
          {
            ...detailedAnalytics.status.groups[0]!,
            rows: [
              {
                ...detailedAnalytics.status.groups[0]!.rows[0]!,
                count: 1,
                bar_width: (1 / 124) * 100,
              },
            ],
          },
        ],
      },
      activity: {
        ...detailedAnalytics.activity,
        charts: [
          {
            ...detailedAnalytics.activity.charts[0]!,
            bars: [
              {
                ...detailedAnalytics.activity.charts[0]!.bars[0]!,
                value: 1,
                bar_width: (1 / 124) * 100,
              },
            ],
          },
        ],
      },
    };
    render(<AnalyticsView model={oneOf124} />);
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

  it('does not draw a bar for an unknown partial interval', () => {
    render(<AnalyticsView model={detailedAnalytics} />);
    const unknownRow = document.querySelector(
      '.analytics-chart-bars li[data-unknown="true"]',
    );
    expect(unknownRow).toHaveTextContent('Unknown');
    expect(
      unknownRow?.querySelector('.analytics-bar-track')?.children,
    ).toHaveLength(0);
  });

  it('says Unavailable when Tailoring has no comparable decisions', () => {
    render(<TailoringView model={tailoringModel()} />);
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
    expect(
      screen.getByText(/model and owner decisions are unknown/i),
    ).toBeInTheDocument();
  });

  it('renders the source anchor used by queue evidence links', () => {
    render(<SourcesView model={sourcesModel()} />);
    expect(document.getElementById('source-queue')).toBeInTheDocument();
    expect(screen.getByText('Submission records')).toBeInTheDocument();
    const summary = document.querySelector(
      '#source-queue > summary',
    ) as HTMLElement;
    expect(summary).toHaveTextContent('Stale');
    expect(summary).toHaveTextContent('6 days');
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

describe('Advanced page', () => {
  it('renders all diagnostics tabs and marks the active one', () => {
    render(
      <AdvancedPage payload={{ tab: 'sources', model: sourcesModel() }} />,
    );
    expect(
      screen.getByRole('heading', { name: 'Advanced', level: 1 }),
    ).toBeInTheDocument();
    const tabs = screen.getByRole('navigation', { name: 'Advanced sections' });
    expect(
      Array.from(tabs.querySelectorAll('a')).map((link) => link.textContent),
    ).toEqual(['Sources', 'Tailoring quality', 'Analytics', 'Activity']);
    expect(
      screen
        .getByRole('link', { name: 'Sources' })
        .getAttribute('aria-current'),
    ).toBe('page');
    expect(
      screen.getByRole('link', { name: 'Download snapshot JSON' }),
    ).toHaveAttribute('href', '/jobs/api/snapshot.json');
  });

  it('renders activity rows with plain titles and dates', () => {
    render(
      <AdvancedPage payload={{ tab: 'activity', model: activityModel() }} />,
    );
    expect(screen.getByText('Interview invitation')).toBeInTheDocument();
    expect(
      screen.getByText('Verified · Acme & Co · Backend Intern'),
    ).toBeInTheDocument();
    expect(document.querySelector('time')?.textContent).toBe('20 Dec 2026');
  });
});
