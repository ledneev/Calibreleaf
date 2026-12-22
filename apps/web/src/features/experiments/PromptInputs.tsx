import { type RefObject, useId } from "react";
import { Checkbox } from "@/shared/ui/checkbox";
import type { Check } from "./checks";
import { canReference, fieldSummary, hasLiteralOpenBraces, templateVariables } from "./template";
import type { launchInputs } from "./use-versions";

export function PromptHint({
  columns,
  checks,
  template,
}: {
  columns: string[];
  checks: Check[];
  template: string;
}) {
  const references = checks.flatMap((c) => ("expected_column" in c ? [c.expected_column] : []));
  const available = columns.filter((name) => !references.includes(name));
  const usable = available.filter(canReference);
  return (
    <span className="flex flex-col gap-1 wrap-anywhere">
      <span>
        {usable.length
          ? "Insert " + usable.map((name) => "{{" + name + "}}").join(", ")
          : "No inputs available. You can still use the same text for every row."}
      </span>
      <span>
        Use 1–64 characters (A–Z, a–z, 0–9 or _). Start with a letter or underscore. Leave no spaces
        inside the braces.
      </span>
      {usable.length < available.length && (
        <span>
          Some column names don’t fit these rules. To use one in a prompt, rename it in your file
          and upload a new dataset. You can still use it for an expected answer.
        </span>
      )}
      {references.some(Boolean) && <span>Expected answer columns are reserved for checks.</span>}
      {template && (
        <span className="font-medium text-foreground">
          {fieldSummary(templateVariables(template))}
          {hasLiteralOpenBraces(template) && " Some double braces are literal in this prompt."}
        </span>
      )}
    </span>
  );
}

export function PromptInputs({
  items,
  confirmation,
  locked,
}: {
  items: ReturnType<typeof launchInputs>;
  confirmation: RefObject<HTMLInputElement | null> | null;
  locked: boolean;
}) {
  const description = useId();
  if (!items.length) return null;
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-md border p-3 text-label wrap-anywhere">
      <div id={description}>
        <h3 className="font-medium">Prompt inputs</h3>
        <ul className="mt-1 flex flex-col gap-2">
          {items.map(({ id, label, variables, status }) => (
            <li key={id}>
              <span className="block font-medium">{label}</span>
              {variables && status !== "conflict" && <span>{fieldSummary(variables)}</span>}
              {status === true && (
                <strong className="block font-medium">
                  Some double braces will be sent as text.
                </strong>
              )}
              {status === "unknown" && (
                <p role="status" className="text-destructive">
                  Use Open in Saved versions to verify this prompt before running.
                </p>
              )}
              {status === "conflict" && (
                <p role="alert" className="text-destructive">
                  The version details disagree with the prompt text. Check the version with Open
                  again. You can run it once they agree.
                </p>
              )}
            </li>
          ))}
        </ul>
      </div>
      {confirmation && (
        <Checkbox
          ref={confirmation}
          className="border-t pt-2 [&>input]:shrink-0 [&>input]:scroll-mt-24"
          disabled={locked}
          required
          aria-describedby={description}
          label="I intend to send double braces as text."
        />
      )}
    </div>
  );
}
