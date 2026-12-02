import { useState } from 'react';
import { Moon, Sun } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { applyTheme, readTheme, setTheme, type Theme } from '@/lib/theme';

export function ThemeToggle() {
  const [theme, setCurrent] = useState<Theme>(() => {
    const initial = readTheme();
    applyTheme(initial);
    return initial;
  });
  const next: Theme = theme === 'dark' ? 'light' : 'dark';

  return (
    <Button
      variant="outline"
      size="icon"
      className="theme-toggle"
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      onClick={() => {
        setTheme(next);
        setCurrent(next);
      }}
    >
      {theme === 'dark' ? <Sun aria-hidden /> : <Moon aria-hidden />}
    </Button>
  );
}
