import { contrastRatio, type Theme } from "@/shared/lib/contrast";
import { EXEMPT_TOKENS, TOKEN_PAIRS, themeTokens, tokenColor } from "@/shared/styles/token-pairs";
import { Badge } from "@/shared/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import { Section } from "./Section";

const THEMES: Theme[] = ["light", "dark"];

function Swatch({ token }: { token: string }) {
  return (
    <span
      aria-hidden="true"
      className="inline-block size-4 flex-none rounded-sm border border-input"
      style={{ background: `var(--${token})` }}
    />
  );
}

export function ColorTokens() {
  const names = Object.keys(themeTokens.light);
  return (
    <Section
      title="Color tokens"
      note="Values from tokens.css. The swatch shows the token in the current theme."
    >
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Token</TableHead>
            <TableHead>Light</TableHead>
            <TableHead>Dark</TableHead>
            <TableHead>Contrast check</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {names.map((name) => (
            <TableRow key={name}>
              <TableCell>
                <span className="flex items-center gap-2 font-data text-label">
                  <Swatch token={name} />
                  --{name}
                </span>
              </TableCell>
              <TableCell className="font-data text-label text-muted-foreground">
                {themeTokens.light[name]}
              </TableCell>
              <TableCell className="font-data text-label text-muted-foreground">
                {themeTokens.dark[name]}
              </TableCell>
              <TableCell className="text-caption text-muted-foreground">
                {EXEMPT_TOKENS[name] ? `Exempt: ${EXEMPT_TOKENS[name]}` : "Checked"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

export function ContrastPairs() {
  return (
    <Section
      title="Contrast"
      note="The pairs tokens.test.ts checks: text 4.5:1, non-text 3:1, in both themes."
    >
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Sample</TableHead>
            <TableHead>Pair</TableHead>
            <TableHead>Use</TableHead>
            {THEMES.map((theme) => (
              <TableHead key={theme} className="text-right">
                {theme}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {TOKEN_PAIRS.map((pair) => (
            <TableRow key={`${pair.fg}/${pair.bg}`}>
              <TableCell>
                <span
                  className="inline-flex h-6 items-center rounded-sm px-2 text-label font-medium"
                  style={{ background: `var(--${pair.bg})`, color: `var(--${pair.fg})` }}
                >
                  Aa 88.4%
                </span>
              </TableCell>
              <TableCell className="font-data text-label">
                --{pair.fg} on --{pair.bg}
              </TableCell>
              <TableCell className="text-caption text-muted-foreground">
                {pair.why}, min {pair.min}:1
              </TableCell>
              {THEMES.map((theme) => {
                const ratio = contrastRatio(tokenColor(theme, pair.fg), tokenColor(theme, pair.bg));
                return (
                  <TableCell key={theme} className="text-right">
                    <span className="inline-flex items-center gap-2">
                      <span className="font-data text-label">{ratio.toFixed(2)}</span>
                      <Badge variant={ratio >= pair.min ? "pass" : "failed"}>
                        {ratio >= pair.min ? "Pass" : "Fail"}
                      </Badge>
                    </span>
                  </TableCell>
                );
              })}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

const TYPE_SCALE = [
  ["Display · Fraunces 30/36 · 500", "font-heading text-display", "Model comparison"],
  ["Headline · Fraunces 24/30 · 500", "font-heading text-headline", "Create your first project"],
  ["Title · Plex Sans 16/24 · 600", "text-title font-semibold", "Confirm your password"],
  ["Body · Plex Sans 14/20 · 400", "text-body", "Each configuration runs against all valid rows."],
  ["Label · Plex Sans 13/18 · 500", "text-label font-medium", "Quality threshold"],
  ["Caption · Plex Sans 12/16 · 400", "text-caption text-muted-foreground", "Updated 12 min ago"],
  ["Data · Plex Mono 13/18 · tabular", "font-data text-label", "88.4%  $0.42  1.1 s  row 1,032"],
  ["Overline · Plex Mono 11/16 · caps", "overline-label", "Cost / 1k rows · Criteria · 01"],
] as const;

export function TypeScale() {
  return (
    <Section
      title="Type scale"
      note="Fraunces only for headings of 24px and larger. Classes: font-heading, overline-label, font-data."
    >
      <dl className="grid grid-cols-[220px_minmax(0,1fr)] items-baseline gap-x-4 gap-y-3">
        {TYPE_SCALE.map(([label, cls, sample]) => (
          <div key={label} className="contents">
            <dt className="font-data text-caption text-muted-foreground">{label}</dt>
            <dd className={cls}>{sample}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

export function ShapeAndDepth() {
  return (
    <Section title="Shape and depth">
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex h-16 w-40 items-center justify-center rounded-sm border border-border text-caption">
          rounded-sm · 4px · controls
        </div>
        <div className="flex h-16 w-40 items-center justify-center rounded-md border border-border bg-card text-caption">
          rounded-md · 6px · cards
        </div>
        <div className="flex h-16 w-40 items-center justify-center rounded-md border border-border bg-card text-caption shadow-popover">
          shadow-popover · menus, dialogs
        </div>
      </div>
    </Section>
  );
}
