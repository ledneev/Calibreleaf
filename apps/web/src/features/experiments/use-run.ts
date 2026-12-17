import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  createExperiment,
  getSession,
  getSessionGeneration,
  getGetExperimentQueryKey,
  type ModelKey,
  estimateExperiment,
  type EstimateOut,
  getExperiment,
  getGetBudgetQueryKey,
  getGetOrganizationQueryKey,
  getListProviderKeysQueryKey,
  getListModelsQueryKey,
  useGetExperiment,
} from "api-client";
import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { UNSAFE_DataRouterContext, useLocation, useNavigate, useSearchParams } from "react-router";
import { useSessionData } from "@/shared/auth/use-session-data";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { useOrg } from "@/shared/org/org-context";
import { useOrgRequest } from "@/shared/org/use-org-request";

import { inContext, sameLaunch, type Check, type Launch } from "./checks";

export const REQUEST_TIMEOUT_MS = 15_000;

type RunInput = {
  name: string;
  models: ModelKey[];
  versions: () => Promise<string[] | null>;
  maxOutputTokens: number;
  checks: Check[];
};
type BoundLaunch = { body: Launch; csrfScope: object; current: () => boolean };

type RunCheck =
  | "session_unavailable"
  | "unreached"
  | "checking"
  | "not_created"
  | "unconfirmed"
  | "different_launch"
  | null;
const PENDING = "pendingRun";

export function noAnswer(error: unknown): boolean {
  return (
    error instanceof TypeError ||
    (error instanceof DOMException &&
      (error.name === "AbortError" || error.name === "TimeoutError"))
  );
}

export function uncertain(error: unknown): boolean {
  return (
    noAnswer(error) ||
    (error instanceof ApiError && (error.status >= 500 || error.code === "invalid_response"))
  );
}

