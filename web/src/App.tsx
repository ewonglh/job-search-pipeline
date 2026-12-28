import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
} from 'react';
import { TopBar } from '@/components/shell/TopBar';
import {
  AdvancedPage,
  type AdvancedPayload,
  type AdvancedTab,
} from '@/components/dashboard/AdvancedPage';
import { ApplicationDetailPage } from '@/components/dashboard/ApplicationDetailPage';
import { ApplicationsPage } from '@/components/dashboard/ApplicationsPage';
import { CompaniesPage } from '@/components/dashboard/CompaniesPage';
import { HomePage } from '@/components/dashboard/HomePage';
import { NeedsYouPage } from '@/components/dashboard/NeedsYouPage';
import { SetupPage } from '@/components/dashboard/SetupPage';
import { ActionsProvider } from '@/components/dashboard/ActionsProvider';
import { ThemeToggle } from '@/components/theme-toggle';
import {
  inFlightViews,
  prefetchedRoutes,
  viewCache,
  type CachedView,
} from '@/dashboard-view-cache';
import type {
  AnalyticsViewModel,
  ShellViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
  V1ActivityViewModel,
  V1ApplicationDetailViewModel,
  V1ApplicationsViewModel,
  V1CompaniesViewModel,
  V1HomeViewModel,
  V1MetaViewModel,
  V1NeedsYouViewModel,
  V1SetupViewModel,
} from '@/types';

type PageRoute =
  | { readonly page: 'home' }
  | { readonly page: 'needs-you' }
  | { readonly page: 'applications' }
  | { readonly page: 'application-detail'; readonly key: string }
  | { readonly page: 'companies' }
  | { readonly page: 'setup' }
  | { readonly page: 'advanced'; readonly tab: AdvancedTab };

type AppLocation = {
  readonly pathname: string;
  readonly search: string;
  readonly hash: string;
};

type ReadyState =
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'home';
      readonly home: V1HomeViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'needs-you';
      readonly model: V1NeedsYouViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'applications';
      readonly model: V1ApplicationsViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'application-detail';
      readonly detail: V1ApplicationDetailViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'companies';
      readonly model: V1CompaniesViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'setup';
      readonly model: V1SetupViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'advanced';
      readonly payload: AdvancedPayload;
      readonly shell: ShellViewModel;
    };

type LoadState =
  { readonly status: 'loading' } | { readonly status: 'error' } | ReadyState;

type RouteRequest = {
  readonly route: PageRoute;
  readonly routeKey: string;
  readonly pageUrl: string;
  readonly shellUrl: string;
};

const tabPaths = [
  '/jobs/',
  '/jobs/needs-you/',
  '/jobs/applications/',
  '/jobs/companies/',
  '/jobs/setup/',
  '/jobs/advanced/',
] as const;

const pageLabels: Record<PageRoute['page'], string> = {
  home: 'Home',
  'needs-you': 'Needs You',
  applications: 'Applications',
  'application-detail': 'Application details',
  companies: 'Companies',
  setup: 'Setup & Health',
  advanced: 'Advanced',
};

const advancedTabs: readonly AdvancedTab[] = [
  'sources',
  'tailoring',
  'analytics',
  'activity',
];

function readLocation(): AppLocation {
  return {
    pathname: window.location.pathname,
    search: window.location.search,
    hash: window.location.hash,
  };
}

function routeKey(location: Pick<AppLocation, 'pathname' | 'search'>): string {
  return `${location.pathname}${location.search}`;
}

