/** True for absolute HTTP(S) links that leave the dashboard. */
export function isExternalHref(href: string): boolean {
  return /^https?:\/\//i.test(href);
}
