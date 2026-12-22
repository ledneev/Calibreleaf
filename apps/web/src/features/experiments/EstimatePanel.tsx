import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ApiError,
  type EstimateOut,
  type VersionMetadata,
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

import type { Check } from "./checks";
import { CheckList } from "./CheckList";
import { versionLabel } from "./use-versions";

const WARNINGS: Record<string, string> = {
  estimate_exceeds_rpd: "This run may exceed Groq’s daily request limit.",
  tpd_unconfirmed: "Groq’s daily token limit is unconfirmed.",
  estimate_exceeds_tpd: "This run may exceed Groq’s daily token limit. Try a smaller dataset.",
  estimate_exceeds_context_window:
    "Some rows may exceed the model’s context window. Shorten the prompt or reduce the output limit.",
  estimate_exceeds_tpm:
    "Some rows may exceed Groq’s per-minute token limit. Reduce the output limit or choose another model.",
};

export function EstimatePanel({
  checks,
  quote,
  error,
  busy,
  onLaunch,
  inputs,
  inputsBlocked,
  versions,
}: {
  checks: Check[];
  quote: EstimateOut | undefined;
  error: unknown;
  busy: boolean;
  onLaunch: () => void;
  inputs: ReactNode;
  inputsBlocked: boolean;
  versions: VersionMetadata[];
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
      <p className="text-label text-muted-foreground">
        Launching sends the rendered messages for every row and configuration to Groq.
      </p>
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
          <p className="font-data text-label wrap-anywhere">
            {quote.cell_count} cells · {quote.base_calls} base calls · up to {quote.max_calls}{" "}
            authorizations
          </p>
          {quote.cell_count > 1 && (
            <ul aria-label="Reserve by configuration" className="divide-y border-y">
              {quote.cells.map((c) => {
                const v = versions.find((v) => v.id === c.prompt_version_id);
                return (
                  <li
                    key={JSON.stringify([c.provider, c.model, c.prompt_version_id])}
                    className="flex flex-wrap items-center justify-between gap-2 py-2 text-label"
                  >
                    <div className="min-w-0 wrap-anywhere">
                      <div className="font-medium">{c.model}</div>
                      <div className="text-muted-foreground">
                        {v ? versionLabel(v) : c.prompt_version_id}
                      </div>
                      <div className="font-data text-caption text-muted-foreground">
                        Up to {c.max_calls} authorizations · {c.max_tokens} tokens
                      </div>
                    </div>
                    <span className="font-data wrap-anywhere">{usd(c.nominal_reserve_usd)}</span>
                  </li>
                );
              })}
            </ul>
          )}
          <CheckList checks={checks} />
          {budget.isError && (
            <div className="flex flex-wrap items-center gap-2 text-label text-muted-foreground">
              <span>{errorMessage(budget.error)}</span>
              <Button size="sm" variant="secondary" onClick={() => void budget.refetch()}>
                Refresh budget
              </Button>
            </div>
          )}
          <p>
            The reserve is recalculated at launch. This estimate holds no funds. External Groq costs
            may exceed it.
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
              {quote.rows} rows per cell · up to {quote.row_authorization_cap} authorizations per
              row · {quote.max_tokens} estimated tokens across all authorizations · price snapshot v
              {quote.price_table_version}
            </p>
            <p className="mt-1 text-label text-muted-foreground">
              About {quote.estimated_seconds} s from rate limits alone. Queue time, response time,
              daily limits and retries can add delays. Retries use the shared limit and may leave
              rows unprocessed.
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
      {quote && inputs}
      {quote && (
        <Button
          className="self-start"
          busy={busy}
          disabled={inputsBlocked || keyBlocked || keys.isPending}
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
