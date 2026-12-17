import { CHECK_LABELS, type Check } from "./checks";

export function CheckList({ checks }: { checks: Check[] }) {
  if (!checks.length)
    return (
      <p className="text-label text-muted-foreground">No checks selected. Quality will be N/A.</p>
    );
  return (
    <ol
      aria-label="Quality checks"
      className="flex min-w-0 list-decimal flex-col gap-1 pl-5 text-label"
    >
      {checks.map((spec, i) => (
        <li className="min-w-0 wrap-anywhere" key={i}>
          {CHECK_LABELS[spec.kind]}
          {"expected_column" in spec && (
            <>
              {" "}
              · <span className="font-data">{spec.expected_column}</span>
            </>
          )}
          {spec.kind === "json_schema" && (
            <details>
              <summary className="w-fit cursor-pointer text-primary-text">View schema</summary>
              <pre
                className="mt-1 max-h-44 overflow-auto rounded-sm bg-muted p-2 font-data text-caption wrap-anywhere whitespace-pre-wrap"
                tabIndex={0}
              >
                {spec.schema_text}
              </pre>
            </details>
          )}
        </li>
      ))}
    </ol>
  );
}
