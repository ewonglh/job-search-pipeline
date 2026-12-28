import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/App';
import { ActionsProvider } from '@/components/dashboard/ActionsProvider';
import { AdvancedPage } from '@/components/dashboard/AdvancedPage';
import { ApplicationDetailPage } from '@/components/dashboard/ApplicationDetailPage';
import { CompaniesPage } from '@/components/dashboard/CompaniesPage';
import { NeedsYouPage } from '@/components/dashboard/NeedsYouPage';
import { SetupPage } from '@/components/dashboard/SetupPage';
import { clearDashboardViewCache } from '@/dashboard-view-cache';
import {
  activityActionsModel,
  activityModel,
  applicationDetailModel,
  companiesModel,
  enabledMetaModel,
  metaModel,
  needsYouModel,
  setupModel,
  shellView,
} from '@/test/fixtures';
import type { V1MetaViewModel, V1NeedsYouViewModel } from '@/types';

interface RecordedCall {
  readonly url: URL;
  readonly method: string;
  readonly headers: Headers;
  readonly body: Record<string, unknown> | null;
}

type Handler = (call: RecordedCall) => unknown;

function responseJson(value: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => value,
  };
}

function responseNonJson(status: number) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => {
      throw new SyntaxError('Unexpected token in non-JSON response');
    },
  };
}

function installFetch(handler?: Handler) {
  const calls: RecordedCall[] = [];
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'https://local.test');
      const headers = new Headers(init?.headers);
      let body: Record<string, unknown> | null = null;
      if (typeof init?.body === 'string' && init.body) {
        body = JSON.parse(init.body) as Record<string, unknown>;
      }
      const call: RecordedCall = {
        url,
        method: (init?.method ?? 'GET').toUpperCase(),
        headers,
        body,
      };
      calls.push(call);
      const handled = handler ? await handler(call) : undefined;
      if (handled !== undefined) return handled;
      if (url.pathname === '/jobs/api/v1/csrf') {
        return responseJson({ csrf_token: 'csrf-token-1' });
      }
      return responseJson({ ok: true, action: 'test' });
    },
  );
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('scrollTo', vi.fn());
  return { fetchMock, calls };
}

function postCalls(calls: readonly RecordedCall[]): RecordedCall[] {
  return calls.filter((call) => call.method === 'POST');
}

function renderWithActions(
  ui: ReactElement,
  meta: V1MetaViewModel = enabledMetaModel(),
) {
  const onRefresh = vi.fn();
  const rendered = render(
    <ActionsProvider meta={meta} onRefresh={onRefresh}>
      {ui}
    </ActionsProvider>,
  );
  return { ...rendered, onRefresh };
}

function detailWithQueue(status: string, prNumber = 7) {
  const base = applicationDetailModel();
  return {
    ...base,
    pr_number: prNumber,
    merge_ready: false,
    next_actions: [
      { id: 'drop', label: 'Drop', href: null },
      { id: 'retry', label: 'Retry', href: null },
    ],
    links: {
      ...base.links,
      pr: `https://github.com/example/resume/pull/${prNumber}`,
    },
    advanced: {
      ...base.advanced,
      attempt_state: status,
      queue_rows: [
        {
          ...base.advanced.queue_rows[0]!,
          status,
          attempt_state: status,
        },
      ],
    },
  };
}

function needsYouWithBlockedItem(): V1NeedsYouViewModel {
  return {
    items: [
      {
        id: 'ney-blocked',
        kind: 'blocked',
        severity: 'high',
        application_key: null,
        company: 'Acme & Co',
        role: 'Backend Intern',
        title: 'The form needs attention',
        plain_reason: 'The submission form was refused.',
        reason_code: 'challenge_page',
        since: '2026-12-27T09:00:00Z',
        age_label: '1 day old',
        primary_action: {
          id: 'open_posting',
          label: 'Open posting',
          href: null,
        },
        secondary_actions: [
          { id: 'retry', label: 'Retry', href: null },
          { id: 'drop', label: 'Drop', href: null },
        ],
        links: {
          application: null,
          posting: 'https://example.invalid/jobs/acme',
          pr: 'https://github.com/example/resume/pull/8',
        },
      },
    ],
    next_cursor: null,
    total: 1,
  };
}

