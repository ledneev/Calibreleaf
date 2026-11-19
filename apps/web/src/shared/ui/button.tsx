import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";
import { Spinner } from "./spinner";

const buttonVariants = cva(
  [
    "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm font-medium",
    "cursor-pointer disabled:cursor-default",
    "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
  ],
  {
    variants: {
      variant: {
        primary: "bg-primary text-primary-foreground",
        secondary: "border border-input bg-background text-foreground hover:bg-muted",
        ghost: "bg-transparent text-foreground hover:bg-muted",
        destructive: "bg-destructive text-destructive-foreground",
      },
      size: {
        md: "h-11 px-3.5 text-body lg:h-9",
        sm: "h-11 px-3 text-label lg:h-7",
      },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

// A disabled button looks inert whatever its variant. A busy one keeps its colors
// (design: "Saving…" stays olive) and is only dimmed.
const DISABLED = "disabled:border-transparent disabled:bg-muted disabled:text-muted-foreground";
const BUSY = "opacity-85";

type ButtonProps = ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> &
  (
    | {
        /** Renders the child element (for example a link) with button styles. */
        asChild?: false;
        /**
         * Shows a spinner and sets aria-busy and aria-disabled; clicks (and the implicit submit of
         * a form) do nothing. Not the disabled attribute: a disabled button loses focus, and a
         * dialog opened on top of a busy action (re-authentication) would return focus to <body>
         * (fact check 2 of the PR-2b-2 plan, 2c). Keep the label meaningful.
         */
        busy?: boolean;
      }
    | {
        asChild: true;
        /** The child decides what it renders: busy (spinner, swallowed clicks) does not apply. */
        busy?: never;
      }
  );

export function Button({
  className,
  variant,
  size,
  asChild = false,
  busy = false,
  disabled,
  type,
  children,
  onClick,
  ...props
}: ButtonProps) {
  const classes = cn(buttonVariants({ variant, size }), busy ? BUSY : DISABLED, className);
  if (asChild) {
    return (
      <Slot.Root data-slot="button" className={classes} onClick={onClick} {...props}>
        {children}
      </Slot.Root>
    );
  }
  return (
    <button
      data-slot="button"
      type={type ?? "button"}
      className={classes}
      disabled={disabled}
      aria-busy={busy || undefined}
      aria-disabled={busy || undefined}
      onClick={(event) => {
        if (busy) {
          event.preventDefault();
          return;
        }
        onClick?.(event);
      }}
      {...props}
    >
      {busy && <Spinner />}
      {children}
    </button>
  );
}
