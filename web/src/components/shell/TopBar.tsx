import { useEffect, useRef } from 'react';
import {
  Briefcase,
  Building2,
  House,
  Inbox,
  Monitor,
  Wrench,
  type LucideIcon,
} from 'lucide-react';
import { ThemeToggle } from '@/components/theme-toggle';
import { SyncStatus } from '@/components/dashboard/SyncStatus';
import type { ShellViewModel } from '@/types';

const navigationIcons: Readonly<Record<string, LucideIcon>> = {
  '/jobs/': House,
  '/jobs/needs-you/': Inbox,
  '/jobs/applications/': Briefcase,
  '/jobs/companies/': Building2,
  '/jobs/setup/': Monitor,
  '/jobs/advanced/': Wrench,
};

export function TopBar({ shell }: { readonly shell: ShellViewModel }) {
  const navigationRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const navigation = navigationRef.current;
    if (!navigation) return;

    const active = navigation.querySelector<HTMLElement>(
      "[aria-current='page']",
    );
    const updateOverflow = () => {
      const maxScroll = Math.max(
        0,
        navigation.scrollWidth - navigation.clientWidth,
      );
      const frame = navigation.parentElement;
      if (!frame) return;
      frame.dataset.overflowLeft = String(navigation.scrollLeft > 1);
      frame.dataset.overflowRight = String(
        navigation.scrollLeft < maxScroll - 1,
      );
    };
    const revealActive = () => {
      if (active) {
        const navBox = navigation.getBoundingClientRect();
        const activeBox = active.getBoundingClientRect();
        const inset = 28;
        const left = navBox.left + navigation.clientLeft + inset;
        const right =
          navBox.left + navigation.clientLeft + navigation.clientWidth - inset;
        if (activeBox.left < left)
          navigation.scrollLeft += activeBox.left - left;
        else if (activeBox.right > right)
          navigation.scrollLeft += activeBox.right - right;
      }
      updateOverflow();
    };

    navigation.addEventListener('scroll', updateOverflow, { passive: true });
    window.addEventListener('resize', revealActive, { passive: true });
    revealActive();
    return () => {
      navigation.removeEventListener('scroll', updateOverflow);
      window.removeEventListener('resize', revealActive);
    };
  }, [shell.navigation.items]);

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <a className="app-mark" href="/jobs/" aria-label="Jobs, home">
          <span aria-hidden="true">J</span>
          <span>Jobs</span>
        </a>
        <div
          className="navigation-frame"
          data-overflow-left="false"
          data-overflow-right="false"
        >
          <nav
            ref={navigationRef}
            className="primary-navigation"
            aria-label={shell.navigation.aria_label}
          >
            <div className="navigation-track">
              {shell.navigation.items.map((item) => {
                const Icon = navigationIcons[item.href] ?? House;
                const advanced = item.href === '/jobs/advanced/';
                return (
                  <a
                    key={item.label}
                    href={item.href}
                    aria-label={item.label}
                    title={item.label}
                    aria-current={item.current ? 'page' : undefined}
                    className={advanced ? 'navigation-advanced' : undefined}
                  >
                    <Icon className="navigation-item-icon" aria-hidden="true" />
                    <span className="navigation-label-full">{item.label}</span>
                    <span className="navigation-label-short">
                      {item.phone_label}
                    </span>
                    {item.badge ? (
                      <span className="navigation-badge">
                        <span className="sr-only">{item.badge} open</span>
                        <span aria-hidden="true">{item.badge}</span>
                      </span>
                    ) : null}
                  </a>
                );
              })}
            </div>
          </nav>
          <span
            className="navigation-fade navigation-fade-left"
            aria-hidden="true"
          />
          <span
            className="navigation-fade navigation-fade-right"
            aria-hidden="true"
          />
        </div>
        <SyncStatus sync={shell.sync} />
        <ThemeToggle />
      </div>
    </header>
  );
}