afterEach(() => {
  clearDashboardViewCache();
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/jobs/');
});

describe('Read-only mode', () => {
  it('hides every mutation control and does not request a CSRF token', async () => {
    const { fetchMock } = installFetch();
    const meta = metaModel();
    const view = render(
      <ActionsProvider meta={meta} onRefresh={vi.fn()}>
        <NeedsYouPage model={needsYouModel()} kind="all" />
      </ActionsProvider>,
    );
    expect(
      screen.queryByRole('button', { name: 'Approve and merge PR' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Drop' })).toBeNull();
    view.unmount();

    render(
      <ActionsProvider meta={meta} onRefresh={vi.fn()}>
        <ApplicationDetailPage detail={detailWithQueue('blocked')} />
      </ActionsProvider>,
    );
    expect(screen.queryByRole('button', { name: 'Drop' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Mark sent' })).toBeNull();
    expect(
      screen.queryByRole('button', { name: /Approve and merge/ }),
    ).toBeNull();
    expect(
      screen.getByText('Suggested next step: Drop, Retry'),
    ).toBeInTheDocument();

    render(
      <ActionsProvider meta={meta} onRefresh={vi.fn()}>
        <CompaniesPage model={companiesModel()} />
      </ActionsProvider>,
    );
    expect(screen.queryByRole('button', { name: 'Hold company' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Release hold' })).toBeNull();

    render(
      <ActionsProvider meta={meta} onRefresh={vi.fn()}>
        <SetupPage model={setupModel()} />
      </ActionsProvider>,
    );
    expect(screen.queryByRole('button', { name: /Run now/ })).toBeNull();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/jobs/api/v1/csrf'),
      ),
    ).toBe(false);
  });

  it('keeps the Open review PR link when approve_merge is unavailable', async () => {
    installFetch();
    renderWithActions(
      <NeedsYouPage model={needsYouModel()} kind="all" />,
      enabledMetaModel({ approve_merge: false }),
    );
    expect(
      screen.queryByRole('button', { name: /Approve and merge/ }),
    ).toBeNull();
    const link = screen.getByRole('link', {
      name: 'Open review pull request',
    });
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    await waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.some(([input]) =>
            String(input).includes('/jobs/api/v1/csrf'),
          ),
      ).toBe(true),
    );
  });

  it('fails closed when detail merge_ready is missing', async () => {
    installFetch();
    renderWithActions(
      <ApplicationDetailPage
        detail={{ ...detailWithQueue('blocked'), merge_ready: undefined }}
      />,
      enabledMetaModel({ approve_merge: true }),
    );
    expect(
      screen.queryByRole('button', { name: /Approve and merge/ }),
    ).toBeNull();
    const link = screen.getByRole('link', {
      name: 'Open review pull request',
    });
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    await waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.some(([input]) =>
            String(input).includes('/jobs/api/v1/csrf'),
          ),
      ).toBe(true),
    );
  });
});

describe('Action API client headers and idempotency', () => {
  it('fetches CSRF and sends JSON, CSRF and fresh UUID Idempotency-Key headers', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <NeedsYouPage model={needsYouModel()} kind="all" />,
    );
    await waitFor(() =>
      expect(
        calls.some((call) => call.url.pathname === '/jobs/api/v1/csrf'),
      ).toBe(true),
    );
    await user.click(
      screen.getByRole('button', { name: 'Approve and merge PR' }),
    );
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading')).toHaveTextContent(
      'Approve and merge ready pull requests',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Approve and merge' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const first = postCalls(calls)[0]!;
    expect(first.url.pathname).toBe('/jobs/api/v1/pipeline/run');
    expect(first.headers.get('Content-Type')).toBe('application/json');
    expect(first.headers.get('X-CSRF-Token')).toBe('csrf-token-1');
    const firstKey = first.headers.get('Idempotency-Key');
    expect(firstKey).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    );
    expect(first.body).toEqual({ lane: 'automerge', apply: true });
    expect(
      await screen.findByText(
        'Automerge finished. Ready pull requests were merged.',
      ),
    ).toBeInTheDocument();
    expect(onRefresh).toHaveBeenCalledTimes(1);

    await user.click(
      screen.getByRole('button', { name: 'Approve and merge PR' }),
    );
    const secondDialog = screen.getByRole('dialog');
    await user.click(
      within(secondDialog).getByRole('button', { name: 'Approve and merge' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(2));
    const secondKey = postCalls(calls)[1]!.headers.get('Idempotency-Key');
    expect(secondKey).not.toBe(firstKey);
  });

  it('reuses the same Idempotency-Key only when retrying a failed network call', async () => {
    let attempts = 0;
    const { calls } = installFetch((call) => {
      if (call.method !== 'POST') return undefined;
      attempts += 1;
      if (attempts === 1) throw new TypeError('offline');
      return responseJson({ ok: true });
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <CompaniesPage model={companiesModel()} />,
    );
    await user.type(screen.getByLabelText('Company'), 'Netflix');
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const firstKey = postCalls(calls)[0]!.headers.get('Idempotency-Key');
    const alerts = await screen.findAllByRole('alert');
    expect(
      alerts.some((element) =>
        element.textContent?.includes('could not reach the server'),
      ),
    ).toBe(true);
    expect(onRefresh).not.toHaveBeenCalled();
    const retry = await screen.findByRole('button', {
      name: 'Retry request',
    });
    await user.click(retry);
    await waitFor(() => expect(postCalls(calls)).toHaveLength(2));
    expect(postCalls(calls)[1]!.headers.get('Idempotency-Key')).toBe(firstKey);
    expect(postCalls(calls)[1]!.body).toEqual({ company: 'Netflix' });
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('refetches the CSRF token and retries exactly once after a 403 csrf_failed', async () => {
    let csrfFetches = 0;
    let postAttempts = 0;
    const { calls } = installFetch((call) => {
      if (call.url.pathname === '/jobs/api/v1/csrf') {
        csrfFetches += 1;
        return responseJson({ csrf_token: `csrf-token-${csrfFetches}` });
      }
      if (call.method === 'POST') {
        postAttempts += 1;
        if (postAttempts === 1) {
          return responseJson(
            {
              ok: false,
              code: 'csrf_failed',
              message: 'The action security token was rejected.',
            },
            403,
          );
        }
        return responseJson({ ok: true, action: 'hold' });
      }
      return undefined;
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <CompaniesPage model={companiesModel()} />,
    );
    await user.type(screen.getByLabelText('Company'), 'Netflix');
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    expect(await screen.findByText('Put Netflix on hold.')).toBeInTheDocument();
    const posts = postCalls(calls);
    expect(posts).toHaveLength(2);
    expect(csrfFetches).toBe(2);
    expect(posts[0]!.headers.get('X-CSRF-Token')).toBe('csrf-token-1');
    expect(posts[1]!.headers.get('X-CSRF-Token')).toBe('csrf-token-2');
    expect(posts[1]!.headers.get('Idempotency-Key')).toBe(
      posts[0]!.headers.get('Idempotency-Key'),
    );
    expect(posts[1]!.body).toEqual({ company: 'Netflix' });
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('stops after one retry when a repeated 403 csrf_failed still fails', async () => {
    let csrfFetches = 0;
    const { calls } = installFetch((call) => {
      if (call.url.pathname === '/jobs/api/v1/csrf') {
        csrfFetches += 1;
        return responseJson({ csrf_token: `csrf-token-${csrfFetches}` });
      }
      if (call.method === 'POST') {
        return responseJson(
          {
            ok: false,
            code: 'csrf_failed',
            message: 'The action security token was rejected.',
          },
          403,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <CompaniesPage model={companiesModel()} />,
    );
    await user.type(screen.getByLabelText('Company'), 'Netflix');
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    const alerts = await screen.findAllByRole('alert');
    expect(
      alerts.some((element) =>
        element.textContent?.includes(
          'The action security token was rejected.',
        ),
      ),
    ).toBe(true);
    expect(postCalls(calls)).toHaveLength(2);
    expect(csrfFetches).toBe(2);
    expect(onRefresh).not.toHaveBeenCalled();
  });
});

describe('Application actions', () => {
  it('drops an application after confirmation and requires a note', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    const meta = enabledMetaModel({ approve_merge: false });
    const { onRefresh } = renderWithActions(
      <ApplicationDetailPage detail={detailWithQueue('blocked')} />,
      meta,
    );
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    let dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading')).toHaveTextContent(
      'Drop Acme & Co',
    );
    const confirm = within(dialog).getByRole('button', {
      name: 'Drop application',
    });
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(postCalls(calls)).toHaveLength(0);

    await user.click(screen.getByRole('button', { name: 'Drop' }));
    dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const post = postCalls(calls)[0]!;
    expect(post.url.pathname).toBe('/jobs/api/v1/applications/7/drop');
    expect(post.body).toEqual({ note: 'no longer interested' });
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Dropped Acme & Co application.',
    );
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('retries a failed queue row with an optional note', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    renderWithActions(
      <ApplicationDetailPage detail={detailWithQueue('failed')} />,
      enabledMetaModel({ approve_merge: false }),
    );
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Note (optional)'),
      'form fixed',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Retry application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const post = postCalls(calls)[0]!;
    expect(post.url.pathname).toBe('/jobs/api/v1/applications/7/retry');
    expect(post.body).toEqual({ note: 'form fixed' });
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Retrying Acme & Co application.',
    );
  });

  it('reconciles outcome_unknown as sent or not sent with an observation note', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <ApplicationDetailPage detail={detailWithQueue('outcome_unknown')} />,
      enabledMetaModel({ approve_merge: false }),
    );
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Mark sent' }));
    let dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Observation note (optional)'),
      'portal shows submitted confirmation 12345',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Mark as sent' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(postCalls(calls)[0]!.url.pathname).toBe(
      '/jobs/api/v1/applications/7/reconcile',
    );
    expect(postCalls(calls)[0]!.body).toEqual({
      outcome: 'sent',
      note: 'portal shows submitted confirmation 12345',
    });
    await screen.findByText('Marked Acme & Co application as sent.');

    await user.click(screen.getByRole('button', { name: 'Mark not sent' }));
    dialog = screen.getByRole('dialog');
    await user.click(
      within(dialog).getByRole('button', { name: 'Mark as not sent' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(2));
    expect(postCalls(calls)[1]!.url.pathname).toBe(
      '/jobs/api/v1/applications/7/reconcile',
    );
    expect(postCalls(calls)[1]!.body).toEqual({ outcome: 'not_sent' });
    expect(onRefresh).toHaveBeenCalledTimes(2);
  });

  it('shows Needs You drop and retry buttons from server actions', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    renderWithActions(
      <NeedsYouPage model={needsYouWithBlockedItem()} kind="all" />,
      enabledMetaModel({ approve_merge: false }),
    );
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'closed posting',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(postCalls(calls)[0]!.url.pathname).toBe(
      '/jobs/api/v1/applications/8/drop',
    );
    expect(postCalls(calls)[0]!.body).toEqual({ note: 'closed posting' });
  });

  it('ignores a double submit while the first request is in flight', async () => {
    const pending: { release?: (value: unknown) => void } = {};
    const { calls } = installFetch((call) => {
      if (call.method !== 'POST') return undefined;
      return new Promise((resolve) => {
        pending.release = resolve;
      });
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <ApplicationDetailPage detail={detailWithQueue('blocked')} />,
      enabledMetaModel({ approve_merge: false }),
    );
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    const form = dialog.querySelector('form') as HTMLFormElement;
    act(() => {
      form.dispatchEvent(
        new Event('submit', { bubbles: true, cancelable: true }),
      );
      form.dispatchEvent(
        new Event('submit', { bubbles: true, cancelable: true }),
      );
    });
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(
      within(dialog).getByRole('button', { name: 'Working…' }),
    ).toBeDisabled();
    expect(postCalls(calls)).toHaveLength(1);
    expect(pending.release).toBeTypeOf('function');
    pending.release?.(responseJson({ ok: true, action: 'drop' }));
    expect(
      await screen.findByText('Dropped Acme & Co application.'),
    ).toBeInTheDocument();
    expect(postCalls(calls)).toHaveLength(1);
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});

describe('Company hold and release actions', () => {
  it('holds a company and releases a hold with confirmation', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <CompaniesPage model={companiesModel()} />,
    );
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    expect(postCalls(calls)).toHaveLength(0);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Enter a company name.',
    );
    await user.type(screen.getByLabelText('Company'), 'TikTok');
    await user.type(
      screen.getByLabelText('Hold until (optional)'),
      '2027-01-01',
    );
    await user.type(
      screen.getByLabelText('Reason (optional)'),
      'campus cap until January',
    );
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(postCalls(calls)[0]!.url.pathname).toBe(
      '/jobs/api/v1/companies/hold',
    );
    expect(postCalls(calls)[0]!.body).toEqual({
      company: 'TikTok',
      until: '2027-01-01',
      reason: 'campus cap until January',
    });
    expect(await screen.findByText('Put TikTok on hold.')).toBeInTheDocument();
    expect(screen.getByLabelText('Company')).toHaveValue('');
    expect(screen.getByLabelText('Hold until (optional)')).toHaveValue('');
    expect(screen.getByLabelText('Reason (optional)')).toHaveValue('');

    const byteDanceRow = screen
      .getByText('ByteDance')
      .closest('li') as HTMLElement;
    await user.click(
      within(byteDanceRow).getByRole('button', { name: 'Release hold' }),
    );
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading')).toHaveTextContent(
      'Release hold on ByteDance?',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Release hold' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(2));
    expect(postCalls(calls)[1]!.url.pathname).toBe(
      '/jobs/api/v1/companies/unhold',
    );
    expect(postCalls(calls)[1]!.body).toEqual({ company: 'ByteDance' });
    expect(onRefresh).toHaveBeenCalledTimes(2);
  });

  it('keeps hold form values when the hold fails with a conflict', async () => {
    const { calls } = installFetch((call) => {
      if (call.method === 'POST') {
        return responseJson(
          {
            ok: false,
            code: 'state_changed',
            message: 'The company hold changed.',
          },
          409,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <CompaniesPage model={companiesModel()} />,
    );
    await user.type(screen.getByLabelText('Company'), 'TikTok');
    await user.type(
      screen.getByLabelText('Hold until (optional)'),
      '2027-01-01',
    );
    await user.type(
      screen.getByLabelText('Reason (optional)'),
      'campus cap until January',
    );
    await user.click(screen.getByRole('button', { name: 'Hold company' }));
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const alerts = await screen.findAllByRole('alert');
    expect(
      alerts.some((element) =>
        element.textContent?.includes('The page has been refreshed.'),
      ),
    ).toBe(true);
    expect(screen.getByLabelText('Company')).toHaveValue('TikTok');
    expect(screen.getByLabelText('Hold until (optional)')).toHaveValue(
      '2027-01-01',
    );
    expect(screen.getByLabelText('Reason (optional)')).toHaveValue(
      'campus cap until January',
    );
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});

describe('Setup lane actions', () => {
  it('shows Run now for each allowlisted lane and never Pause or Runs controls', async () => {
    const { calls } = installFetch();
    const user = userEvent.setup();
    renderWithActions(<SetupPage model={setupModel()} />);
    expect(
      screen.getByRole('heading', { name: 'Run a lane now' }),
    ).toBeInTheDocument();
    for (const lane of [
      'discover',
      'rank',
      'tailor',
      'automerge',
      'enqueue',
      'shadow-diff',
    ]) {
      expect(
        screen.getByRole('button', { name: `Run now: ${lane}` }),
      ).toBeInTheDocument();
    }
    expect(screen.queryByText(/pause/i)).toBeNull();
    expect(screen.queryByText(/^Runs$/)).toBeNull();
    expect(screen.queryByRole('button', { name: /resume/i })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Run now: discover' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading')).toHaveTextContent(
      'Run discover now?',
    );
    await user.click(within(dialog).getByRole('button', { name: 'Run now' }));
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(postCalls(calls)[0]!.url.pathname).toBe('/jobs/api/v1/pipeline/run');
    expect(postCalls(calls)[0]!.body).toEqual({ lane: 'discover' });
    expect(await screen.findByRole('status')).toHaveTextContent(
      'The discover lane finished.',
    );
  });
});

describe('Conflicts and errors', () => {
  it('shows an error toast and refreshes the page on 409 Conflict', async () => {
    const { calls } = installFetch((call) => {
      if (call.method === 'POST') {
        return responseJson(
          {
            ok: false,
            code: 'state_changed',
            message: 'The queue row changed since this page loaded.',
            hint: 'Refresh and try again.',
          },
          409,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <NeedsYouPage model={needsYouWithBlockedItem()} kind="all" />,
      enabledMetaModel({ approve_merge: false }),
    );
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const alerts = await screen.findAllByRole('alert');
    const conflict = alerts.find((element) =>
      element.textContent?.includes('The page has been refreshed.'),
    );
    expect(conflict).toHaveTextContent('That changed while you were working.');
    expect(conflict).toHaveTextContent('The page has been refreshed.');
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('does not duplicate the conflict sentence for non-JSON 409 responses', async () => {
    const { calls } = installFetch((call) => {
      if (call.method === 'POST') return responseNonJson(409);
      return undefined;
    });
    const user = userEvent.setup();
    const { onRefresh } = renderWithActions(
      <NeedsYouPage model={needsYouWithBlockedItem()} kind="all" />,
      enabledMetaModel({ approve_merge: false }),
    );
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    expect(
      await screen.findByText(
        'That changed while you were working. The page has been refreshed.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(
        'That changed while you were working. This changed while you were working.',
      ),
    ).toBeNull();
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('parses nested structured error responses into a plain error toast', async () => {
    const { calls } = installFetch((call) => {
      if (call.method === 'POST') {
        return responseJson(
          {
            ok: false,
            error: {
              code: 'validation_failed',
              message: 'Note must be at most 1000 characters.',
              hint: 'Shorten the note and try again.',
            },
          },
          400,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    renderWithActions(
      <ApplicationDetailPage detail={detailWithQueue('blocked')} />,
      enabledMetaModel({ approve_merge: false }),
    );
    await user.click(screen.getByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'too long note',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    const alerts = await screen.findAllByRole('alert');
    expect(
      alerts.some((element) =>
        element.textContent?.includes(
          'Note must be at most 1000 characters. Shorten the note and try again.',
        ),
      ),
    ).toBe(true);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('refreshes current page data through App after a 409', async () => {
    window.history.replaceState({}, '', '/jobs/needs-you/');
    let needsYouLoads = 0;
    installFetch((call) => {
      if (call.method === 'POST') {
        return responseJson(
          {
            ok: false,
            code: 'state_changed',
            message: 'The item changed.',
          },
          409,
        );
      }
      if (call.url.pathname === '/jobs/api/v1/meta') {
        return responseJson(enabledMetaModel({ approve_merge: false }), 200);
      }
      if (call.url.pathname.endsWith('/shell.json')) {
        return responseJson(shellView('/jobs/needs-you/'), 200);
      }
      if (call.url.pathname === '/jobs/api/v1/needs-you') {
        needsYouLoads += 1;
        return responseJson(
          needsYouLoads === 1
            ? needsYouWithBlockedItem()
            : { ...needsYouWithBlockedItem(), items: [], total: 0 },
          200,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    render(<App />);
    expect(
      await screen.findByRole('heading', { name: 'Needs You', level: 1 }),
    ).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    const conflictAlerts = await screen.findAllByRole('alert');
    expect(
      conflictAlerts.some((element) =>
        element.textContent?.includes('The page has been refreshed.'),
      ),
    ).toBe(true);
    await waitFor(() => expect(needsYouLoads).toBeGreaterThanOrEqual(2));
    expect(
      await screen.findByText(
        'Nothing needs you right now. New requests will show up here.',
      ),
    ).toBeInTheDocument();
  });

  it('refreshes current page data through App after a successful drop', async () => {
    window.history.replaceState({}, '', '/jobs/needs-you/');
    let needsYouLoads = 0;
    const { calls } = installFetch((call) => {
      if (call.method === 'POST') {
        return responseJson({ ok: true, action: 'drop' });
      }
      if (call.url.pathname === '/jobs/api/v1/meta') {
        return responseJson(enabledMetaModel({ approve_merge: false }), 200);
      }
      if (call.url.pathname.endsWith('/shell.json')) {
        return responseJson(shellView('/jobs/needs-you/'), 200);
      }
      if (call.url.pathname === '/jobs/api/v1/needs-you') {
        needsYouLoads += 1;
        return responseJson(
          needsYouLoads === 1
            ? needsYouWithBlockedItem()
            : { ...needsYouWithBlockedItem(), items: [], total: 0 },
          200,
        );
      }
      return undefined;
    });
    const user = userEvent.setup();
    render(<App />);
    expect(
      await screen.findByRole('heading', { name: 'Needs You', level: 1 }),
    ).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Drop' }));
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText('Why are you dropping it?'),
      'no longer interested',
    );
    await user.click(
      within(dialog).getByRole('button', { name: 'Drop application' }),
    );
    expect(
      await screen.findByText('Dropped Acme & Co application.'),
    ).toBeInTheDocument();
    await waitFor(() => expect(postCalls(calls)).toHaveLength(1));
    await waitFor(() => expect(needsYouLoads).toBeGreaterThanOrEqual(2));
    expect(
      await screen.findByText(
        'Nothing needs you right now. New requests will show up here.',
      ),
    ).toBeInTheDocument();
  });
});

describe('Activity audit view', () => {
  it('renders newest-first audit rows with time, actor, action, target, result and note', () => {
    render(
      <AdvancedPage
        payload={{ tab: 'activity', model: activityActionsModel() }}
      />,
    );
    expect(
      screen.getByRole('heading', { name: 'Action audit' }),
    ).toBeInTheDocument();
    const table = screen.getByRole('table');
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent('28 Dec 2026');
    expect(rows[1]).toHaveTextContent('owner@example.com');
    expect(rows[1]).toHaveTextContent('drop');
    expect(rows[1]).toHaveTextContent('11');
    expect(rows[1]).toHaveTextContent('Succeeded');
    expect(rows[1]).toHaveTextContent('not a fit');
    expect(rows[2]).toHaveTextContent('local');
    expect(rows[2]).toHaveTextContent('hold');
    expect(rows[2]).toHaveTextContent('TikTok');
    expect(rows[2]).toHaveTextContent('Failed');
    expect(rows[2]).toHaveTextContent('validation_failed');
    const actionsTab = screen.getByRole('link', { name: 'Actions' });
    expect(actionsTab).toHaveAttribute(
      'href',
      '/jobs/advanced/?tab=activity&type=action',
    );
  });

  it('handles an empty action audit cleanly', () => {
    render(
      <AdvancedPage
        payload={{
          tab: 'activity',
          model: { ...activityModel(), actions: [] },
        }}
      />,
    );
    expect(
      screen.getByText('No action audit entries yet.'),
    ).toBeInTheDocument();
  });
});
