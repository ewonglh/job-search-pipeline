import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { TodayStat } from '@/components/dashboard/TodayStat';
import { TopBar } from '@/components/shell/TopBar';
import type { ShellViewModel, StatModel } from '@/types';

const stat: StatModel = {
  label: 'Submitted today',
  display: '2',
  value: 2,
  state: 'complete',
  value_state: 'known',
  state_label: 'Confirmed',
  note: null,
  info: 'Counts exact manifest confirmations for 28 Nov 2026 (Asia/Singapore).',
  info_aria_label: 'Information about Submitted today',
};

describe('TodayStat', () => {
  it.each([
    ['stale', 'stale', 'Not verified today', true],
    ['unknown', 'unknown', 'Unknown', true],
    ['unavailable', 'unavailable', 'Unavailable', true],
    ['partial', 'partial', 'At least 1', true],
    ['zero', 'known', '0', false],
    ['complete', 'known', '2', false],
  ] as const)(
    'renders %s as a %s value from the view model',
    (state, valueState, display, hasStatusIcon) => {
      const { container } = render(
        <TodayStat
          stat={{
            ...stat,
            state,
            value_state: valueState,
            display,
            value: valueState === 'known' ? Number(display) : null,
          }}
        />,
      );
      expect(container.querySelector('.today-stat')).toHaveAttribute(
        'data-state',
        state,
      );
      expect(screen.getByText(display)).toBeInTheDocument();
      const value = container.querySelector('.today-stat-value');
      expect(value).toHaveAttribute('data-value-state', valueState);
      expect(Boolean(value?.querySelector('svg'))).toBe(hasStatusIcon);
    },
  );

  it('opens the supplied popover text with the keyboard', async () => {
    const user = userEvent.setup();
    render(<TodayStat stat={stat} />);
    const trigger = screen.getByRole('button', {
      name: 'Information about Submitted today',
    });
    await user.tab();
    expect(trigger).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('dialog')).toHaveTextContent(
      'Counts exact manifest confirmations',
    );
  });
});

describe('TopBar', () => {
  it('uses a short visible sync summary while preserving the full accessible text', async () => {
    const user = userEvent.setup();
    const shell: ShellViewModel = {
      navigation: { aria_label: 'Dashboard pages', items: [] },
      sync: {
        summary: '7 stale · 2 unavailable',
        short_summary: '7 stale · 2 down',
        aria_label: 'Source status: 7 stale · 2 unavailable',
        health_href: '/jobs/system-health/',
        health_label: 'System health',
        sources: [],
      },
    };
    render(<TopBar shell={shell} />);
    const trigger = screen.getByRole('button', {
      name: 'Source status: 7 stale · 2 unavailable',
    });
    expect(trigger.querySelector('.sync-summary-short')).toHaveTextContent(
      '7 stale · 2 down',
    );
    expect(trigger.querySelector('.sync-summary-full')).toHaveTextContent(
      '7 stale · 2 unavailable',
    );
    await user.click(trigger);
    expect(await screen.findByRole('dialog')).toHaveTextContent(
      '7 stale · 2 unavailable',
    );
  });

  it('marks the active tab from the shell view model', () => {
    const shell: ShellViewModel = {
      navigation: {
        aria_label: 'Dashboard pages',
        items: [
          {
            label: 'Today',
            href: '/jobs/',
            phone_label: 'Today',
            current: true,
          },
          {
            label: 'Applications',
            href: '/jobs/applications/',
            phone_label: 'Apps',
            current: false,
          },
        ],
      },
      sync: {
        summary: 'Sources up to date',
        short_summary: 'Sources up to date',
        aria_label: 'Source status: Sources up to date',
        health_href: '/jobs/system-health/',
        health_label: 'System health',
        sources: [],
      },
    };
    render(<TopBar shell={shell} />);
    expect(screen.getByRole('link', { name: 'Today' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(
      screen.getByRole('link', { name: 'Applications' }),
    ).not.toHaveAttribute('aria-current');
  });
});
