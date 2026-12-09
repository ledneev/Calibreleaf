import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  createExperiment,
  createPrompt,
  estimateExperiment,
  type EstimateOut,
  type ExperimentIn,
  getExperiment,
  getGetBudgetQueryKey,
  getGetOrganizationQueryKey,
  getListProviderKeysQueryKey,
  getListModelsQueryKey,
  useGetExperiment,
} from "api-client";
import { useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { useSessionData } from "@/shared/auth/use-session-data";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { useOrg } from "@/shared/org/org-context";
import { useOrgRequest } from "@/shared/org/use-org-request";

export const REQUEST_TIMEOUT_MS = 15_000;

export type RunInput = {
  name: string;
  system: string;
  userTemplate: string;
  provider: string;
  model: string;
  maxOutputTokens: number;
};

type RunCheck = "unreached" | "checking" | "not_created" | "unconfirmed" | null;
const PENDING = "pendingRun";

export function noAnswer(error: unknown): boolean {
  return (
    error instanceof TypeError ||
    (error instanceof DOMException &&
      (error.name === "AbortError" || error.name === "TimeoutError"))
  );
}

function uncertain(error: unknown): boolean {
  return (
    noAnswer(error) ||
    (error instanceof ApiError && (error.status >= 500 || error.code === "invalid_response"))
  );
}

export function useRun(projectId: string, datasetId: string) {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const request = useOrgRequest();
  const cache = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const candidate = params.get(PENDING) ?? undefined;
  const pendingId = isCanonicalUuid(candidate) ? candidate : null;
  const [busy, setBusy] = useState(false);
  const [check, setCheck] = useState<RunCheck>(null);
  const [error, setError] = useState<unknown>(null);
  const [quote, setQuote] = useState<{
    body: ExperimentIn;
    estimate: EstimateOut;
    snapshot: string;
  } | null>(null);
  const [replay, setReplay] = useState<ExperimentIn | null>(null);
  const inFlight = useRef(false);
  const fakeId = useRef<string | null>(null);
  // Only the active form and request see prompt text. A reload retains only the run UUID.
  const prompt = useRef<{ key: string; version: string } | null>(null);
  const recovered = useGetExperiment(org.id, pendingId ?? "", {
    query: { enabled: pendingId !== null && !busy, retry: false },
  });
  const result = recovered.data;
  const recoveredId =
    pendingId !== null &&
    !busy &&
    !recovered.isError &&
    result?.id === pendingId &&
    result.project_id === projectId &&
    result.dataset_id === datasetId &&
    result.created_by === me
      ? result.id
      : null;

  const replacePending = (id: string | null) => {
    const next = new URLSearchParams(location.search);
    if (id === null) next.delete(PENDING);
    else next.set(PENDING, id);
    return navigate(
      { pathname: location.pathname, search: next.toString() },
      {
        replace: true,
        preventScrollReset: true,
      },
    );
  };

  const bodyFor = async (input: RunInput, id: string, signal: AbortSignal) => {
    const key = JSON.stringify([input.name, input.system, input.userTemplate]);
    if (prompt.current?.key !== key) {
      const created = await createPrompt(
        org.id,
        projectId,
        {
          name: input.name,
          system: input.system,
          user_template: input.userTemplate,
        },
        { signal, ...(input.provider === "fake" ? {} : { retryCsrf: false as const }) },
      );
      signal.throwIfAborted();
      prompt.current = { key, version: created.version.id };
    }
    return {
      id,
      name: input.name,
      dataset_id: datasetId,
      prompt_version_id: prompt.current.version,
      provider: input.provider,
      model: input.model,
      max_output_tokens: input.maxOutputTokens,
    };
  };

  const act = async (kind: "estimate" | "launch" | "fake", input: RunInput | ExperimentIn) => {
    if (inFlight.current) return;
    const scope = request();
    if (!scope.current()) return;
    const signal = () => AbortSignal.any([scope.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]);
    inFlight.current = true;
    setBusy(true);
    setCheck(null);
    setError(null);
    if (kind === "estimate") setQuote(null);
    let submitted: ExperimentIn | null = null;
    const retry = kind === "launch" && pendingId !== null;
    try {
      const body =
        "prompt_version_id" in input
          ? input
          : await bodyFor(
              input,
              kind === "fake" ? (fakeId.current ??= crypto.randomUUID()) : crypto.randomUUID(),
              signal(),
            );
      if (!scope.current()) return;
      if (kind === "estimate") {
        const { dataset_id, prompt_version_id, provider, model, max_output_tokens } = body;
        const estimate = await estimateExperiment(
          org.id,
          projectId,
          {
            dataset_id,
            prompt_version_id,
            provider,
            model,
            max_output_tokens,
          },
          { signal: signal(), retryCsrf: false },
        );
        if (scope.current()) setQuote({ body, estimate, snapshot: JSON.stringify(input) });
        return;
      }
      if (kind === "launch" && !retry) {
        await replacePending(body.id);
        if (!scope.current()) return;
      }
      submitted = body;
      const run = await createExperiment(org.id, projectId, body, {
        signal: signal(),
        ...(kind === "launch" ? { retryCsrf: false as const } : {}),
      });
      if (!scope.current()) return;
      if (kind === "launch")
        void cache.invalidateQueries({ queryKey: getGetBudgetQueryKey(org.id) });
      void navigate("/orgs/" + org.id + "/experiments/" + run.id, { replace: kind === "launch" });
    } catch (failure) {
      if (!scope.current()) return;
      if (kind === "fake" && uncertain(failure)) {
        if (submitted === null) {
          setCheck("unreached");
          return;
        }
        setCheck("checking");
        try {
          const run = await getExperiment(org.id, submitted.id, { signal: signal() });
          if (scope.current()) void navigate("/orgs/" + org.id + "/experiments/" + run.id);
        } catch (reason) {
          if (scope.current())
            setCheck(
              reason instanceof ApiError && reason.status === 404 ? "not_created" : "unconfirmed",
            );
        }
        return;
      }
      if (kind === "launch" && submitted !== null) {
        if (uncertain(failure) || retry) setReplay(submitted);
        else void replacePending(null);
        void cache.invalidateQueries({ queryKey: getGetBudgetQueryKey(org.id) });
        void cache.invalidateQueries({ queryKey: getListProviderKeysQueryKey(org.id) });
      }
      if (failure instanceof ApiError && (failure.status === 403 || failure.status === 404)) {
        void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
      }
      if (failure instanceof ApiError && failure.code === "model_unavailable") {
        setQuote(null);
        void cache.invalidateQueries({ queryKey: getListModelsQueryKey() });
      }
      setError(failure);
    } finally {
      inFlight.current = false;
      if (scope.current()) setBusy(false);
    }
  };

  return {
    busy,
    check,
    error,
    quote,
    pendingId,
    recovered,
    recoveredId,
    canReplay: replay !== null && replay.id === pendingId,
    checkAgain: () => void recovered.refetch(),
    retry: () => {
      if (replay !== null && replay.id === pendingId) void act("launch", replay);
    },
    dismiss: () => {
      setReplay(null);
      setQuote(null);
      setError(null);
      void replacePending(null);
    },
    retireEstimate: () => {
      setQuote(null);
    },
    changed: () => {
      fakeId.current = null;
      setCheck(null);
      setError(null);
      setQuote(null);
    },
    estimate: (input: RunInput) => void act("estimate", input),
    launch: () => {
      if (quote !== null && pendingId === null) void act("launch", quote.body);
    },
    fake: (input: RunInput) => void act("fake", input),
  };
}
