import { AlertDialog as AlertDialogPrimitive } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/shared/lib/cn";
import { Button } from "./button";
import { dialogPanelClass, overlayClass } from "./dialog-styles";

export const AlertDialog = AlertDialogPrimitive.Root;
export const AlertDialogTrigger = AlertDialogPrimitive.Trigger;

type AlertDialogContentProps = Omit<
  ComponentProps<typeof AlertDialogPrimitive.Content>,
  "title"
> & {
  title: ReactNode;
  /** Say exactly what is lost and that it cannot be undone. */
  description: ReactNode;
};

/**
 * Confirmation for destructive actions (role="alertdialog"). Escape and Cancel close it;
 * clicking the backdrop does not. Initial focus goes to Cancel. Width defaults to 440px.
 */
export function AlertDialogContent({
  title,
  description,
  className,
  children,
  ...props
}: AlertDialogContentProps) {
  return (
    <AlertDialogPrimitive.Portal>
      <AlertDialogPrimitive.Overlay className={overlayClass} />
      <AlertDialogPrimitive.Content
        className={cn(dialogPanelClass, "max-w-110", className)}
        {...props}
      >
        <div className="flex flex-col gap-1">
          <AlertDialogPrimitive.Title className="text-title font-semibold">
            {title}
          </AlertDialogPrimitive.Title>
          <AlertDialogPrimitive.Description className="text-body text-muted-foreground">
            {description}
          </AlertDialogPrimitive.Description>
        </div>
        {children}
      </AlertDialogPrimitive.Content>
    </AlertDialogPrimitive.Portal>
  );
}

export function AlertDialogFooter({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("flex items-center justify-end gap-2", className)} {...props} />;
}

export function AlertDialogCancel({
  children = "Cancel",
  ...props
}: ComponentProps<typeof Button>) {
  return (
    <AlertDialogPrimitive.Cancel asChild>
      <Button variant="secondary" {...props}>
        {children}
      </Button>
    </AlertDialogPrimitive.Cancel>
  );
}

/**
 * The destructive action. It is a plain button, not AlertDialog.Action, so the dialog
 * stays open while the request runs (busy) and can show an error; close it on success.
 */
export function AlertDialogDestructive(props: ComponentProps<typeof Button>) {
  return <Button variant="destructive" {...props} />;
}