function resolveRoute(pathname: string, search: string): PageRoute {
  const detail = /^\/jobs\/applications\/([0-9a-f]{64})\/?$/.exec(pathname);
  if (detail) return { page: 'application-detail', key: detail[1]! };
  if (/^\/jobs\/applications\/?$/.test(pathname))
    return { page: 'applications' };
  if (/^\/jobs\/needs-you\/?$/.test(pathname)) return { page: 'needs-you' };
  if (/^\/jobs\/companies\/?$/.test(pathname)) return { page: 'companies' };
  if (/^\/jobs\/setup\/?$/.test(pathname)) return { page: 'setup' };
  if (/^\/jobs\/system-health\/?$/.test(pathname))
    return { page: 'advanced', tab: 'sources' };
  if (/^\/jobs\/tailoring\/?$/.test(pathname))
    return { page: 'advanced', tab: 'tailoring' };
  if (/^\/jobs\/analytics\/?$/.test(pathname))
    return { page: 'advanced', tab: 'analytics' };
  if (/^\/jobs\/advanced\/?$/.test(pathname)) {
    const requested = new URLSearchParams(search).get('tab');
    const tab = advancedTabs.find((candidate) => candidate === requested);
    return { page: 'advanced', tab: tab ?? 'sources' };
  }
  return { page: 'home' };
}

function isDashboardPath(pathname: string): boolean {
  return (
    /^\/jobs\/?$/.test(pathname) ||
    /^\/jobs\/(home|needs-you|applications|companies|setup|advanced|analytics|tailoring|system-health)\/?$/.test(
      pathname,
    ) ||
    /^\/jobs\/applications\/[0-9a-f]{64}\/?$/.test(pathname)
  );
}

function copyParams(
  search: string,
  keys: readonly string[],
  drop?: string,
): string {
  const source = new URLSearchParams(search);
  const target = new URLSearchParams();
  for (const key of keys) {
    const value = source.get(key);
    if (value !== null && key !== drop) target.set(key, value);
  }
  const query = target.toString();
  return query ? `?${query}` : '';
}

function routeRequest(
  location: Pick<AppLocation, 'pathname' | 'search'>,
): RouteRequest {
  const route = resolveRoute(location.pathname, location.search);
  let pageUrl: string;

  if (route.page === 'application-detail') {
    pageUrl = `/jobs/api/v1/applications/${route.key}`;
  } else if (route.page === 'applications') {
    pageUrl = `/jobs/api/v1/applications${location.search}`;
  } else if (route.page === 'needs-you') {
    pageUrl = `/jobs/api/v1/needs-you${location.search}`;
  } else if (route.page === 'companies') {
    pageUrl = `/jobs/api/v1/companies${location.search}`;
  } else if (route.page === 'setup') {
    pageUrl = '/jobs/api/v1/setup';
  } else if (route.page === 'advanced') {
    if (route.tab === 'sources') {
      pageUrl = '/jobs/api/v1/diagnostics/sources';
    } else if (route.tab === 'tailoring') {
      pageUrl = '/jobs/api/v1/diagnostics/tailoring';
    } else if (route.tab === 'analytics') {
      pageUrl = `/jobs/api/view/analytics.json${copyParams(
        location.search,
        ['period', 'start', 'end', 'metric', 'from', 'to', 'company'],
        'tab',
      )}`;
    } else {
      pageUrl = `/jobs/api/v1/activity${copyParams(
        location.search,
        ['type', 'since', 'cursor'],
        'tab',
      )}`;
    }
  } else {
    pageUrl = '/jobs/api/v1/home';
  }

  const shellQuery = new URLSearchParams({ path: location.pathname });
  return {
    route,
    routeKey: routeKey(location),
    pageUrl,
    shellUrl: `/jobs/api/view/shell.json?${shellQuery.toString()}`,
  };
}

async function requestJson<T>(url: string): Promise<T> {
  let request = inFlightViews.get(url);
  if (!request) {
    const cached = viewCache.get(url);
    const headers = new Headers({ Accept: 'application/json' });
    if (cached?.etag) headers.set('If-None-Match', cached.etag);
    if (cached?.lastModified)
      headers.set('If-Modified-Since', cached.lastModified);
    request = fetch(url, {
      cache: 'no-store',
      headers,
    })
      .then((response) => {
        if (response.status === 304) {
          if (!cached) throw new Error('Dashboard view cache is missing.');
          return cached.value;
        }
        if (!response.ok) throw new Error('Dashboard view request failed.');
        return response.json().then((value: unknown) => {
          const sameValue =
            cached !== undefined &&
            JSON.stringify(cached.value) === JSON.stringify(value);
          const next: CachedView = {
            value: sameValue ? cached.value : value,
            ...(response.headers.get('ETag')
              ? { etag: response.headers.get('ETag')! }
              : {}),
            ...(response.headers.get('Last-Modified')
              ? { lastModified: response.headers.get('Last-Modified')! }
              : {}),
          };
          viewCache.set(url, next);
          return next.value;
        });
      })
      .finally(() => inFlightViews.delete(url));
    inFlightViews.set(url, request);
  }
  return request as Promise<T>;
}

