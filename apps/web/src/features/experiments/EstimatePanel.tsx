import { useQuery } from "@tanstack/react-query";
import {
  ApiError,
  type EstimateOut,
  getListProviderKeysQueryKey,
  listProviderKeys,
  useGetBudget,
} from "api-client";
import { errorMessage } from "@/shared/api/errors";
import { usd } from "@/shared/lib/format-usd";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";

const WARNINGS: Record<string, string> = {
  tpd_unconfirmed: "Groq’s daily token limit is unconfirmed.",
  estimate_exceeds_tpd: "This run may exceed Groq’s daily token limit. Try a smaller dataset.",
  estimate_exceeds_context_window:
    "Some rows may exceed the model’s context window. Shorten the prompt or reduce the output limit.",
  estimate_exceeds_tpm:
    "Some rows may exceed Groq’s per-minute token limit. Reduce the output limit or choose another model.",
};

export function EstimatePanel({
  quote,
  error,
  busy,
  onLaunch,
}: {
  quote: EstimateOut | undefined;
  error: unknown;
  busy: boolean;
  onLaunch: () => void;
}) {
  const org = useOrg();
  const budget = useGetBudget(org.id);
  const keys = useQuery({
    queryKey: [...getListProviderKeysQueryKey(org.id), "estimate-status"],
    queryFn: async ({ signal }) =>
      (await listProviderKeys(org.id, { signal }))[0]?.status ?? "missing",
  });
  const denied = error instanceof ApiError ? error.code : null;
  const keyBlocked = !keys.isError && (keys.data === "missing" || keys.data === "invalid");
  const manager = org.role !== "member";
  const orgPath = "/orgs/" + org.id;
  const balance = !budget.isError && budget.data ? usd(budget.data.available_usd) : "Unavailable";

  return (
    <Card className="flex min-w-0 flex-col gap-3 p-4">
      <h3 className="text-title">Launch estimate</h3>
      <p className="sr-only" role="status">
        {quote
          ? "Estimate ready. Review the reserve before launching."
          : busy
            ? "Checking the estimate…"
            : ""}
      </p>
      <div className="flex flex-wrap items-center gap-2 text-label">
        <Badge
          variant={
            keyBlocked ? "failed" : keys.data === "valid" && !keys.isError ? "pass" : "neutral"
          }
        >
          {keys.isPending
            ? "Checking Groq key…"
            : keys.isError
              ? "Key status unavailable"
              : keys.data === "valid"
                ? "Key verified"
                : keys.data === "unverified"
                  ? "Key saved, verification unavailable"
                  : keys.data === "invalid"
                    ? "Key rejected"
                    : "No Groq key"}
        </Badge>
        {keys.isError && (
          <Button size="sm" variant="secondary" onClick={() => void keys.refetch()}>
            Check key status again
          </Button>
        )}
        <span className="text-muted-foreground">Launch access is checked when you run.</span>
      </div>
      {quote === undefined ? (
        <p className="text-muted-foreground">Get an estimate before launching this Groq run.</p>
      ) : (
        <>
          <dl className="grid gap-3 sm:grid-cols-2" aria-label="Estimate and available budget">
            <div>
              <dt className="text-label text-muted-foreground">Estimated reserve</dt>
              <dd className="font-data text-title wrap-anywhere">
                {usd(quote.nominal_reserve_usd)}
              </dd>
            </div>
            <div>
              <dt className="text-label text-muted-foreground">Available budget snapshot</dt>
              <dd className="font-data text-title wrap-anywhere">{balance}</dd>
            </div>
          </dl>
          {budget.isError && (
            <div className="flex flex-wrap items-center gap-2 text-label text-muted-foreground">
              <span>{errorMessage(budget.error)}</span>
              <Button size="sm" variant="secondary" onClick={() => void budget.refetch()}>
                Refresh budget
              </Button>
            </div>
          )}
          <p>
            BenchPress recalculates the reserve at launch. This estimate holds no funds. External
            Groq costs may exceed it.
          </p>
          {quote.warnings.length > 0 && (
            <Alert variant="info">
              <ul className="flex list-disc flex-col gap-1 pl-4">
                {[...new Set(quote.warnings)].map((warning) => (
                  <li key={warning}>{WARNINGS[warning] ?? "Groq limits may affect this run."}</li>
                ))}
              </ul>
            </Alert>
          )}
          <details>
            <summary className="min-h-11 w-fit cursor-pointer content-center text-primary-text lg:min-h-7">
              Estimate details
            </summary>
            <p className="font-data text-label wrap-anywhere">
              {quote.rows} rows · up to {quote.max_calls} calls · up to {quote.max_tokens} tokens ·
              about {quote.estimated_seconds} s · price snapshot v{quote.price_table_version}
            </p>
          </details>
        </>
      )}
      {denied === "budget_insufficient" && (
        <Alert variant="destructive" role="status" className="flex-col items-start">
          <strong>Insufficient organization budget</strong>
          <span>
            {manager
              ? "Increase the pool before retrying."
              : "Ask an organization admin to increase the pool."}
          </span>
          <HelpLink href={orgPath + "/budget"}>
            {manager ? "Change budget pool" : "View budget"}
          </HelpLink>
        </Alert>
      )}
      {(keyBlocked || denied === "provider_key_unavailable") && (
        <Alert variant="destructive" role="status" className="flex-col items-start">
          <strong>Groq key unavailable for this run</strong>
          <span>
            {manager
              ? "Check the key and its launch approval."
              : "Ask an organization admin to check the key and its launch approval."}
          </span>
          <HelpLink href={orgPath + "/provider-keys"}>
            {manager ? "Review provider keys" : "View provider key status"}
          </HelpLink>
        </Alert>
      )}
      {quote && (
        <Button
          className="self-start"
          busy={busy}
          disabled={keyBlocked || keys.isPending}
          onClick={onLaunch}
        >
          Run experiment
        </Button>
      )}
    </Card>
  );
}

function HelpLink({ href, children }: { href: string; children: string }) {
  return (
    <a
      className="text-primary-text underline underline-offset-2"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
    >
      {children} (opens in a new tab)
    </a>
  );
}
