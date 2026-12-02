import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

export function DisclosureSummary({
  children,
  className,
}: {
  readonly children: ReactNode;
  readonly className?: string;
}) {
  return (
    <summary
      className={['disclosure-summary', className].filter(Boolean).join(' ')}
    >
      <ChevronRight aria-hidden="true" className="disclosure-chevron" />
      <span>{children}</span>
    </summary>
  );
}
