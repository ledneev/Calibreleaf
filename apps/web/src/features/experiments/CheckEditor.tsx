import type { RunLimits } from "api-client";
import { useLayoutEffect, useRef } from "react";
import { Button } from "@/shared/ui/button";
import { Field } from "@/shared/ui/field";
import { Select } from "@/shared/ui/select";
import { Textarea } from "@/shared/ui/textarea";
import { CHECK_LABELS, newCheck, type Check } from "./checks";
import { utf8Bytes } from "./template";

const HELP = {
  exact: "Trims and collapses whitespace, normalizes Unicode and ignores case.",
  contains: "The full expected text must appear with the same case and spacing.",
  json_valid: "The entire answer must be a single JSON value.",
  json_schema: "The full answer must be JSON that matches this schema.",
};

export function CheckEditor({
  checks,
  columns,
  limits,
  locked,
  problems,
  onChange,
}: {
  checks: Check[];
  columns: string[];
  limits: RunLimits;
  locked: boolean;
  problems: (string | null)[];
  onChange: (next: Check[]) => void;
}) {
  const add = useRef<HTMLButtonElement>(null);
  const group = useRef<HTMLFieldSetElement>(null);
  const focus = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (focus.current === null) return;
    const target = group.current?.querySelectorAll<HTMLSelectElement>("[data-rule]")[focus.current];
    (target ?? add.current)?.focus();
    focus.current = null;
  }, [checks]);

  const max = limits.max_checks_per_experiment;
  const profile = limits.check_profile;
  const update = (i: number, next: Check) => {
    if (!locked) onChange(checks.map((c, index) => (index === i ? next : c)));
  };
  return (
    <fieldset ref={group} className="flex min-w-0 flex-col gap-3">
      <legend className="mb-1 text-title font-medium">
        Quality checks <span className="text-label text-muted-foreground">· Optional</span>
      </legend>
      <p className="text-label text-muted-foreground">
        {checks.length
          ? "Every answer must pass all checks. Keep expected columns out of the selected prompts."
          : "Add checks to score every configuration on the same rules."}
      </p>
      {checks.map((spec, i) => {
        const label = String(i + 1);
        const problem = problems[i];
        return (
          <div key={i} className="flex min-w-0 flex-col gap-2 rounded-md border p-3">
            <div className="flex items-start gap-2">
              <Field
                label={"Check " + label}
                className="min-w-0 flex-1"
                error={spec.kind === "json_valid" ? problem : null}
              >
                {(props) => (
                  <Select
                    {...props}
                    data-rule=""
                    disabled={locked}
                    value={spec.kind}
                    onChange={(event) => {
                      update(i, newCheck(event.target.value));
                    }}
                  >
                    {Object.entries(CHECK_LABELS).map(([kind, text]) => (
                      <option key={kind} value={kind}>
                        {text}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Button
                type="button"
                className="mt-6"
                variant="ghost"
                size="sm"
                disabled={locked}
                aria-label={"Remove check " + label}
                onClick={() => {
                  focus.current = i;
                  onChange(checks.filter((_, index) => index !== i));
                }}
              >
                Remove
              </Button>
            </div>
            <p className="text-caption text-muted-foreground">{HELP[spec.kind]}</p>
            {"expected_column" in spec && (
              <Field
                label={
                  <>
                    Expected column <span className="sr-only">for check {label}</span>
                  </>
                }
                hint="Every row must have nonblank text."
                error={problem}
              >
                {(props) => (
                  <Select
                    {...props}
                    disabled={locked}
                    value={spec.expected_column}
                    onChange={(event) => {
                      update(i, { ...spec, expected_column: event.target.value });
                    }}
                  >
                    <option value="">Choose a column</option>
                    {columns.map((column) => (
                      <option key={column} value={column}>
                        {column}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            )}
            {spec.kind === "json_schema" && (
              <>
                <Field
                  label={
                    <>
                      Schema <span className="sr-only">for check {label}</span>
                    </>
                  }
                  hint={
                    <>
                      {utf8Bytes(spec.schema_text)} / {profile.schema_max_bytes} UTF-8 bytes · up to{" "}
                      {profile.schema_max_depth} levels
                    </>
                  }
                  error={problem}
                >
                  {(props) => (
                    <Textarea
                      {...props}
                      className="font-data"
                      rows={3}
                      spellCheck={false}
                      autoCapitalize="off"
                      placeholder={'{"type":"object"}'}
                      value={spec.schema_text}
                      readOnly={locked}
                      onChange={(event) => {
                        update(i, { ...spec, schema_text: event.target.value });
                      }}
                    />
                  )}
                </Field>
                <details className="text-label">
                  <summary className="w-fit cursor-pointer text-primary-text">
                    Supported keywords
                  </summary>
                  <p className="mt-1 wrap-anywhere text-muted-foreground">
                    {limits.schema_keywords.join(", ")}.
                  </p>
                  <p>Use a self-contained schema. References and patterns are disabled.</p>
                </details>
              </>
            )}
          </div>
        );
      })}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          ref={add}
          type="button"
          size="sm"
          variant="secondary"
          disabled={locked || checks.length >= max}
          onClick={() => {
            focus.current = checks.length;
            onChange([...checks, newCheck("exact")]);
          }}
        >
          Add check
        </Button>
        <span className="text-label text-muted-foreground" role="status">
          {checks.length} of {max} checks
        </span>
      </div>
    </fieldset>
  );
}
