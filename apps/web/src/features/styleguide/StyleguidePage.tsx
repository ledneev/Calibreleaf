import { useEffect, useState } from "react";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Buttons, FormControls, Inputs } from "./Controls";
import { Alerts, Cards, DataElements, Tables } from "./DataDisplay";
import { ColorTokens, ContrastPairs, ShapeAndDepth, TypeScale } from "./Foundations";
import { Dialogs, Menus } from "./Overlays";

const THEMES = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
] as const;
type ThemeChoice = (typeof THEMES)[number]["value"];

function currentTheme(): ThemeChoice {
  const t = document.documentElement.dataset.theme;
  return t === "light" || t === "dark" ? t : "system";
}

/** Dev-only page (/dev/styleguide): tokens, type scale and every shared/ui state. */
export function StyleguidePage() {
  const [theme, setTheme] = useState<ThemeChoice>(currentTheme);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") delete root.dataset.theme;
    else root.dataset.theme = theme;
  }, [theme]);

  // Leaving the page restores the system theme.
  useEffect(
    () => () => {
      delete document.documentElement.dataset.theme;
    },
    [],
  );

  return (
    <div className="min-h-screen bg-background">
      <main className="mx-auto flex max-w-300 flex-col gap-12 px-12 py-10">
        <header className="flex flex-wrap items-start justify-between gap-6">
          <div className="flex max-w-170 flex-col gap-2">
            <h1 className="font-heading text-display">Styleguide</h1>
            <p className="text-muted-foreground">
              Dev only. Design tokens, type scale and every component of src/shared/ui in each
              state. The design reference lives in docs/design (ADR-0006).
            </p>
          </div>
          <SegmentedControl label="Theme" options={THEMES} value={theme} onValueChange={setTheme} />
        </header>
        <ColorTokens />
        <ContrastPairs />
        <TypeScale />
        <ShapeAndDepth />
        <Buttons />
        <Inputs />
        <FormControls />
        <DataElements />
        <Alerts />
        <Cards />
        <Tables />
        <Menus />
        <Dialogs />
      </main>
    </div>
  );
}
