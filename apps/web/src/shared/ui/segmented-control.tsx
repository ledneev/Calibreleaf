import { ToggleGroup } from "radix-ui";
import { cn } from "@/shared/lib/cn";

type Option<T extends string> = { value: T; label: string };

type SegmentedControlProps<T extends string> = {
  /** Accessible name of the group, for example "Prompt". */
  label: string;
  options: readonly Option<T>[];
  value: T;
  onValueChange: (value: T) => void;
  /** Fills the width of its container, the options sharing it equally (a choice of form). */
  stretch?: boolean;
  className?: string;
};

/**
 * One choice out of a few (filters, view switches): a radiogroup of radio buttons, arrow
 * keys move between options.
 * Always has a value: clicking the selected option keeps it.
 */
export function SegmentedControl<T extends string>({
  label,
  options,
  value,
  onValueChange,
  stretch = false,
  className,
}: SegmentedControlProps<T>) {
  return (
    <ToggleGroup.Root
      type="single"
      aria-label={label}
      value={value}
      onValueChange={(next) => {
        const option = options.find((o) => o.value === next);
        if (option) onValueChange(option.value);
      }}
      className={cn(
        "gap-0.5 rounded-sm border border-border bg-background p-0.5",
        stretch ? "flex w-full" : "inline-flex",
        className,
      )}
    >
      {options.map((option) => (
        <ToggleGroup.Item
          key={option.value}
          value={option.value}
          className={cn(
            "h-11 cursor-pointer rounded-sm px-2.5 lg:h-6 text-label font-medium text-muted-foreground",
            stretch && "min-w-0 flex-1",
            "data-[state=on]:bg-foreground data-[state=on]:text-background",
            "focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring",
          )}
        >
          {option.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}
