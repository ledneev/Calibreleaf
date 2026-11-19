import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/shared/lib/cn";

type CheckboxProps = Omit<ComponentProps<"input">, "type"> & { label: ReactNode };

/** Native checkbox with its label; the label is part of the click target. */
export function Checkbox({ label, className, ...props }: CheckboxProps) {
  return (
    <label
      className={cn(
        "inline-flex min-h-11 cursor-pointer items-center gap-2 text-label lg:min-h-0",
        className,
      )}
    >
      <input
        type="checkbox"
        className="size-4 cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        {...props}
      />
      {label}
    </label>
  );
}
