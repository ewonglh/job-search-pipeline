import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApplicationDetailPage } from '@/components/dashboard/ApplicationDetailPage';
import { ApplicationsPage } from '@/components/dashboard/ApplicationsPage';
import { applicationDetailModel, applicationsModel } from '@/test/fixtures';

describe('Applications page', () => {
  it('round-trips filters through a real GET form and view links', () => {
    const model = applicationsModel();
    render(<ApplicationsPage model={model} />);
    const form = screen.getByRole('form', { name: 'Application filters' });
    expect(form).toHaveAttribute('method', 'get');
    expect(form).toHaveAttribute('action', '/jobs/applications/');
    const values = new FormData(form as HTMLFormElement);
    expect(values.get('q')).toBe('');
    expect(values.get('stage')).toBe('all');
    expect(values.get('sort')).toBe('applied_date');
    expect(values.get('dir')).toBe('desc');
    const boardUrl = new URL(
      screen.getByRole('link', { name: 'Board' }).getAttribute('href')!,
      'https://local.test',
    );
    expect(boardUrl.pathname).toBe('/jobs/applications/');
    expect(boardUrl.searchParams.get('view')).toBe('board');
  });

  it('shows every funnel stage option with its server count', async () => {
    const user = userEvent.setup();
    render(<ApplicationsPage model={applicationsModel()} />);
    await user.click(screen.getByRole('combobox', { name: 'Stage' }));
    expect(
      await screen.findByRole('option', { name: /Offer\s*0/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: /Found\s*1/ }),
    ).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(screen.queryByRole('listbox')).not.toBeInTheDocument(),
    );
  });

  it('selecting a stage submits the current GET filters and resets the page', async () => {
    const user = userEvent.setup();
    render(<ApplicationsPage model={applicationsModel()} />);
    const form = screen.getByRole('form', {
      name: 'Application filters',
    }) as HTMLFormElement;
    const submit = vi.fn((event: Event) => event.preventDefault());
    form.addEventListener('submit', submit);
    const requestSubmit = vi.spyOn(form, 'requestSubmit');
    await user.click(screen.getByRole('combobox', { name: 'Stage' }));
    await user.click(
      await screen.findByRole('option', { name: /Applied\s*1/ }),
    );
    expect(requestSubmit).toHaveBeenCalledOnce();
    expect(submit).toHaveBeenCalledOnce();

    const params = new URLSearchParams();
    for (const [name, value] of new FormData(form).entries()) {
      params.append(name, String(value));
    }
    expect(params.get('stage')).toBe('applied');
    expect(params.get('view')).toBeNull();
    expect(params.has('page')).toBe(false);
  });

  it('renders a desktop table and phone rows with plain stage and next step', () => {
    render(<ApplicationsPage model={applicationsModel()} />);
    expect(
      screen.getByRole('table', { name: 'Applications' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('list', { name: 'Applications' }),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Acme & Co')).toHaveLength(2);
    expect(screen.getAllByText('Applied')).toHaveLength(2);
    expect(screen.getAllByText('Needs you')).toHaveLength(2);
    expect(screen.getAllByText('Waiting for you')).toHaveLength(2);
    expect(screen.getAllByText('On hold until 2027-01-01')).toHaveLength(2);
    const dates = document.querySelectorAll(
      'time[datetime="2026-12-27T09:00:00Z"]',
    );
    expect(dates.length).toBe(2);
    expect(dates[0]).toHaveTextContent('27 Dec 2026');
  });

  it('renders board lanes in funnel order with counts and static empty lanes', () => {
    const model = { ...applicationsModel(), view: 'board' as const };
    render(<ApplicationsPage model={model} />);
    const region = screen.getByRole('region', { name: 'Application stages' });
    expect(
      within(region).getByRole('region', { name: 'Found: 1' }),
    ).toBeInTheDocument();
    expect(
      within(region).getByRole('region', { name: 'Offer: 0' }),
    ).toBeInTheDocument();
    expect(
      within(region).getByRole('region', { name: 'Dropped: 0' }),
    ).toBeInTheDocument();
    expect(within(region).getByText('Acme & Co')).toBeInTheDocument();
  });

  it('builds pagination links from the current filters', () => {
    const base = applicationsModel();
    const model = {
      ...base,
      total: 60,
      page: 2,
      pages: 3,
      filters: { ...base.filters, q: 'Acme', stage: 'applied' },
    };
    render(<ApplicationsPage model={model} />);
    const pagination = screen.getByRole('navigation', {
      name: 'Application pages',
    });
    expect(pagination).toHaveTextContent('Page 2 of 3');
    const next = within(pagination).getByRole('link', { name: /Next/ });
    const nextUrl = new URL(next.getAttribute('href')!, 'https://local.test');
    expect(nextUrl.searchParams.get('q')).toBe('Acme');
    expect(nextUrl.searchParams.get('stage')).toBe('applied');
    expect(nextUrl.searchParams.get('page')).toBe('3');
  });

  it('shows an honest empty state when no applications match', () => {
    const base = applicationsModel();
    render(
      <ApplicationsPage
        model={{ ...base, rows: [], total: 0, board_lanes: [] }}
      />,
    );
    expect(
      screen.getByText('No applications match these filters.'),
    ).toBeInTheDocument();
  });
});

describe('Application detail page', () => {
  it('shows the plain stage, policy notice, resume and timeline', () => {
    render(<ApplicationDetailPage detail={applicationDetailModel()} />);
    expect(
      screen.getByRole('heading', { name: 'Acme & Co', level: 1 }),
    ).toBeInTheDocument();
    expect(screen.getByText('Interview')).toBeInTheDocument();
    expect(
      screen.getByText('The tracker records an interview invitation.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('On hold until 1 Jan 2027: Waiting on referral'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Tightened the project summary.'),
    ).toBeInTheDocument();
    expect(screen.getByText('resume.pdf')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open posting' })).toHaveAttribute(
      'rel',
      'noopener noreferrer',
    );
    expect(screen.getByText('Recruiter message')).toBeInTheDocument();
    expect(screen.getByText('Suggested next step: Retry')).toBeInTheDocument();
  });

  it('keeps raw codes inside the optional record details disclosure', () => {
    render(<ApplicationDetailPage detail={applicationDetailModel()} />);
    const details = screen.getByText('Record details').closest('details');
    expect(details).toBeInstanceOf(HTMLDetailsElement);
    expect(details).not.toHaveAttribute('open');
    expect(
      within(details as HTMLElement).getByText('interview'),
    ).toBeInTheDocument();
    expect(
      within(details as HTMLElement).getByText('interview_invitation'),
    ).toBeInTheDocument();
  });
});
