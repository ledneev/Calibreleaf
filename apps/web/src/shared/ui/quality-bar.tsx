import { cn } from "@/shared/lib/cn";

type QualityBarProps = {
  /** Share of rows that pass all criteria, 0..100. */
  value: number;
  /** Quality threshold, 0..100; a tick marks it. */
  threshold: number;
  className?: string;
};

function percent(n: number): string {
  return `${n.toFixed(1)}%`;
}

/**
 * Quality value with a bar and a threshold tick. Olive only when the value passes.
 * The visible number and the accessible name carry the result; pair the bar with a
 * Pass / Below badge where the result matters.
 */
export function QualityBar({ value, threshold, className }: QualityBarProps) {
  const v = Math.min(100, Math.max(0, value));
  const t = Math.min(100, Math.max(0, threshold));
  const passes = v >= t;
  const name = `Quality ${percent(v)}, threshold ${percent(t)}, ${passes ? "passes" : "below threshold"}`;
  return (
    <div data-slot="quality-bar" className={cn("flex items-center gap-2.5", className)}>
      <div
        role="img"
        aria-label={name}
        className="relative h-1.5 w-30 rounded-sm bg-muted inset-ring inset-ring-border"
      >
        <div
          className={cn("h-full rounded-sm", passes ? "bg-primary" : "bg-muted-foreground")}
          style={{ width: `${String(v)}%` }}
        />
        <div
          className="absolute -top-0.75 h-3 w-px bg-foreground"
          style={{ left: `${String(t)}%` }}
        />
      </div>
      <span aria-hidden="true" className="font-data text-label">
        {percent(v)}
      </span>
    </div>
  );
}
