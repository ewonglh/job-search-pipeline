import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { TopBar } from '@/components/shell/TopBar';
import type { ShellViewModel } from '@/types';

function shell(): ShellViewModel {
  return {
    navigation: {
      aria_label: 'Dashboard pages',
      items: [
        {
          label: 'Home',
          href: '/jobs/',
          phone_label: 'Home',
          current: true,
          badge: null,
        },
        {
          label: 'Needs You',
          href: '/jobs/needs-you/',
          phone_label: 'Needs',
          current: false,
          badge: 5,
        },
        {
          label: 'Advanced',
          href: '/jobs/advanced/',
          phone_label: 'Advanced',
          current: false,
          badge: null,
        },
      ],
    },
    sync: {
      summary: '2 checks need attention',
      short_summary: '2 need attention',
      aria_label: 'Setup status: 2 checks need attention',
      health_href: '/jobs/setup/',
      health_label: 'Setup & Health',
      sources: [],
    },
  };
}

describe('TopBar', () => {
  it('uses a short visible sync summary while preserving the full accessible text', async () => {
    const user = userEvent.setup();
    render(<TopBar shell={shell()} />);
    const trigger = screen.getByRole('button', {
      name: 'Setup status: 2 checks need attention',
    });
    expect(trigger.querySelector('.sync-summary-short')).toHaveTextContent(
      '2 need attention',
    );
    expect(trigger.querySelector('.sync-summary-full')).toHaveTextContent(
      '2 checks need attention',
    );
    await user.click(trigger);
    expect(await screen.findByRole('dialog')).toHaveTextContent(
      '2 checks need attention',
    );
  });

  it('marks the active tab and shows the open-item badge', () => {
    render(<TopBar shell={shell()} />);
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const needs = screen.getByRole('link', { name: 'Needs You' });
    expect(needs).not.toHaveAttribute('aria-current');
    expect(needs).toHaveTextContent('5 open');
    expect(screen.getByRole('link', { name: 'Advanced' })).toHaveClass(
      'navigation-advanced',
    );
  });
});
