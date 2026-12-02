import { ChevronDown } from 'lucide-react';
import {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
} from '@/components/ui/popover';
import { buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { StatusIcon } from '@/components/StatusIcon';
import type { ShellViewModel } from '@/types';

export function SyncStatus({
  sync,
}: {
  readonly sync: ShellViewModel['sync'];
}) {
  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          buttonVariants({ variant: 'outline', size: 'sm' }),
          'sync-trigger',
        )}
        aria-label={sync.aria_label}
      >
        <span className="sync-summary-full">{sync.summary}</span>
        <span className="sync-summary-short" aria-hidden="true">
          {sync.short_summary}
        </span>
        <ChevronDown aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="end" className="sync-popover">
        <PopoverTitle>{sync.summary}</PopoverTitle>
        <ul className="source-status-list">
          {sync.sources.map((source) => {
            return (
              <li key={source.href} data-state={source.state}>
                <StatusIcon name={source.icon} />
                <a className="source-name" href={source.href}>
                  {source.name}
                </a>
                <span className="source-state">{source.state_label}</span>
                <span className="source-age">{source.age}</span>
              </li>
            );
          })}
        </ul>
        <a className="sync-health-link" href={sync.health_href}>
          {sync.health_label}
        </a>
      </PopoverContent>
    </Popover>
  );
}
