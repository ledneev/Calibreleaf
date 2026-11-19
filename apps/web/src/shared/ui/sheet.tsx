import { Dialog as DialogPrimitive } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/shared/lib/cn";
import { overlayClass } from "./dialog-styles";

export const Sheet = DialogPrimitive.Root;
export const SheetTrigger = DialogPrimitive.Trigger;

type SheetContentProps = Omit<ComponentProps<typeof DialogPrimitive.Content>, "title"> & {
  /** Required: names the panel (aria-labelledby); read by screen readers, not shown. */
  title: string;
  children: ReactNode;
};

/**
 * A panel from the left edge, modal (Radix Dialog): traps focus, closes on Escape, the ×
 * button and a tap on the page beside it, returns focus to the trigger. 320 px wide and always
 * leaves 56 px of the page to tap (mobile design 3d). Used for the navigation below lg.
 */
export function SheetContent({ title, className, children, ...props }: SheetContentProps) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className={overlayClass} />
      <DialogPrimitive.Content
        // The title says all there is; no description.
        aria-describedby={undefined}
        className={cn(
          "fixed inset-y-0 left-0 z-50 flex w-80 max-w-[calc(100vw-56px)] flex-col gap-4 overflow-y-auto",
          "border-r border-border bg-muted p-3 text-foreground shadow-popover focus:outline-none",
          "pt-[max(0.75rem,env(safe-area-inset-top))] pb-[max(0.75rem,env(safe-area-inset-bottom))]",
          className,
        )}
        {...props}
      >
        <div className="flex items-center justify-between gap-2">
          <DialogPrimitive.Title className="sr-only">{title}</DialogPrimitive.Title>
          <DialogPrimitive.Close
            aria-label="Close"
            className="ml-auto flex size-11 flex-none cursor-pointer items-center justify-center rounded-sm text-title text-muted-foreground hover:bg-background focus-visible:outline-2 focus-visible:outline-ring"
          >
            <span aria-hidden="true">×</span>
          </DialogPrimitive.Close>
        </div>
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}
