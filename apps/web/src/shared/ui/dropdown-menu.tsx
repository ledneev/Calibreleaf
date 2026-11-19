import { DropdownMenu as MenuPrimitive } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/shared/lib/cn";

export const DropdownMenu = MenuPrimitive.Root;
export const DropdownMenuTrigger = MenuPrimitive.Trigger;

export function DropdownMenuContent({
  className,
  sideOffset = 4,
  align = "end",
  ...props
}: ComponentProps<typeof MenuPrimitive.Content>) {
  return (
    <MenuPrimitive.Portal>
      <MenuPrimitive.Content
        sideOffset={sideOffset}
        align={align}
        className={cn(
          "z-50 min-w-50 rounded-md border border-border bg-card p-1 text-label text-foreground shadow-popover",
          className,
        )}
        {...props}
      />
    </MenuPrimitive.Portal>
  );
}

type ItemProps = ComponentProps<typeof MenuPrimitive.Item> & {
  /** Destructive items open a confirmation; end their label with "…". */
  destructive?: boolean;
};

export function DropdownMenuItem({ className, destructive = false, ...props }: ItemProps) {
  return (
    <MenuPrimitive.Item
      className={cn(
        "flex min-h-11 cursor-pointer items-center rounded-sm px-2 py-1.5 outline-none lg:min-h-8 select-none data-highlighted:bg-muted",
        "data-disabled:cursor-default data-disabled:text-muted-foreground",
        destructive && "text-destructive",
        className,
      )}
      {...props}
    />
  );
}

/** Small uppercase heading of a group of items, such as a radio group. */
export function DropdownMenuLabel({
  className,
  ...props
}: ComponentProps<typeof MenuPrimitive.Label>) {
  return (
    <MenuPrimitive.Label
      className={cn("overline-label px-2 pt-1.5 pb-1 text-muted-foreground", className)}
      {...props}
    />
  );
}

/**
 * One choice out of several (`menuitemradio`). The group's `value` decides which item is
 * checked; set it in `onValueChange`. Selecting an item closes the menu (Radix default).
 */
export const DropdownMenuRadioGroup = MenuPrimitive.RadioGroup;

export function DropdownMenuRadioItem({
  className,
  children,
  ...props
}: ComponentProps<typeof MenuPrimitive.RadioItem>) {
  return (
    <MenuPrimitive.RadioItem
      className={cn(
        "flex min-h-11 cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 outline-none lg:min-h-8 select-none data-highlighted:bg-muted",
        "data-disabled:cursor-default data-disabled:text-muted-foreground",
        className,
      )}
      {...props}
    >
      {/* The mark is a glyph, not a color; screen readers get aria-checked. */}
      <span aria-hidden="true" className="inline-flex w-3 justify-center">
        <MenuPrimitive.ItemIndicator>✓</MenuPrimitive.ItemIndicator>
      </span>
      {children}
    </MenuPrimitive.RadioItem>
  );
}

export function DropdownMenuSeparator({
  className,
  ...props
}: ComponentProps<typeof MenuPrimitive.Separator>) {
  return <MenuPrimitive.Separator className={cn("my-1 h-px bg-border", className)} {...props} />;
}
