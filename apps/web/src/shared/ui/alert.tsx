import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

const alertVariants = cva(
  "flex items-center justify-between gap-4 rounded-md px-3 py-2.5 text-label",
  {
    variants: {
      variant: {
        info: "border border-border bg-card text-foreground",
        destructive: "bg-destructive-subtle text-foreground",
      },
    },
    defaultVariants: { variant: "info" },
  },
);

type AlertProps = ComponentProps<"div"> &
  VariantProps<typeof alertVariants> & {
    /**
     * "alert" interrupts the screen reader (errors that just happened); "status" waits
     * (results, notices). Default: alert for destructive, status for info.
     */
    role?: "alert" | "status";
  };

/** A banner with a short message and an optional action on the right. */
export function Alert({ className, variant, role, ...props }: AlertProps) {
  return (
    <div
      data-slot="alert"
      role={role ?? (variant === "destructive" ? "alert" : "status")}
      className={cn(alertVariants({ variant }), className)}
      {...props}
    />
  );
}

/** The leading, emphasized part of an alert message. */
export function AlertTitle({ className, ...props }: ComponentProps<"span">) {
  return <span className={cn("font-semibold", className)} {...props} />;
}
