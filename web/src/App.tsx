import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
} from 'react';
import { TopBar } from '@/components/shell/TopBar';
import { ApplicationDetailPage } from '@/components/dashboard/ApplicationDetailPage';
import { ApplicationsPage } from '@/components/dashboard/ApplicationsPage';
import { RunDetailPage } from '@/components/dashboard/RunDetailPage';
import {
  AnalyticsPage,
  RunsPage,
  SystemHealthPage,
  TailoringPage,
} from '@/components/dashboard/ReportingPages';
import { TodayPage } from '@/components/dashboard/TodayPage';
import { ThemeToggle } from '@/components/theme-toggle';
import {
  inFlightViews,
  prefetchedRoutes,
  viewCache,
  type CachedView,
} from '@/dashboard-view-cache';
import type {
  ApplicationDetailViewModel,
  ApplicationListViewModel,
  AnalyticsViewModel,
  RunsViewModel,
  RunDetailViewModel,
  ShellViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
  TodayViewModel,
} from '@/types';

type PageRoute =
  | { readonly page: 'today' }
  | { readonly page: 'applications' }
  | { readonly page: 'analytics' }
  | { readonly page: 'runs' }
  | { readonly page: 'tailoring' }
  | { readonly page: 'system-health' }
  | { readonly page: 'application-detail'; readonly key: string }
  | { readonly page: 'run-detail'; readonly key: string };

type AppLocation = {
  readonly pathname: string;
  readonly search: string;
  readonly hash: string;
};

type LoadState =
  | { readonly status: 'loading' }
  | { readonly status: 'error' }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'today';
      readonly today: TodayViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'applications';
      readonly applications: ApplicationListViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'application-detail';
      readonly detail: ApplicationDetailViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'run-detail';
      readonly detail: RunDetailViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'analytics';
      readonly analytics: AnalyticsViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'tailoring';
      readonly tailoring: TailoringViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'runs';
      readonly runs: RunsViewModel;
      readonly shell: ShellViewModel;
    }
  | {
      readonly status: 'ready';
      readonly routeKey: string;
      readonly page: 'system-health';
      readonly health: SystemHealthViewModel;
      readonly shell: ShellViewModel;
    };

type ReadyState = Exclude<LoadState, { readonly status: 'loading' | 'error' }>;

type RouteRequest = {
  readonly route: PageRoute;
  readonly routeKey: string;
  readonly pageUrl: string;
  readonly shellUrl: string;
};

const tabPaths = [
  '/jobs/',
  '/jobs/applications/',
  '/jobs/analytics/',
  '/jobs/runs/',
  '/jobs/tailoring/',
  '/jobs/system-health/',
] as const;

const pageLabels: Record<PageRoute['page'], string> = {
  today: 'Today',
  applications: 'Applications',
  analytics: 'Analytics',
  runs: 'Runs',
  tailoring: 'Tailoring',
  'system-health': 'System health',
  'application-detail': 'Application details',
  'run-detail': 'Run details',
};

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

function resolveRoute(pathname: string): PageRoute {
  const runDetail = /^\/jobs\/runs\/([0-9a-f]{64})\/?$/.exec(pathname);
  if (runDetail) return { page: 'run-detail', key: runDetail[1]! };
  const detail = /^\/jobs\/applications\/([0-9a-f]{64})\/?$/.exec(
    pathname,
  );
  if (detail) return { page: 'application-detail', key: detail[1]! };
  if (/^\/jobs\/applications\/?$/.test(pathname))
    return { page: 'applications' };
  if (/^\/jobs\/analytics\/?$/.test(pathname))
    return { page: 'analytics' };
  if (/^\/jobs\/runs\/?$/.test(pathname)) return { page: 'runs' };
  if (/^\/jobs\/tailoring\/?$/.test(pathname))
    return { page: 'tailoring' };
  if (/^\/jobs\/system-health\/?$/.test(pathname))
    return { page: 'system-health' };
  return { page: 'today' };
}

function isDashboardPath(pathname: string): boolean {
  return (
    /^\/jobs\/?$/.test(pathname) ||
    /^\/jobs\/(applications|analytics|runs|tailoring|system-health)\/?$/.test(
      pathname,
    ) ||
    /^\/jobs\/applications\/[0-9a-f]{64}\/?$/.test(pathname) ||
    /^\/jobs\/runs\/[0-9a-f]{64}\/?$/.test(pathname)
  );
}

