import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { CompaniesPage } from '@/components/dashboard/CompaniesPage';
import { HomePage } from '@/components/dashboard/HomePage';
import { NeedsYouPage } from '@/components/dashboard/NeedsYouPage';
import { SetupPage } from '@/components/dashboard/SetupPage';
import {
  companiesModel,
  homeModel,
  needsYouModel,
  setupModel,
} from '@/test/fixtures';

describe('Home page', () => {
  it('shows Offer as its own funnel column and links to setup work', () => {
    render(<HomePage home={homeModel()} />);
    expect(
      screen.getByRole('heading', { name: 'Home', level: 1 }),
    ).toBeInTheDocument();
    expect(screen.getByText('Needs setup')).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Fix 2 setup items/ }),
    ).toHaveAttribute('href', '/jobs/setup/');
    const offer = screen.getByRole('link', { name: /Offer/ });
    expect(offer).toHaveAttribute('href', '/jobs/applications/?stage=offer');
    expect(within(offer).getByText('1')).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).not.toHaveLength(0);
    expect(screen.getByText('Application submitted')).toBeInTheDocument();
    expect(screen.getByText('Acme & Co · Backend Intern')).toBeInTheDocument();
  });

  it('shows clear empty states and the needs-you action', () => {
    const base = homeModel();
    render(
      <HomePage
        home={{
          ...base,
          setup_summary: {
            ...base.setup_summary,
            failed: 0,
            state: 'ready',
            label: 'Ready',
          },
          pipeline_status: { state: 'active', label: 'Active' },
          recent_activity: [],
        }}
      />,
    );
    expect(
      screen.getByRole('link', { name: /Review 2 items that need you/ }),
    ).toHaveAttribute('href', '/jobs/needs-you/');
    expect(screen.getByText('No recent activity yet.')).toBeInTheDocument();
  });
});

describe('Needs You page', () => {
  it('shows plain reasons, links and puts raw codes in a disclosure', () => {
    render(<NeedsYouPage model={needsYouModel()} kind="all" />);
    expect(
      screen.getByRole('heading', { name: 'Needs You', level: 1 }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Resume is ready for your approval'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Review the resume, then merge its pull request to approve it.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Confirm whether this application was sent'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Suggested next step: Check and confirm, Drop'),
    ).toBeInTheDocument();
    const reviewLink = screen.getByRole('link', {
      name: 'Open review pull request',
    });
    expect(reviewLink).toHaveAttribute(
      'href',
      'https://github.com/example-user/resume/pull/11',
    );
    expect(reviewLink).toHaveAttribute('rel', 'noopener noreferrer');
    const details = screen
      .getAllByText('Technical details')[0]!
      .closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(
      within(details as HTMLElement).getByText('ready_to_approve'),
    ).toBeInTheDocument();
  });

  it('marks the active category and paginates with the cursor', () => {
    const model = { ...needsYouModel(), next_cursor: '2' };
    render(<NeedsYouPage model={model} kind="confirm" />);
    const tabs = screen.getByRole('navigation', {
      name: 'Needs You categories',
    });
    expect(
      within(tabs)
        .getByRole('link', { name: 'Confirm' })
        .getAttribute('aria-current'),
    ).toBe('page');
    expect(
      screen.getByRole('link', { name: 'Show older items' }),
    ).toHaveAttribute('href', '/jobs/needs-you/?kind=confirm&cursor=2');
  });

  it('shows the inbox empty state', () => {
    const model = {
      ...needsYouModel(),
      items: [],
      total: 0,
      next_cursor: null,
    };
    render(<NeedsYouPage model={model} kind="all" />);
    expect(
      screen.getByText(
        'Nothing needs you right now. New requests will show up here.',
      ),
    ).toBeInTheDocument();
  });
});

describe('Companies page', () => {
  it('shows holds, permanent blocks, skipped postings and deadlines', async () => {
    const user = userEvent.setup();
    render(<CompaniesPage model={companiesModel()} />);
    expect(screen.getByText('ByteDance')).toBeInTheDocument();
    expect(screen.getByText('On hold until 1 Jan 2027')).toBeInTheDocument();
    expect(screen.getByText('Nested Technologies')).toBeInTheDocument();
    expect(screen.getByText('Do not apply')).toBeInTheDocument();
    expect(screen.getByText('Already applied')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open posting' })).toHaveAttribute(
      'rel',
      'noopener noreferrer',
    );
    expect(screen.getByText('Submit transcript')).toBeInTheDocument();
    expect(screen.getByText('1 Nov 2026')).toBeInTheDocument();
    const search = screen.getByLabelText('Search skipped postings');
    await user.type(search, 'no match');
    expect(
      screen.getByText('No skipped postings match that search.'),
    ).toBeInTheDocument();
  });

  it('shows empty states when there are no holds, skips or deadlines', () => {
    render(
      <CompaniesPage
        model={{
          ...companiesModel(),
          holds: [],
          skips: [],
          deadlines: [],
          counts: { holds: 0, skips: 0, deadlines: 0 },
        }}
      />,
    );
    expect(
      screen.getByText('No companies are on hold or blocked.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('No postings have been skipped.'),
    ).toBeInTheDocument();
    expect(screen.getByText('No deadlines recorded.')).toBeInTheDocument();
  });
});

describe('Setup page', () => {
  it('shows a read-only checklist with status words and technical disclosure', () => {
    render(<SetupPage model={setupModel()} />);
    expect(
      screen.getByRole('heading', { name: 'Setup & Health', level: 1 }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Python', { selector: 'strong' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Ready')).toBeInTheDocument();
    expect(screen.getByText('Warning')).toBeInTheDocument();
    expect(screen.getByText('Needs fixing')).toBeInTheDocument();
    expect(screen.getByText('Add master/resume.tex.')).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Schedule and pipeline' }),
    ).not.toBeInTheDocument();
    const details = screen
      .getAllByText('Technical detail')[1]!
      .closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(
      within(details as HTMLElement).getByText('missing'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/pause/i)).not.toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'View source details in Advanced' }),
    ).toHaveAttribute('href', '/jobs/advanced/?tab=sources');
  });

  it('shows schedule lanes only when the model reports them', () => {
    const base = setupModel();
    render(
      <SetupPage
        model={{
          ...base,
          pipeline: {
            lanes: [
              {
                id: 'nightly',
                label: 'Nightly pipeline',
                last_result: 'Succeeded',
              },
            ],
          },
        }}
      />,
    );
    expect(
      screen.getByRole('heading', { name: 'Schedule and pipeline' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Nightly pipeline')).toBeInTheDocument();
    expect(screen.getByText('Succeeded')).toBeInTheDocument();
  });
});
