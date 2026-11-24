import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

/** Multi-line text input, styled like Input. Mark errors with aria-invalid. */
export function Textarea({ className, rows, ...props }: ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      rows={rows ?? 4}
      className={cn(
        "w-full min-w-0 rounded-sm border border-input bg-background px-3 py-2 text-title text-foreground lg:text-body",
        "font-data outline-none focus-visible:border-ring focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring",
        "aria-invalid:border-destructive",
        "disabled:bg-muted disabled:text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