function routeRequest(
  location: Pick<AppLocation, 'pathname' | 'search'>,
): RouteRequest {
  const route = resolveRoute(location.pathname);
  let pageUrl: string;

  if (route.page === 'run-detail') {
    const query = new URLSearchParams({ key: route.key });
    pageUrl = `/jobs/api/view/run.json?${query.toString()}`;
  } else if (route.page === 'application-detail') {
    const query = new URLSearchParams({ key: route.key });
    const from = new URLSearchParams(location.search).get('from');
    if (from) query.set('from', from);
    pageUrl = `/jobs/api/view/application.json?${query.toString()}`;
  } else if (route.page === 'applications') {
    pageUrl = `/jobs/api/view/applications.json${location.search}`;
  } else if (route.page === 'analytics') {
    pageUrl = `/jobs/api/view/analytics.json${location.search}`;
  } else if (route.page === 'runs') {
    pageUrl = `/jobs/api/view/runs.json${location.search}`;
  } else if (route.page === 'tailoring') {
    pageUrl = '/jobs/api/view/tailoring.json';
  } else if (route.page === 'system-health') {
    pageUrl = '/jobs/api/view/system-health.json';
  } else {
    pageUrl = '/jobs/api/view/today.json';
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
  if (route.page === 'run-detail')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      detail: view as RunDetailViewModel,
      shell,
    };
  if (route.page === 'application-detail')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      detail: view as ApplicationDetailViewModel,
      shell,
    };
  if (route.page === 'applications')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      applications: view as ApplicationListViewModel,
      shell,
    };
  if (route.page === 'analytics')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      analytics: view as AnalyticsViewModel,
      shell,
    };
  if (route.page === 'runs')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      runs: view as RunsViewModel,
      shell,
    };
  if (route.page === 'tailoring')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      tailoring: view as TailoringViewModel,
      shell,
    };
  if (route.page === 'system-health')
    return {
      status: 'ready',
      page: route.page,
      routeKey: key,
      health: view as SystemHealthViewModel,
      shell,
    };
  return {
    status: 'ready',
    page: 'today',
    routeKey: key,
    today: view as TodayViewModel,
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
  if (left.page === 'today' && right.page === 'today')
    return left.today === right.today;
  if (left.page === 'applications' && right.page === 'applications')
    return left.applications === right.applications;
  if (left.page === 'application-detail' && right.page === 'application-detail')
    return left.detail === right.detail;
  if (left.page === 'run-detail' && right.page === 'run-detail')
    return left.detail === right.detail;
  if (left.page === 'analytics' && right.page === 'analytics')
    return left.analytics === right.analytics;
  if (left.page === 'runs' && right.page === 'runs')
    return left.runs === right.runs;
  if (left.page === 'tailoring' && right.page === 'tailoring')
    return left.tailoring === right.tailoring;
  return (
    left.page === 'system-health' &&
    right.page === 'system-health' &&
    left.health === right.health
  );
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
  }, [request, currentKey, retryCount]);

  useEffect(() => {
    if (!isCurrentReady || didPrefetchTabs.current) return;
    didPrefetchTabs.current = true;
    const currentTab =
      request.route.page === 'application-detail'
        ? 'applications'
        : request.route.page === 'run-detail'
          ? 'runs'
          : request.route.page;
    const run = () => {
      for (const path of tabPaths) {
        const nextRoute = resolveRoute(path).page;
        if (nextRoute === currentTab) continue;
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

  return (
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
            {request.route.page === 'today'
              ? 'Today data could not be loaded.'
              : `${pageLabel} data could not be loaded.`}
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
      ) : state.page === 'today' ? (
        <TodayPage today={state.today} />
      ) : state.page === 'run-detail' ? (
        <RunDetailPage detail={state.detail} />
      ) : state.page === 'applications' ? (
        <ApplicationsPage model={state.applications} />
      ) : state.page === 'analytics' ? (
        <AnalyticsPage model={state.analytics} />
      ) : state.page === 'tailoring' ? (
        <TailoringPage model={state.tailoring} />
      ) : state.page === 'runs' ? (
        <RunsPage model={state.runs} />
      ) : state.page === 'system-health' ? (
        <SystemHealthPage model={state.health} />
      ) : (
        <ApplicationDetailPage detail={state.detail} />
      )}
    </div>
  );
}
