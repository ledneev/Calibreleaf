import { cn } from "@/shared/lib/cn";

/** Loading placeholder. Hidden from assistive tech: mark the container aria-busy instead. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-slot="skeleton"
      className={cn("block h-2.5 rounded-sm bg-skeleton", className)}
    />
  );
}
