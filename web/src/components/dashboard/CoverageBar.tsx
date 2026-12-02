import { cn } from '@/lib/utils';

export interface CoverageBarProps {
  readonly right: number;
  readonly wrong: number;
  readonly notAttempted: number;
  /** Counts beside the bar. A row that words its own counts turns them off. */
  readonly legend?: boolean;
}

function share(part: number, total: number): string {
  return `${(part / total) * 100}%`;
}

/**
 * How much of a course has been answered, split by the latest answer to each
 * question. Counts sit beside the bar, and the bar has a text alternative, so
 * colour is never the only carrier. This is coverage, not a score.
 */
export function CoverageBar({
  right,
  wrong,
  notAttempted,
  legend = true,
}: CoverageBarProps) {
  const total = right + wrong + notAttempted;
  const summary =
    total === 0
      ? 'No questions yet'
      : `${right} right last time, ${wrong} wrong last time, ${notAttempted} not attempted`;

  return (
    <div className="flex flex-col gap-2">
      <div
        role="img"
        aria-label={summary}
        className="flex h-3 overflow-hidden rounded-full border border-border-strong bg-muted"
      >
        {total > 0 ? (
          <>
            <span
              className="bg-primary"
              style={{ width: share(right, total) }}
            />
            <span
              className="bg-destructive"
              style={{ width: share(wrong, total) }}
            />
          </>
        ) : null}
      </div>
      {legend ? (
        <ul
          aria-hidden="true"
          className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground"
        >
          {total === 0 ? (
            <li>No questions yet</li>
          ) : (
            <>
              <Legend swatch="bg-primary">{right} right</Legend>
              <Legend swatch="bg-destructive">{wrong} wrong</Legend>
              <Legend swatch="border border-border-strong bg-muted">
                {notAttempted} not attempted
              </Legend>
            </>
          )}
        </ul>
      ) : null}
    </div>
  );
}

function Legend({
  swatch,
  children,
}: {
  readonly swatch: string;
  readonly children: React.ReactNode;
}) {
  return (
    <li className="flex items-center gap-2">
      <span className={cn('size-2.5 rounded-full', swatch)} />
      {children}
    </li>
  );
}
