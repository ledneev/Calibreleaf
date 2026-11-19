import { useTheme } from "@/shared/theme/theme";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Buttons, FormControls, Inputs } from "./Controls";
import { Alerts, Cards, DataElements, Tables } from "./DataDisplay";
import { ColorTokens, ContrastPairs, ShapeAndDepth, TypeScale } from "./Foundations";
import { Dialogs, Menus, Sheets } from "./Overlays";

const THEMES = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
] as const;

/** Dev-only page (/dev/styleguide): tokens, type scale and every shared/ui state. */
export function StyleguidePage() {
  // The same choice as the account menu: it stays when the page is left (plan review L8).
  const [theme, setTheme] = useTheme();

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
        <Sheets />
      </main>
    </div>
  );
}
