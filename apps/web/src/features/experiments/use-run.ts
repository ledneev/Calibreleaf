import { useMutation } from "@tanstack/react-query";
import {
  ApiError,
  createExperiment,
  createPrompt,
  type ExperimentOut,
  getExperiment,
} from "api-client";
import { useRef, useState } from "react";

/**
 * How long Run and cancel wait for an answer. There is no general request timeout in the fetch
 * wrapper (ADR-0006); these two have their own, because their outcome can be checked with a GET.
 */
export const REQUEST_TIMEOUT_MS = 15_000;

export type RunInput = {
  name: string;
  system: string;
  userTemplate: string;
  provider: string;
  model: string;
  maxOutputTokens: number;
};

/**
 * What became of a Run whose answer did not arrive: the prompt request got none (nothing to
 * check, a repeat is harmless), the experiment is being looked up, it does not exist, or the
 * look-up got no answer either.
 */
export type RunCheck = "unreached" | "checking" | "not_created" | "unconfirmed" | null;

/** No answer at all: a network failure, or our own timeout gave up. The server may have acted. */
export function noAnswer(error: unknown): boolean {
  return (
    error instanceof TypeError ||
    (error instanceof DOMException &&
      (error.name === "AbortError" || error.name === "TimeoutError"))
  );
}

/**
 * Launching a run: a prompt with its first version, then the experiment (ADR-0008 sections 2, 4).
 *
 * The experiment's id is chosen here, once per launch, and the server answers a repeat of the
 * same launch with the first one (plan v2, M2). So a Run without an answer is checked with a GET
 * of that id, never sent again on its own, and pressing Run again repeats the same launch safely:
 * the prompt version that already exists is reused and the id stays. Any change to the form is
 * another launch: `changed()` forgets both.
 */
export function useRun(orgId: string, projectId: string, datasetId: string) {
  const launch = useRef({ id: crypto.randomUUID(), promptVersionId: null as string | null });
  // Which request was on its way when the answer did not come.
  const stage = useRef<"prompt" | "experiment">("prompt");
  const [check, setCheck] = useState<RunCheck>(null);

  const mutation = useMutation<ExperimentOut, unknown, RunInput>({
    gcTime: 0,
    mutationFn: async (input) => {
      const signal = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
      let versionId = launch.current.promptVersionId;
      if (versionId === null) {
        stage.current = "prompt";
        const prompt = await createPrompt(
          orgId,
          projectId,
          { name: input.name, system: input.system, user_template: input.userTemplate },
          { signal },
        );
        versionId = prompt.version.id;
        launch.current.promptVersionId = versionId;
      }
      stage.current = "experiment";
      return createExperiment(
        orgId,
        projectId,
        {
          id: launch.current.id,
          name: input.name,
          dataset_id: datasetId,
          prompt_version_id: versionId,
          provider: input.provider,
          model: input.model,
          max_output_tokens: input.maxOutputTokens,
        },
        { signal },
      );
    },
  });

  const run = (input: RunInput, onStarted: (experiment: ExperimentOut) => void) => {
    setCheck(null);
    mutation.mutate(input, {
      onSuccess: (experiment) => {
        mutation.reset();
        onStarted(experiment);
      },
      onError: (failure) => {
        if (!noAnswer(failure)) return;
        if (stage.current === "prompt") {
          setCheck("unreached");
          return;
        }
        // The experiment may exist: ask for it by the id we chose.
        setCheck("checking");
        getExperiment(orgId, launch.current.id, { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) })
          .then((experiment) => {
            mutation.reset();
            setCheck(null);
            onStarted(experiment);
          })
          .catch((reason: unknown) => {
            // A 404 does not prove the first request will never land (it may still be on its way
            // in the server); repeating with the same id is safe either way.
            setCheck(
              reason instanceof ApiError && reason.status === 404 ? "not_created" : "unconfirmed",
            );
          });
      },
    });
  };

  const changed = () => {
    if (launch.current.promptVersionId === null && check === null) return;
    launch.current = { id: crypto.randomUUID(), promptVersionId: null };
    setCheck(null);
  };

  return {
    run,
    changed,
    check,
    busy: mutation.isPending || check === "checking",
    /** An answer from the server that refused the launch (shown by its code). */
    error: noAnswer(mutation.error) ? null : mutation.error,
  };
}
