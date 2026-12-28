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
import {
  activityModel,
  analyticsModel,
  applicationDetailModel,
  applicationsModel,
  companiesModel,
  homeModel,
  metaModel,
  needsYouModel,
  setupModel,
  shellView,
  sourcesModel,
  tailoringModel,
} from '@/test/fixtures';

const tabPaths = [
  ['/jobs/', 'Home'],
  ['/jobs/needs-you/', 'Needs You'],
  ['/jobs/applications/', 'Applications'],
  ['/jobs/companies/', 'Companies'],
  ['/jobs/setup/', 'Setup & Health'],
  ['/jobs/advanced/', 'Advanced'],
] as const;

function viewFor(url: URL): unknown {
  if (url.pathname.endsWith('/shell.json'))
    return shellView(url.searchParams.get('path') ?? '/jobs/');
  if (url.pathname === '/jobs/api/v1/meta') return metaModel();
  if (url.pathname === '/jobs/api/v1/home') return homeModel();
  if (url.pathname === '/jobs/api/v1/needs-you') return needsYouModel();
  if (url.pathname === '/jobs/api/v1/applications') return applicationsModel();
  if (/^\/jobs\/api\/v1\/applications\/[0-9a-f]{64}$/.test(url.pathname))
    return applicationDetailModel();
  if (url.pathname === '/jobs/api/v1/companies') return companiesModel();
  if (url.pathname === '/jobs/api/v1/setup') return setupModel();
  if (url.pathname === '/jobs/api/v1/diagnostics/sources')
    return sourcesModel();
  if (url.pathname === '/jobs/api/v1/diagnostics/tailoring')
    return tailoringModel();
  if (url.pathname === '/jobs/api/view/analytics.json') return analyticsModel();
  if (url.pathname === '/jobs/api/v1/activity') return activityModel();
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
    expect(screen.getByRole('status')).toHaveTextContent('Loading Home');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Home data could not be loaded.',
    );
  });

  it('renders six accessible navigation items with the badge and active page', async () => {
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
    expect(links[0]).toHaveAttribute('aria-current', 'page');
    expect(links[1]).not.toHaveAttribute('aria-current');
    expect(
      links[1]!.querySelector('.navigation-label-short'),
    ).toHaveTextContent('Needs');
    expect(links[1]).toHaveTextContent('2 open');
    expect(
      links[3]!.querySelector('.navigation-label-short'),
    ).toHaveTextContent('Companies');
    expect(
      links[4]!.querySelector('.navigation-label-short'),
    ).toHaveTextContent('Setup');
    expect(links[5]).toHaveClass('navigation-advanced');
    fetchMock.mockClear();
    fireEvent.touchStart(links[1]!);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('/jobs/api/v1/needs-you'),
        ),
      ).toBe(true),
    );
  });

  it('renders every top-level page through client navigation', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    installFetch();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('heading', { name: 'Home', level: 1 });
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });

    for (const [path, label] of tabPaths) {
      if (path !== '/jobs/') {
        await user.click(within(navigation).getByRole('link', { name: label }));
      }
      expect(
        await screen.findByRole('heading', { name: label, level: 1 }),
      ).toBeInTheDocument();
      expect(window.location.pathname).toBe(path);
      expect(document.title).toBe(`${label} | Jobs`);
    }
  });

  it('uses client routes and responds to browser back and forward', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    const fetchMock = installFetch();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('heading', { name: 'Home', level: 1 });
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });
    await user.click(
      within(navigation).getByRole('link', { name: 'Applications' }),
    );
    await screen.findByRole('heading', { name: 'Applications', level: 1 });
    expect(window.location.pathname).toBe('/jobs/applications/');
    expect(
      fetchMock.mock.calls.some(
        ([input]) =>
          String(input).includes('/jobs/applications/') &&
          !String(input).includes('/jobs/api/'),
      ),
    ).toBe(false);

    await act(async () => {
      window.history.back();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
    });
    await screen.findByRole('heading', { name: 'Home', level: 1 });
    expect(window.location.pathname).toBe('/jobs/');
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

  it('deep-links old dashboard URLs into Advanced without a 404', async () => {
    const fetchMock = installFetch();
    window.history.replaceState(
      {},
      '',
      '/jobs/analytics/?period=custom&start=2026-11-01&end=2026-11-16',
    );
    render(<App />);
    expect(
      await screen.findByRole('heading', { name: 'Advanced', level: 1 }),
    ).toBeInTheDocument();
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });
    expect(
      within(navigation)
        .getByRole('link', { name: 'Advanced' })
        .getAttribute('aria-current'),
    ).toBe('page');
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([input]) => {
          const text = String(input);
          return (
            text.includes('/jobs/api/view/analytics.json') &&
            text.includes('period=custom')
          );
        }),
      ).toBe(true),
    );
  });

  it('deep-links the old System health source anchor into Advanced sources', async () => {
    installFetch();
    window.history.replaceState({}, '', '/jobs/system-health/#source-queue');
    render(<App />);
    await screen.findByRole('heading', { name: 'Advanced', level: 1 });
    expect(document.getElementById('source-queue')).toBeInTheDocument();
    expect(screen.getByText('Submission records')).toBeInTheDocument();
  });

  it('shows cached content while revalidating and prefetches hovered routes', async () => {
    clearDashboardViewCache();
    window.history.replaceState({}, '', '/jobs/');
    let holdHome = false;
    const releaseHome: { current?: () => void } = {};
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), window.location.origin);
      if (
        holdHome &&
        url.pathname === '/jobs/api/v1/home' &&
        new Headers(init?.headers).has('If-None-Match')
      )
        return new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
          releaseHome.current = () => resolve(jsonResponse(url, 304));
        });
      if (new Headers(init?.headers).has('If-None-Match'))
        return Promise.resolve(jsonResponse(url, 304));
      return Promise.resolve(jsonResponse(url));
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('scrollTo', vi.fn());
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('heading', { name: 'Home', level: 1 });
    const navigation = screen.getByRole('navigation', {
      name: 'Dashboard pages',
    });
    const companiesLink = within(navigation).getByRole('link', {
      name: 'Companies',
    });
    await user.hover(companiesLink);
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('/jobs/api/v1/companies'),
        ),
      ).toBe(true);
    });

    await user.click(
      within(navigation).getByRole('link', { name: 'Applications' }),
    );
    await screen.findByRole('heading', { name: 'Applications', level: 1 });
    holdHome = true;
    await user.click(screen.getByRole('link', { name: 'Jobs, home' }));
    await screen.findByRole('heading', { name: 'Home', level: 1 });
    expect(releaseHome.current).toBeTypeOf('function');
    releaseHome.current?.();
  });
});
