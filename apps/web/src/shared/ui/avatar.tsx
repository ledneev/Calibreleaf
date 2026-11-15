import { cn } from "@/shared/lib/cn";
import { initialsFromEmail } from "@/shared/lib/initials";

/**
 * Initials of the e-mail local part (ADR-0006). Decorative: show the e-mail as text next
 * to it, that text is the accessible name.
 */
export function Avatar({ email, className }: { email: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-slot="avatar"
      className={cn(
        "inline-flex size-7 flex-none items-center justify-center rounded-full bg-primary-subtle font-data text-overline font-medium text-primary-text",
        className,
      )}
    >
      {initialsFromEmail(email)}
    </span>
  );
}
