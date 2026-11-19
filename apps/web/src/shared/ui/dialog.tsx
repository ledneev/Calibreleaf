import { Dialog as DialogPrimitive } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/shared/lib/cn";
import { dialogPanelClass, footerClass, overlayClass, stackedPanelClass } from "./dialog-styles";

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;

type DialogContentProps = Omit<ComponentProps<typeof DialogPrimitive.Content>, "title"> & {
  /** Required: names the dialog (aria-labelledby). */
  title: ReactNode;
  /** Required: describes what happens (aria-describedby). */
  description: ReactNode;
  /** Opens over another dialog: sits 28 px lower so the one behind stays visible. */
  stacked?: boolean;
};

/**
 * Modal dialog: traps focus, closes on Escape and the × button, returns focus to the
 * trigger. Width defaults to 420px.
 */
export function DialogContent({
  title,
  description,
  stacked = false,
  className,
  children,
  ...props
}: DialogContentProps) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className={overlayClass} />
      <DialogPrimitive.Content
        className={cn(dialogPanelClass, "max-w-105", stacked && stackedPanelClass, className)}
        {...props}
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <DialogPrimitive.Title className="text-title font-semibold">
              {title}
            </DialogPrimitive.Title>
            <DialogPrimitive.Description className="text-body text-muted-foreground">
              {description}
            </DialogPrimitive.Description>
          </div>
          <DialogPrimitive.Close
            aria-label="Close"
            className="-mt-2 -mr-3 flex size-11 flex-none cursor-pointer items-center justify-center rounded-sm text-title text-muted-foreground hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring lg:-mt-1 lg:-mr-2 lg:size-8"
          >
            <span aria-hidden="true">×</span>
          </DialogPrimitive.Close>
        </div>
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

/** The actions: stacked full width below md (primary on top), a right-aligned row from md. */
export function DialogFooter({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn(footerClass, className)} {...props} />;
}
