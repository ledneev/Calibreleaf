import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

/** Text input. Mark errors with aria-invalid; the border turns destructive. */
export function Input({ className, type, ...props }: ComponentProps<"input">) {
  return (
    <input
      data-slot="input"
      type={type ?? "text"}
      className={cn(
        "h-9 w-full min-w-0 rounded-sm border border-input bg-background px-3 text-body text-foreground",
        "outline-none focus-visible:border-ring focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring",
        "aria-invalid:border-destructive",
        "disabled:bg-muted disabled:text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
