const dateFormatter = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});

/** Format a tracker date or ISO timestamp as a plain day, or a fallback. */
export function formatDate(
  value: string | null | undefined,
  fallback = 'No date',
): string {
  if (typeof value !== 'string') return fallback;
  const text = value.trim();
  if (!text) return fallback;
  const date = /^\d{4}-\d{2}-\d{2}$/.test(text)
    ? new Date(`${text}T00:00:00Z`)
    : new Date(text);
  if (!Number.isFinite(date.getTime())) return fallback;
  return dateFormatter.format(date);
}
