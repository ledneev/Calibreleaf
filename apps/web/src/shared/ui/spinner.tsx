import { cn } from "@/shared/lib/cn";

/** Decorative spinner; the busy state is announced by its container (aria-busy, text). */
export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-slot="spinner"
      className={cn(
        "inline-block size-3.5 flex-none animate-spin rounded-full border-2 border-current border-r-transparent",
        className,
      )}
    />
  );
}
