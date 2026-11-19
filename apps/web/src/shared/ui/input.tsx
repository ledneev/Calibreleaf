import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

/** Text input. Mark errors with aria-invalid; the border turns destructive. */
export function Input({ className, type, ...props }: ComponentProps<"input">) {
  return (
    <input
      data-slot="input"
      type={type ?? "text"}
      className={cn(
        "h-11 w-full min-w-0 rounded-sm border border-input bg-background px-3 text-title text-foreground lg:h-9 lg:text-body",
        "outline-none focus-visible:border-ring focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring",
        "aria-invalid:border-destructive",
        "disabled:bg-muted disabled:text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
