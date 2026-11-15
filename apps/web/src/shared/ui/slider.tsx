import { useId, type ReactNode } from "react";
import { cn } from "@/shared/lib/cn";

type SliderProps = {
  label: ReactNode;
  value: number;
  onValueChange: (value: number) => void;
  min: number;
  max: number;
  step?: number;
  /** Formats the value for the visible output and aria-valuetext, for example "85%". */
  format: (value: number) => string;
  className?: string;
};

/** Native range input with a label and the formatted value next to it. */
export function Slider({
  label,
  value,
  onValueChange,
  min,
  max,
  step = 1,
  format,
  className,
}: SliderProps) {
  const id = useId();
  const text = format(value);
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <label htmlFor={id} className="text-label font-medium">
        {label}
      </label>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-valuetext={text}
        onChange={(e) => {
          onValueChange(Number(e.target.value));
        }}
        className="w-35 cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      />
      <output htmlFor={id} className="w-10 font-data text-label">
        {text}
      </output>
    </div>
  );
}
