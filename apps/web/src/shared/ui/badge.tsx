import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

const badgeVariants = cva(
  "overline-label inline-flex h-5.5 items-center whitespace-nowrap rounded-sm px-2 leading-none",
  {
    variants: {
      variant: {
        /** Best-value row only: the one place besides the row tint where highlight is used. */
        best: "rounded-full bg-highlight text-highlight-foreground",
        pass: "border border-border text-foreground",
        below: "border border-dashed border-input text-muted-foreground",
        failed: "bg-destructive-subtle text-destructive",
        neutral: "border border-border text-muted-foreground",
      },
    },
    defaultVariants: { variant: "neutral" },
  },
);

/** A status label. The text carries the meaning; the color only supports it. */
export function Badge({
  className,
  variant,
  ...props
}: ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return (
    <span data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}
