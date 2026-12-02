import type { ComponentProps } from 'react';

import { cn } from '@/lib/utils';

/**
 * A multi-line box with the same border, radius and focus ring as the answer
 * input. Pass `font-serif` for prose and leave the default mono for working.
 */
export function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  return (
    <textarea
      className={cn(
        'w-full resize-y rounded-xl border border-border-strong bg-card px-3 py-2 font-mono text-base leading-relaxed outline-none read-only:bg-muted read-only:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-70',
        className,
      )}
      {...props}
    />
  );
}
