import { Info } from 'lucide-react';
import {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
} from '@/components/ui/popover';
import { buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface InfoPopoverProps {
  readonly title: string;
  readonly ariaLabel: string;
  readonly children: string;
}

export function InfoPopover({ title, ariaLabel, children }: InfoPopoverProps) {
  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          buttonVariants({ variant: 'ghost', size: 'icon' }),
          'info-trigger',
        )}
        aria-label={ariaLabel}
      >
        <Info aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent>
        <PopoverTitle>{title}</PopoverTitle>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {children}
        </p>
      </PopoverContent>
    </Popover>
  );
}