export function useRun(projectId: string, datasetId: string, catalog: string) {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const request = useOrgRequest();
  const cache = useQueryClient();
  const location = useLocation();
  // useLocation can lag behind a committed navigation while React renders a transition.
  const router = useContext(UNSAFE_DataRouterContext)?.router;
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const candidate = params.get(PENDING) ?? undefined;
  const [refusal, setRefusal] = useState<{ id: string; from: string } | null>(null);
  const refused = refusal !== null && candidate === refusal.id;
  // A fast rejection may arrive before the router renders the initial pending URL.
  if (refusal && !refused && location.key !== refusal.from) setRefusal(null);
  const pendingId = !refused && isCanonicalUuid(candidate) ? candidate : null;
  const [busy, setBusy] = useState(false);
  const [check, setCheck] = useState<RunCheck>(null);
  const [error, setError] = useState<unknown>(null);
  const [quote, setQuote] = useState<
    (BoundLaunch & { estimate: EstimateOut; catalog: string }) | null
  >(null);
  const [original, setOriginal] = useState<BoundLaunch | null>(null);
  const [retryAllowed, setRetryAllowed] = useState(false);
  const inFlight = useRef(false);
  const fakeId = useRef<string | null>(null);
  const currentPending = useRef(pendingId);
  useLayoutEffect(() => {
    currentPending.current = pendingId;
  }, [pendingId]);
  if (quote && (quote.catalog !== catalog || pendingId !== null)) setQuote(null);
  if (original && pendingId !== original.body.id) setOriginal(null);

  // A GET is evidence only after this recovery has obtained its own fresh response.
  // Never reuse the ordinary experiment cache to infer what a lost POST committed.
  const recovered = useGetExperiment(org.id, pendingId ?? "", {
    request: { cache: "no-store" },
    query: {
      queryKey: [...getGetExperimentQueryKey(org.id, pendingId ?? ""), "recovery", location.key],
      enabled: pendingId !== null && !busy && check !== "session_unavailable",
      retry: false,
      staleTime: 0,
      gcTime: 0,
      refetchOnMount: "always",
      refetchOnWindowFocus: false,
    },
  });
  const result =
    pendingId &&
    !busy &&
    recovered.isSuccess &&
    !recovered.isFetching &&
    recovered.isFetchedAfterMount
      ? recovered.data
      : null;
  const mine =
    result && pendingId && inContext(result, pendingId, projectId, datasetId, me) ? result : null;
  const bound = original?.body.id === pendingId && original.current() ? original : null;
  const recoveredId = mine && bound && sameLaunch(bound.body, mine) ? mine.id : null;
  const inspectionId = mine && !bound ? mine.id : null;
  const mismatch = !!(bound && result && !recoveredId);
  const canReplay = bound !== null && retryAllowed && !result && !busy && !recovered.isFetching;

  const replacePending = useCallback(
    (id: string | null) => {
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
    },
    [location.pathname, location.search, navigate],
  );

  // Clean up only the refused URL. A later navigation may already be recovering another run.
  useEffect(() => {
    if (refused && router?.state.location.key === location.key) void replacePending(null);
  }, [refused, location.key, router, replacePending]);

  const act = async (
    kind: "estimate" | "launch" | "fake" | "retry",
    input: RunInput | BoundLaunch,
  ) => {
    if (inFlight.current) return;
    const scope = request();
    const generation = getSessionGeneration();
    const current = () => scope.current() && generation === getSessionGeneration();
    if (!current() || ("body" in input && !input.current())) return;
    const stillEditing = () => current() && currentPending.current === null;
    const signal = () => AbortSignal.any([scope.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]);
    inFlight.current = true;
    setBusy(true);
    setCheck(null);
    setError(null);
    setQuote(null);
    const csrfScope = "body" in input ? input.csrfScope : {};
    const retry = kind === "retry";
    let submitted: Launch | null = null;
    try {
      let body: Launch;
      if ("body" in input) {
        body = input.body;
        if (retry) {
          // An ambiguous POST can only be repeated by its original tab and identity.
          setRetryAllowed(false);
          if (currentPending.current !== body.id) return;
          const session = await getSession({ signal: signal() }).catch((failure: unknown) => {
            if (uncertain(failure) && input.current() && currentPending.current === body.id) {
              setRetryAllowed(true);
              setCheck("session_unavailable");
              return null;
            }
            throw failure;
          });
          if (!session) return;
          if (
            !current() ||
            !input.current() ||
            currentPending.current !== body.id ||
            session.user.id !== me ||
            !session.organizations.some((o) => o.id === org.id && o.role === org.role)
          ) {
            if (current())
              void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
            return;
          }
        }
      } else {
        const ids = await input.versions();
        if (!ids || !current() || currentPending.current !== null) return;
        const selection = {
          dataset_id: datasetId,
          models: input.models,
          prompt_version_ids: ids,
          max_output_tokens: input.maxOutputTokens,
          ...(input.checks.length ? { checks: input.checks } : {}),
        };
        body = {
          ...selection,
          name: input.name,
          id: kind === "fake" ? (fakeId.current ??= crypto.randomUUID()) : crypto.randomUUID(),
        };
        if (kind === "estimate") {
          const estimate = await estimateExperiment(org.id, projectId, selection, {
            signal: signal(),
            retryCsrf: false,
            csrfScope,
          });
          if (stillEditing())
            setQuote({
              body: { ...body, estimate_fingerprint: estimate.fingerprint },
              estimate,
              csrfScope,
              catalog,
              current,
            });
          return;
        }
      }
      if (kind === "launch") {
        await replacePending(body.id);
        if (!current()) return;
      }
      submitted = body;
      const run = await createExperiment(org.id, projectId, body, {
        signal: signal(),
        retryCsrf: false,
        csrfScope,
      });
      if (!scope.current()) return;
      if (kind !== "fake") void cache.invalidateQueries({ queryKey: getGetBudgetQueryKey(org.id) });
      void navigate("/orgs/" + org.id + "/experiments/" + run.id, { replace: kind !== "fake" });
    } catch (failure) {
      if (!scope.current()) return;
      if (kind === "fake" && uncertain(failure)) {
        if (submitted === null) {
          setCheck("unreached");
          return;
        }
        setCheck("checking");
        try {
          const run = await getExperiment(org.id, submitted.id, {
            signal: signal(),
            cache: "no-store",
          });
          if (
            stillEditing() &&
            inContext(run, submitted.id, projectId, datasetId, me) &&
            sameLaunch(submitted, run)
          )
            void navigate("/orgs/" + org.id + "/experiments/" + run.id);
          else if (stillEditing()) setCheck("different_launch");
        } catch (reason) {
          if (scope.current())
            setCheck(
              reason instanceof ApiError && reason.status === 404 ? "not_created" : "unconfirmed",
            );
        }
        return;
      }
      if ((kind === "launch" || retry) && submitted !== null) {
        if (uncertain(failure)) {
          setOriginal({ body: submitted, csrfScope, current });
          setRetryAllowed(true);
        } else if (!retry) setRefusal({ id: submitted.id, from: location.key });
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
      if (submitted && router) {
        const active = new URLSearchParams(router.state.location.search).get(PENDING);
        if (active && active !== submitted.id) return;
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
    inspectionId,
    mismatch,
    canReplay,
    checkAgain: () => void recovered.refetch(),
    retry: () => {
      if (bound && canReplay) void act("retry", bound);
    },
    dismiss: () => {
      setCheck(null);
      setOriginal(null);
      setRetryAllowed(false);
      setQuote(null);
      setError(null);
      void replacePending(null);
    },

    changed: () => {
      fakeId.current = null;
      setCheck(null);
      setError(null);
      setQuote(null);
    },
    estimate: (input: RunInput) => void act("estimate", input),
    launch: () => {
      if (quote !== null && pendingId === null) void act("launch", quote);
    },
    fake: (input: RunInput) => void act("fake", input),
  };
}