function prefetchJson(url: string): void {
  void requestJson<unknown>(url).catch(() => undefined);
}

function readyState(
  request: RouteRequest,
  view: unknown,
  shell: ShellViewModel,
): ReadyState {
  const { route, routeKey: key } = request;
  if (route.page === 'application-detail')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      detail: view as V1ApplicationDetailViewModel,
      shell,
    };
  if (route.page === 'applications')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      model: view as V1ApplicationsViewModel,
      shell,
    };
  if (route.page === 'needs-you')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      model: view as V1NeedsYouViewModel,
      shell,
    };
  if (route.page === 'companies')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      model: view as V1CompaniesViewModel,
      shell,
    };
  if (route.page === 'setup')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      model: view as V1SetupViewModel,
      shell,
    };
  if (route.page === 'advanced') {
    let payload: AdvancedPayload;
    if (route.tab === 'sources') {
      payload = { tab: 'sources', model: view as SystemHealthViewModel };
    } else if (route.tab === 'tailoring') {
      payload = { tab: 'tailoring', model: view as TailoringViewModel };
    } else if (route.tab === 'analytics') {
      payload = { tab: 'analytics', model: view as AnalyticsViewModel };
    } else {
      payload = { tab: 'activity', model: view as V1ActivityViewModel };
    }
    return { status: 'ready', page: route.page, routeKey: key, payload, shell };
  }
  return {
    status: 'ready',
    page: 'home',
    routeKey: key,
    home: view as V1HomeViewModel,
    shell,
  };
}

function readyFromCache(request: RouteRequest): ReadyState | null {
  if (!viewCache.has(request.pageUrl) || !viewCache.has(request.shellUrl))
    return null;
  return readyState(
    request,
    viewCache.get(request.pageUrl)!.value,
    viewCache.get(request.shellUrl)!.value as ShellViewModel,
  );
}

function sameReadyData(left: ReadyState | null, right: ReadyState): boolean {
  if (!left || left.routeKey !== right.routeKey || left.page !== right.page)
    return false;
  if (left.shell !== right.shell) return false;
  switch (left.page) {
    case 'home':
      return right.page === 'home' && left.home === right.home;
    case 'needs-you':
      return right.page === 'needs-you' && left.model === right.model;
    case 'applications':
      return right.page === 'applications' && left.model === right.model;
    case 'application-detail':
      return (
        right.page === 'application-detail' && left.detail === right.detail
      );
    case 'companies':
      return right.page === 'companies' && left.model === right.model;
    case 'setup':
      return right.page === 'setup' && left.model === right.model;
    case 'advanced':
      return (
        right.page === 'advanced' &&
        left.payload.tab === right.payload.tab &&
        left.payload.model === right.payload.model
      );
  }
}

function formUrl(form: HTMLFormElement): URL | null {
  if ((form.method || 'get').toLowerCase() !== 'get') return null;
  const url = new URL(
    form.action || window.location.href,
    window.location.href,
  );
  if (url.origin !== window.location.origin || !isDashboardPath(url.pathname))
    return null;

  const query = new URLSearchParams();
  new FormData(form).forEach((value, name) => {
    if (typeof value === 'string') query.append(name, value);
  });
  url.search = query.toString();
  return url;
}

function prefetchLocation(location: AppLocation): void {
  const request = routeRequest(location);
  if (prefetchedRoutes.has(request.routeKey)) return;
  prefetchedRoutes.add(request.routeKey);
  prefetchJson(request.pageUrl);
  prefetchJson(request.shellUrl);
}

