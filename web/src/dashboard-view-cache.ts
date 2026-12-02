export type CachedView = {
  readonly value: unknown;
  readonly etag?: string;
  readonly lastModified?: string;
};

export const viewCache = new Map<string, CachedView>();
export const inFlightViews = new Map<string, Promise<unknown>>();
export const prefetchedRoutes = new Set<string>();

export function clearDashboardViewCache(): void {
  viewCache.clear();
  inFlightViews.clear();
  prefetchedRoutes.clear();
}
