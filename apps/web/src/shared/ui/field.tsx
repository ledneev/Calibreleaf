import { useId, type ReactNode } from "react";
import { cn } from "@/shared/lib/cn";
import { Label } from "./label";

/** Props a Field hands to its control so the label, hint and error are announced. */
export type FieldControlProps = {
  id: string;
  "aria-describedby": string | undefined;
  "aria-invalid": true | undefined;
};

type FieldProps = {
  label: ReactNode;
  /** Shown next to the label, for example a "Forgot password?" link. */
  labelAside?: ReactNode;
  hint?: ReactNode;
  /** Replaces the hint and marks the control invalid. */
  error?: ReactNode;
  className?: string;
  children: (control: FieldControlProps) => ReactNode;
};

export function Field({ label, labelAside, hint, error, className, children }: FieldProps) {
  const id = useId();
  const messageId = `${id}-message`;
  const message = error ?? hint;
  return (
    <div data-slot="field" className={cn("flex flex-col gap-1.5", className)}>
      <div className="flex items-baseline justify-between gap-2">
        <Label htmlFor={id}>{label}</Label>
        {labelAside}
      </div>
      {children({
        id,
        "aria-describedby": message ? messageId : undefined,
        "aria-invalid": error ? true : undefined,
      })}
      {message && (
        <span
          id={messageId}
          role={error ? "alert" : undefined}
          className={cn("text-caption", error ? "text-destructive" : "text-muted-foreground")}
        >
          {message}
        </span>
      )}
    </div>
  );
}