export function App() {
  const [location, setLocation] = useState<AppLocation>(readLocation);
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [loadingKey, setLoadingKey] = useState<string | null>(null);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const [retryCount, setRetryCount] = useState(0);
  const [refreshCount, setRefreshCount] = useState(0);
  const [meta, setMeta] = useState<V1MetaViewModel | null>(null);
  const [isTransitionPending, startTransition] = useTransition();
  const loadSequence = useRef(0);
  const didPrefetchTabs = useRef(false);
  const pendingScrollRestore = useRef<number | null>(null);
  const prefetchTimer = useRef<number | null>(null);

  const request = useMemo(
    () =>
      routeRequest({
        pathname: location.pathname,
        search: location.search,
      }),
    [location.pathname, location.search],
  );
  const currentKey = request.routeKey;
  const pageLabel = pageLabels[request.route.page];
  const isCurrentReady =
    state.status === 'ready' && state.routeKey === currentKey;

  useEffect(() => {
    document.title = `${pageLabel} | Jobs`;
  }, [pageLabel]);

  useEffect(() => {
    let active = true;
    void requestJson<V1MetaViewModel>('/jobs/api/v1/meta')
      .then((value) => {
        if (active) setMeta(value);
      })
      .catch(() => {
        if (active) setMeta(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const refreshCurrentView = useCallback(() => {
    viewCache.delete(request.pageUrl);
    viewCache.delete(request.shellUrl);
    setErrorKey(null);
    setRefreshCount((count) => count + 1);
  }, [request]);

  const navigate = useCallback(
    (url: URL) => {
      if (!isDashboardPath(url.pathname)) return;
      const nextHref = `${url.pathname}${url.search}${url.hash}`;
      const currentHref = `${window.location.pathname}${window.location.search}${window.location.hash}`;
      if (nextHref === currentHref) return;

      const nextRouteKey = `${url.pathname}${url.search}`;
      window.history.replaceState(
        { ...(window.history.state ?? {}), scrollY: window.scrollY },
        '',
        currentHref,
      );
      window.history.pushState({ scrollY: 0 }, '', nextHref);
      pendingScrollRestore.current = null;
      setErrorKey(null);
      setLoadingKey(nextRouteKey);
      setLocation(readLocation());
      if (nextRouteKey !== currentKey && !url.hash) window.scrollTo(0, 0);
    },
    [currentKey],
  );

  useEffect(() => {
    const onPopState = (event: PopStateEvent) => {
      const scrollY = Number(
        (event.state as { readonly scrollY?: unknown } | null)?.scrollY,
      );
      pendingScrollRestore.current = Number.isFinite(scrollY)
        ? Math.max(0, scrollY)
        : 0;
      setErrorKey(null);
      const nextLocation = readLocation();
      setLoadingKey(routeKey(nextLocation));
      setLocation(nextLocation);
    };
    const onHashChange = () => setLocation(readLocation());

    window.history.replaceState(
      { ...(window.history.state ?? {}), scrollY: window.scrollY },
      '',
      window.location.href,
    );
    const oldRestoration = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
    window.addEventListener('popstate', onPopState);
    window.addEventListener('hashchange', onHashChange);
    return () => {
      window.history.scrollRestoration = oldRestoration;
      window.removeEventListener('popstate', onPopState);
      window.removeEventListener('hashchange', onHashChange);
    };
  }, []);

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey ||
        !(event.target instanceof Element)
      )
        return;
      const anchor = event.target.closest<HTMLAnchorElement>('a[href]');
      if (
        !anchor ||
        anchor.hasAttribute('download') ||
        (anchor.target && anchor.target !== '_self')
      )
        return;
      const url = new URL(anchor.href, window.location.href);
      if (
        url.origin !== window.location.origin ||
        !isDashboardPath(url.pathname)
      )
        return;
      if (
        url.pathname === window.location.pathname &&
        url.search === window.location.search &&
        url.hash !== window.location.hash
      )
        return;

      event.preventDefault();
      navigate(url);
    };

    const prefetchAnchor = (event: Event) => {
      if (!(event.target instanceof Element)) return;
      const anchor = event.target.closest<HTMLAnchorElement>('a[href]');
      if (!anchor) return;
      const url = new URL(anchor.href, window.location.href);
      if (
        url.origin === window.location.origin &&
        isDashboardPath(url.pathname)
      )
        prefetchLocation({
          pathname: url.pathname,
          search: url.search,
          hash: url.hash,
        });
    };

    const prefetchForm = (event: Event) => {
      if (!(event.target instanceof Element)) return;
      const form = event.target.closest<HTMLFormElement>('form[method="get"]');
      const url = form ? formUrl(form) : null;
      if (url)
        prefetchLocation({
          pathname: url.pathname,
          search: url.search,
          hash: url.hash,
        });
    };

    const onSubmit = (event: SubmitEvent) => {
      if (event.defaultPrevented) return;
      if (!(event.target instanceof HTMLFormElement)) return;
      const url = formUrl(event.target);
      if (!url) return;
      event.preventDefault();
      navigate(url);
    };

    const onInput = (event: Event) => {
      if (!(event.target instanceof Element)) return;
      const form = event.target.closest<HTMLFormElement>('form[method="get"]');
      if (!form) return;
      if (prefetchTimer.current !== null)
        window.clearTimeout(prefetchTimer.current);
      prefetchTimer.current = window.setTimeout(() => {
        const url = formUrl(form);
        if (url)
          prefetchLocation({
            pathname: url.pathname,
            search: url.search,
            hash: url.hash,
          });
      }, 300);
    };

    document.addEventListener('click', onClick);
    document.addEventListener('pointerover', prefetchAnchor);
    document.addEventListener('focusin', prefetchAnchor);
    document.addEventListener('touchstart', prefetchAnchor, { passive: true });
    document.addEventListener('pointerover', prefetchForm);
    document.addEventListener('focusin', prefetchForm);
    document.addEventListener('touchstart', prefetchForm, { passive: true });
    document.addEventListener('change', prefetchForm);
    document.addEventListener('input', onInput);
    document.addEventListener('submit', onSubmit);
    return () => {
      document.removeEventListener('click', onClick);
      document.removeEventListener('pointerover', prefetchAnchor);
      document.removeEventListener('focusin', prefetchAnchor);
      document.removeEventListener('touchstart', prefetchAnchor);
      document.removeEventListener('pointerover', prefetchForm);
      document.removeEventListener('focusin', prefetchForm);
      document.removeEventListener('touchstart', prefetchForm);
      document.removeEventListener('change', prefetchForm);
      document.removeEventListener('input', onInput);
      document.removeEventListener('submit', onSubmit);
      if (prefetchTimer.current !== null)
        window.clearTimeout(prefetchTimer.current);
    };
  }, [navigate]);

  useEffect(() => {
    const loadId = ++loadSequence.current;
    const cached = readyFromCache(request);
    if (cached) startTransition(() => setState(cached));

    void Promise.all([
      requestJson<unknown>(request.pageUrl),
      requestJson<ShellViewModel>(request.shellUrl),
    ])
      .then(([view, shell]) => {
        if (loadSequence.current !== loadId) return;
        const next = readyState(request, view, shell);
        if (!sameReadyData(cached, next)) startTransition(() => setState(next));
        setErrorKey(null);
        setLoadingKey(null);
      })
      .catch(() => {
        if (loadSequence.current !== loadId) return;
        setLoadingKey(null);
        setErrorKey(currentKey);
        setState((previous) =>
          previous.status === 'loading' ? { status: 'error' } : previous,
        );
      });

    return () => {
      if (loadSequence.current === loadId) loadSequence.current += 1;
    };
  }, [request, currentKey, retryCount, refreshCount]);

  useEffect(() => {
    if (!isCurrentReady || didPrefetchTabs.current) return;
    didPrefetchTabs.current = true;
    const currentTabPath =
      request.route.page === 'application-detail'
        ? '/jobs/applications/'
        : request.route.page === 'advanced'
          ? '/jobs/advanced/'
          : request.route.page === 'needs-you'
            ? '/jobs/needs-you/'
            : request.route.page === 'companies'
              ? '/jobs/companies/'
              : request.route.page === 'setup'
                ? '/jobs/setup/'
                : '/jobs/';
    const run = () => {
      for (const path of tabPaths) {
        if (path === currentTabPath) continue;
        prefetchLocation({ pathname: path, search: '', hash: '' });
      }
    };
    const idleWindow = window as Window & {
      requestIdleCallback?: (
        callback: () => void,
        options?: { readonly timeout: number },
      ) => number;
      cancelIdleCallback?: (handle: number) => void;
    };
    if (idleWindow.requestIdleCallback) {
      const handle = idleWindow.requestIdleCallback(run, { timeout: 1800 });
      return () => idleWindow.cancelIdleCallback?.(handle);
    }
    const handle = window.setTimeout(run, 800);
    return () => window.clearTimeout(handle);
  }, [isCurrentReady, request.route.page]);

  useEffect(() => {
    if (!isCurrentReady) return;
    const frame = window.requestAnimationFrame(() => {
      if (location.hash) {
        const target = document.getElementById(
          decodeURIComponent(location.hash.slice(1)),
        );
        if (target instanceof HTMLDetailsElement) target.open = true;
        target?.scrollIntoView?.({ block: 'start' });
        return;
      }
      if (pendingScrollRestore.current !== null) {
        const scrollY = pendingScrollRestore.current;
        pendingScrollRestore.current = null;
        window.scrollTo(0, scrollY);
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [isCurrentReady, location.hash, currentKey]);

  const showProgress =
    state.status === 'ready' &&
    (!isCurrentReady || loadingKey === currentKey || isTransitionPending);
  const showRouteError = state.status === 'ready' && errorKey === currentKey;
  const needKind = new URLSearchParams(location.search).get('kind') ?? 'all';

  return (
    <ActionsProvider meta={meta} onRefresh={refreshCurrentView}>
      <div className="app-shell">
        {showProgress ? (
          <div className="page-load-progress" aria-hidden="true">
            <span />
          </div>
        ) : null}
        {showRouteError ? (
          <div className="page-load-error" role="alert">
            <span>{pageLabel} data could not be loaded.</span>
            <button
              type="button"
              onClick={() => {
                setErrorKey(null);
                setLoadingKey(currentKey);
                setRetryCount((count) => count + 1);
              }}
            >
              Retry
            </button>
          </div>
        ) : null}
        {state.status === 'ready' ? (
          <TopBar shell={state.shell} />
        ) : (
          <header className="topbar">
            <div className="topbar-inner fallback-topbar">
              <a className="app-mark" href="/jobs/" aria-label="Jobs, home">
                <span aria-hidden="true">J</span>
                <span>Jobs</span>
              </a>
              <ThemeToggle />
            </div>
          </header>
        )}
        {state.status === 'loading' ? (
          <main className="page-content" id="main">
            <p role="status" className="load-message">
              Loading {pageLabel}…
            </p>
          </main>
        ) : state.status === 'error' ? (
          <main className="page-content" id="main">
            <p role="alert" className="error-message">
              {pageLabel} data could not be loaded.
            </p>
            <button
              type="button"
              onClick={() => {
                setLoadingKey(currentKey);
                setRetryCount((count) => count + 1);
              }}
            >
              Retry
            </button>
          </main>
        ) : state.page === 'home' ? (
          <HomePage home={state.home} />
        ) : state.page === 'applications' ? (
          <ApplicationsPage model={state.model} />
        ) : state.page === 'needs-you' ? (
          <NeedsYouPage model={state.model} kind={needKind} />
        ) : state.page === 'companies' ? (
          <CompaniesPage model={state.model} />
        ) : state.page === 'setup' ? (
          <SetupPage model={state.model} />
        ) : state.page === 'advanced' ? (
          <AdvancedPage payload={state.payload} />
        ) : (
          <ApplicationDetailPage detail={state.detail} />
        )}
      </div>
    </ActionsProvider>
  );
}
