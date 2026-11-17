import { useCallback, useSyncExternalStore } from "react";

// The theme choice (ADR-0006, Design system). "system" sets no attribute: tokens.css then
// follows the OS through `color-scheme: light dark` and light-dark(), live, without JS. "light"
// and "dark" set data-theme on <html>, which overrides it.
//
// public/theme-init.js applies the stored choice before the first paint. It cannot import this
// module, so it repeats the key and the values; theme.test.ts checks that both agree.

export const THEME_STORAGE_KEY = "benchpress.theme";
export const THEMES = ["system", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];

function isTheme(value: unknown): value is Theme {
  return typeof value === "string" && (THEMES as readonly string[]).includes(value);
}

/** The stored choice; "system" when nothing valid is stored or storage is unavailable. */
export function readTheme(): Theme {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return isTheme(stored) ? stored : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  if (theme === "system") delete root.dataset.theme;
  else root.dataset.theme = theme;
}

const listeners = new Set<() => void>();

/** Applies the choice and remembers it in this browser (a convenience, nothing sensitive). */
export function setTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    if (theme === "system") localStorage.removeItem(THEME_STORAGE_KEY);
    else localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage blocked: the choice lasts until the page is reloaded.
  }
  for (const listener of [...listeners]) listener();
}

/** The choice on screen: the attribute on <html>, set by theme-init.js or by setTheme. */
function currentTheme(): Theme {
  const value = document.documentElement.dataset.theme;
  return isTheme(value) ? value : "system";
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The current choice and a setter; every switch on the page shows the same value. */
export function useTheme(): [Theme, (theme: Theme) => void] {
  const theme = useSyncExternalStore(subscribe, currentTheme);
  const set = useCallback((next: Theme) => {
    setTheme(next);
  }, []);
  return [theme, set];
}
