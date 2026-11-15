import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

export function Kbd({ className, ...props }: ComponentProps<"kbd">) {
  return (
    <kbd
      data-slot="kbd"
      className={cn(
        "rounded-sm border border-border bg-muted px-1.5 py-1 font-mono text-overline leading-none font-medium text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
