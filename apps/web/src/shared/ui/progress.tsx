import { cn } from "@/shared/lib/cn";

type ProgressProps = {
  /** 0..100 */
  value: number;
  /** Accessible name, for example "Run progress". */
  label: string;
  className?: string;
};

export function Progress({ value, label, className }: ProgressProps) {
  const clamped = Math.min(100, Math.max(0, value));
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(clamped)}
      data-slot="progress"
      className={cn(
        "h-1.5 w-full overflow-hidden rounded-sm bg-muted inset-ring inset-ring-border",
        className,
      )}
    >
      <div className="h-full rounded-sm bg-primary" style={{ width: `${String(clamped)}%` }} />
    </div>
  );
}
