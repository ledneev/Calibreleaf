import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getGetExperimentQueryKey,
  getListModelsQueryKey,
  getListPromptVersionsQueryKey,
} from "api-client";
import type {
  DatasetOut,
  EstimateOut,
  Summary,
  CreateExperimentBody,
  CellOut,
  ExperimentOut,
  ItemsPage,
  ModelOut,
  MyOrganization,
  CreatePromptBody as PromptIn,
  PromptOut,
  ResultsPage,
  SessionOut,
  VersionMetadata,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { renderRoutes, sessionOf, settle, USER_A, USER_B } from "@/test/harness";
import { server } from "@/test/msw-server";
import { RUN_MESSAGES } from "./messages";
import { templateVariables } from "./template";
import { sameLaunch } from "./checks";

type ExperimentIn = Extract<CreateExperimentBody, { models: unknown }>;
const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT_ID = "00000000-0000-4000-8000-0000000000b1";
const DATASET_ID = "00000000-0000-4000-8000-0000000000d1";
const VERSION_ID = "00000000-0000-4000-8000-0000000000f1";
const PATH = `/orgs/${ORG_ID}/projects/${PROJECT_ID}/datasets/${DATASET_ID}`;
const FAKE: ModelOut = { provider: "fake", model: "fake", max_output_tokens: 16384 };

const CHECK_LIMITS = {
  max_checks_per_experiment: 4,
  experiment_body_max_bytes: 65536,
  check_profile: {
    version: 1,
    schema_max_bytes: 16384,
    schema_max_depth: 10,
    json_check_max_bytes: 65536,
  },
  schema_keywords: ["type", "required", "properties"],
} as const;

const dataset: DatasetOut = {
  id: DATASET_ID,
  project_id: PROJECT_ID,
  name: "Tickets",
  row_count: 2,
  columns: ["question", "score"],
  created_by: USER_A.id,
  created_at: "2026-11-02T00:00:00Z",
};

function experimentOf(body: ExperimentIn): ExperimentOut {
  const cost = {
    state: "fake" as const,
    nominal_usd: "0",
    measured_usd: null,
    estimated_usd: null,
    has_unavailable_cost: false,
  };
  const cell: CellOut = {
    quality: null,
    id: "00000000-0000-4000-8000-0000000000c1",
    prompt_version_id: body.prompt_version_ids[0] ?? "",
    provider: body.models[0]?.provider ?? "",
    model: body.models[0]?.model ?? "",
    max_output_tokens: body.max_output_tokens,
    status: "queued",
    error_code: null,
    finished_at: null,
    prompt_name: body.name,
    version: 1,
    total: 2,
    counts: {},
    unstarted_rows: 0,
    cost,
  };
  return {
    check_profile: body.checks?.length ? CHECK_LIMITS.check_profile : null,
    checks: (body.checks ?? []).map((spec, i) => ({ spec, position: i + 1 })),
    id: body.id,
    project_id: PROJECT_ID,
    dataset_id: body.dataset_id,
    name: body.name,
    status: "queued",
    created_by: USER_A.id,
    created_at: "2026-11-25T00:00:00Z",
    finished_at: null,
    cell,
    cells: [cell],
    cell_count: 1,
    dataset_rows: 2,
    resolved_rows: 0,
    unstarted_rows: 0,
    cost,
    reserved_usd: null,
    released_usd: null,
    overrun_usd: null,
    open_reservations: 0,
    open_reserved_usd: null,
    total: 2,
    counts: {},
  };
}

type Answer = (body: ExperimentIn) => Response | Promise<Response>;

function setup({
  models = [FAKE],
  startPath = PATH,
  launch = [(body) => HttpResponse.json(experimentOf(body), { status: 201 })],
  lookup = () => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 }),
}: {
  models?: ModelOut[];
  startPath?: string;
  launch?: Answer[];
  lookup?: (id: string) => Response | Promise<Response>;
} = {}) {
  const prompts: PromptIn[] = [];
  const launches: ExperimentIn[] = [];
  const lookups: string[] = [];
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [{ id: ORG_ID, name: "Acme", role: "member" }],
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}`, () =>
      HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role: "member" }),
    ),
    http.get(`/api/orgs/${ORG_ID}/datasets/:datasetId/items`, () =>
      HttpResponse.json<ItemsPage>({ dataset, offset: 0, items: [] }),
    ),
    http.get(PROJECT_API + "/prompt-versions", () =>
      HttpResponse.json({ items: [], has_more: false }),
    ),
    http.get("/api/models", () => HttpResponse.json(models)),
    http.get("/api/limits", () =>
      HttpResponse.json({
        names: { dataset_name: { max_chars: 200, max_bytes: 600 } },
        run: {
          ...CHECK_LIMITS,
          max_output_tokens_cap: 16384,
          prompt_text_max_bytes: 20,
          max_calls_per_experiment: 20000,
          max_cells_per_experiment: 12,
        },
      }),
    ),
    http.post(`/api/orgs/${ORG_ID}/projects/${PROJECT_ID}/prompts`, async ({ request }) => {
      const body = (await request.json()) as PromptIn;
      prompts.push(body);
      return HttpResponse.json<PromptOut>(
        {
          id: "00000000-0000-4000-8000-0000000000e1",
          project_id: PROJECT_ID,
          name: body.name,
          created_by: USER_A.id,
          created_at: "2026-11-25T00:00:00Z",
          version: {
            id: body.user_template.startsWith("Original")
              ? "00000000-0000-4000-8000-0000000000f3"
              : VERSION_ID,
            version: 1,
            system: body.system ?? "",
            user_template: body.user_template,
            variables: templateVariables(body.user_template),
            created_at: "2026-11-25T00:00:00Z",
          },
        },
        { status: 201 },
      );
    }),
    http.post(`/api/orgs/${ORG_ID}/projects/${PROJECT_ID}/experiments`, async ({ request }) => {
      const body = (await request.json()) as ExperimentIn;
      launches.push(body);
      return (launch[Math.min(launches.length - 1, launch.length - 1)] as Answer)(body);
    }),
    http.get(`/api/orgs/${ORG_ID}/experiments/:id`, ({ params }) => {
      lookups.push(String(params.id));
      return lookup(String(params.id));
    }),
    // The page a started run leads to.
    http.get(`/api/orgs/${ORG_ID}/experiments/:id/results`, ({ params }) =>
      HttpResponse.json<ResultsPage>({
        experiment: experimentOf({
          id: String(params.id),
          name: "Tickets run",
          dataset_id: DATASET_ID,
          prompt_version_ids: [VERSION_ID],
          models: [{ provider: "fake", model: "fake" }],
          max_output_tokens: 256,
        }),
        offset: 0,
        latencies: [{ cell_id: "00000000-0000-4000-8000-0000000000c1", observed: 0, p50_ms: null }],
        selected_cell_id: "00000000-0000-4000-8000-0000000000c1",
        items: [],
      }),
    ),
  );
  return { ...renderRoutes(startPath, routes), prompts, launches, lookups };
}

const form = () => screen.findByRole("form", { name: "Run a prompt" });

/** Pasted, not typed: user-event reads `{` as the start of a key name. */
async function typeText(box: HTMLElement, text: string) {
  await userEvent.click(box);
  await userEvent.paste(text);
}

async function fillAndRun(template = "Q: {{question}}") {
  const run = await form();
  await typeText(within(run).getByRole("textbox", { name: "Prompt" }), template);
  await userEvent.click(within(run).getByRole("button", { name: "Run" }));
}

describe("the run form on the dataset page", () => {
  test("reports unavailable limits and retries without losing the prompt or launching", async () => {
    const { launches, prompts } = setup();
    let fail: (() => void) | undefined;
    const pending = new Promise<void>((ready) => {
      fail = ready;
    });
    // A definitive response avoids the query client's automatic 5xx retry.
    const unavailable = async () => {
      await pending;
      const error = { code: "synthetic-private-diagnostic" };
      return HttpResponse.json({ error }, { status: 404 });
    };
    server.use(http.get("/api/limits", unavailable, { once: true }));
    const run = await form();
    const prompt = within(run).getByRole("textbox", { name: "Prompt" });
    try {
      expect(within(run).getByText("Loading check limits…")).toBeVisible();
      await typeText(prompt, "{{question}}");
    } finally {
      fail?.();
    }
    const retry = await within(run).findByRole("button", { name: "Retry limits" });
    expect(within(run).getByText(/Quality checks are unavailable/)).toBeVisible();
    expect(screen.queryByText(/synthetic-private/)).toBeNull();
    await userEvent.click(retry);
    expect(await within(run).findByRole("button", { name: "Add check" })).toBeEnabled();
    expect(prompt).toHaveValue("{{question}}");
    expect(launches).toHaveLength(0);
    expect(prompts).toHaveLength(0);
  });

  test("no models (production today): says so, offers no form", async () => {
    setup({ models: [] });

    expect(await screen.findByText(RUN_MESSAGES.no_models)).toBeVisible();
    expect(screen.queryByRole("form", { name: "Run a prompt" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Run" })).toBeNull();
  });

  test("Run: a prompt, then the experiment with a fresh id, then the run's page", async () => {
    const { prompts, launches, address } = setup();

    await fillAndRun();

    await screen.findByRole("heading", { name: "Tickets run", level: 1 });
    expect(address()).toBe(`/orgs/${ORG_ID}/experiments/${launches[0]?.id ?? ""}`);
    expect(prompts).toEqual([
      { name: "Tickets run", system: "", user_template: "Q: {{question}}" },
    ]);
    expect(launches).toHaveLength(1);
    expect(launches[0]).toMatchObject({
      name: "Tickets run",
      dataset_id: DATASET_ID,
      prompt_version_ids: [VERSION_ID],
      models: [{ provider: "fake", model: "fake" }],
      max_output_tokens: 256,
    });
    expect(launches[0]?.id).toMatch(/^[0-9a-f-]{36}$/);
  });

  test("checked before sending: a column the dataset lacks, an empty prompt, the limits", async () => {
    const { prompts } = setup();
    const run = await form();
    const prompt = within(run).getByRole("textbox", { name: "Prompt" });

    await userEvent.click(within(run).getByRole("button", { name: "Run" }));
    expect(prompt).toHaveAccessibleDescription(RUN_MESSAGES.template_required);

    await typeText(prompt, "{{answer}}");
    await userEvent.click(within(run).getByRole("button", { name: "Run" }));
    expect(prompt).toHaveAccessibleDescription(RUN_MESSAGES.columns_missing(["answer"]));

    await userEvent.clear(prompt);
    await userEvent.type(prompt, "x".repeat(21)); // the test limit is 20 bytes
    await userEvent.click(within(run).getByRole("button", { name: "Run" }));
    expect(prompt).toHaveAccessibleDescription(RUN_MESSAGES.text_too_long);

    const tokens = within(run).getByRole("textbox", { name: "Max output tokens" });
    await userEvent.clear(tokens);
    await userEvent.type(tokens, "16385");
    await userEvent.click(within(run).getByRole("button", { name: "Run" }));
    expect(tokens).toHaveAccessibleDescription(RUN_MESSAGES.tokens_invalid(16384));

    await settle();
    expect(prompts).toEqual([]);
  });

  test("while Run is on its way the fields are read-only, not disabled: focus stays put", async () => {
    // Never answers, so the Run stays in flight for the whole test.
    setup({ launch: [() => new Promise<Response>(() => undefined)] });
    const run = await form();
    await typeText(within(run).getByRole("textbox", { name: "Prompt" }), "Q: {{question}}");
    const name = within(run).getByRole("textbox", { name: "Name" });

    await userEvent.click(name);
    await userEvent.keyboard("{Enter}"); // implicit submit from the field

    const button = within(run).getByRole("button", { name: "Run" });
    await waitFor(() => {
      expect(button).toHaveAttribute("aria-busy", "true");
    });
    expect(name).toHaveFocus();
    expect(name).not.toBeDisabled();
    expect(name).toHaveAttribute("readonly");
    await userEvent.type(name, "x");
    expect(name).toHaveValue("Tickets run");
    for (const label of ["System message (optional)", "Prompt", "Max output tokens"]) {
      const field = within(run).getByRole("textbox", { name: label });
      expect(field).not.toBeDisabled();
      expect(field).toHaveAttribute("readonly");
    }
  });

  test("a refusal for one field is shown at that field", async () => {
    const { launches } = setup({
      launch: [
        () =>
          HttpResponse.json({ error: { code: "max_output_tokens_too_large" } }, { status: 422 }),
      ],
    });

    await fillAndRun();

    const tokens = within(await form()).getByRole("textbox", { name: "Max output tokens" });
    await waitFor(() => {
      expect(tokens).toHaveAccessibleDescription(
        "The output limit is too high for this model. Choose a lower one.",
      );
    });
    expect(launches).toHaveLength(1);
  });

  test("no answer: checks by the id, finds the run and goes there; nothing is sent again", async () => {
    let started: ExperimentOut | undefined;
    const { launches, lookups, address } = setup({
      launch: [
        (body) => {
          started = experimentOf(body);
          return HttpResponse.error(); // the server acted, the answer was lost
        },
      ],
      lookup: () => HttpResponse.json(started),
    });

    await fillAndRun();

    await screen.findByRole("heading", { name: "Tickets run", level: 1 });
    expect(lookups).toEqual([launches[0]?.id]);
    expect(address()).toBe(`/orgs/${ORG_ID}/experiments/${launches[0]?.id ?? ""}`);
    await settle();
    expect(launches).toHaveLength(1);
  });

  test("no answer and not found: says so; Run again repeats the same launch, one prompt", async () => {
    const { prompts, launches } = setup({
      launch: [
        () => HttpResponse.error(),
        (body) => HttpResponse.json(experimentOf(body), { status: 201 }),
      ],
    });

    await fillAndRun();

    expect(await screen.findByText(RUN_MESSAGES.not_created)).toBeVisible();
    await settle();
    expect(launches).toHaveLength(1); // never repeated on its own

    await userEvent.click(within(await form()).getByRole("button", { name: "Run" }));

    await screen.findByRole("heading", { name: "Tickets run", level: 1 });
    expect(launches).toHaveLength(2);
    expect(launches[1]?.id).toBe(launches[0]?.id);
    expect(prompts).toHaveLength(1); // the version from the first try is reused
  });

  test("a change after an unconfirmed Run is another launch: a new id", async () => {
    const { launches } = setup({
      launch: [
        () => HttpResponse.error(),
        (body) => HttpResponse.json(experimentOf(body), { status: 201 }),
      ],
    });
    await fillAndRun();
    await screen.findByText(RUN_MESSAGES.not_created);

    await userEvent.type(within(await form()).getByRole("textbox", { name: "Prompt" }), "!");
    await userEvent.click(within(await form()).getByRole("button", { name: "Run" }));

    await screen.findByRole("heading", { name: "Tickets run", level: 1 });
    expect(launches[1]?.id).not.toBe(launches[0]?.id);
  });

  test("our own timeout counts as no answer: the run is checked, not sent again", async () => {
    // AbortSignal.timeout runs on the platform's clock; give it a short one for the test.
    const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation(() => {
      const controller = new AbortController();
      setTimeout(() => {
        controller.abort(new DOMException("timed out", "TimeoutError"));
      }, 20);
      return controller.signal;
    });
    const { launches, lookups } = setup({
      launch: [
        // Never answers; only our timeout ends the wait.
        () => new Promise<Response>(() => undefined),
      ],
    });
    try {
      await fillAndRun("plain");

      expect(await screen.findByText(RUN_MESSAGES.not_created)).toBeVisible();
      expect(lookups).toEqual([launches[0]?.id]);
      expect(launches).toHaveLength(1);
    } finally {
      timeout.mockRestore();
    }
  });
});

const GROQ: ModelOut = { provider: "groq", model: "synthetic-model", max_output_tokens: 128 };
const PROJECT_API = `/api/orgs/${ORG_ID}/projects/${PROJECT_ID}`;
const QUOTE: EstimateOut = {
  fingerprint: "0".repeat(64),
  cell_count: 1,
  base_calls: 2,
  row_authorization_cap: 9,
  cells: [
    {
      provider: "groq",
      model: GROQ.model,
      prompt_version_id: VERSION_ID,
      max_calls: 18,
      max_tokens: 100,
      nominal_reserve_usd: "0.000001725",
    },
  ],
  rows: 2,
  max_calls: 18,
  max_tokens: 100,
  nominal_reserve_usd: "0.000001725",
  price_table_version: 1,
  estimated_seconds: 1,
  warnings: ["tpd_unconfirmed"],
};

function pricedEndpoints(
  estimate: () => Response | Promise<Response> = () => HttpResponse.json(QUOTE),
) {
  server.use(
    http.post(PROJECT_API + "/experiments/estimate", estimate),
    http.get(`/api/orgs/${ORG_ID}/provider-keys`, () =>
      HttpResponse.json([{ provider: "groq", status: "valid", last_used_at: null }]),
    ),
    http.get(`/api/orgs/${ORG_ID}/budget`, () =>
      HttpResponse.json<Summary>({
        pool_total_usd: "1",
        available_usd: "1",
        measured_actual_usd: "0",
        estimated_actual_usd: "0",
        pending_estimated_usd: "0",
        open_reserved_usd: "0",
        unknown_count: 0,
        failed_estimated_count: 0,
        pool_revision: 1,
      }),
    ),
  );
}

async function requestEstimate() {
  const panel = await form();
  await userEvent.click(within(panel).getByRole("checkbox", { name: "groq / synthetic-model" }));
  await typeText(within(panel).getByRole("textbox", { name: "Prompt" }), "{{question}}");
  await userEvent.click(within(panel).getByRole("button", { name: "Get estimate" }));
}

test.each(["marker", "cleanup", "other run", "transition"])("refusal during %s", async (step) => {
  pricedEndpoints();
  const path = PATH + "?from=history";
  let refuse!: () => void;
  const response = new Promise<Response>((resolve) => {
    refuse = () => {
      resolve(HttpResponse.json({ error: { code: "conflict" } }, { status: 409 }));
    };
  });
  const { address, router, lookups, launches, navigations } = setup({
    models: [GROQ],
    startPath: path,
    launch: [() => response],
  });
  // Delay either URL commit beyond the first idle render after the 409.
  if (step === "marker")
    router.getBlocker(step, ({ nextLocation }) => nextLocation.search.includes("pendingRun="));
  await requestEstimate();
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await waitFor(() => {
    expect(launches).toHaveLength(1);
  });
  const marker = path + "&pendingRun=" + String(launches[0]?.id);
  expect(address()).toBe(step === "marker" ? path : marker);
  const other = path + "&pendingRun=" + VERSION_ID;
  if (step === "other run") await act(() => router.navigate(other));
  if (step === "cleanup") router.getBlocker(step, () => true);
  if (step === "transition") {
    await act(async () => {
      await router.navigate(other);
      expect(address()).toBe(other);
      refuse();
      await settle();
    });
  } else act(refuse);
  if (step === "other run" || step === "transition") {
    await screen.findByText(/Run not confirmed yet/);
    expect(address()).toBe(other);
    expect(screen.queryByText(/conflicts with a recent change/)).not.toBeInTheDocument();
    expect(lookups).toEqual([VERSION_ID]);
  } else {
    const blocker = () => router.state.blockers.get(step);
    await waitFor(() => {
      expect(blocker()?.state).toBe("blocked");
    });
    await act(settle);
    expect(lookups).toEqual([]);
    expect(screen.getByText(RUN_MESSAGES.conflict)).toBeVisible();
    act(() => {
      blocker()?.proceed?.();
    });
    await waitFor(() => {
      expect(navigations).toEqual([marker, path]);
    });
    router.deleteBlocker(step);
    await userEvent.click(screen.getByRole("button", { name: "Get estimate" }));
    expect(await screen.findByRole("button", { name: "Run experiment" })).toBeEnabled();
    expect(lookups).toEqual([]);
  }
  expect(launches).toHaveLength(1);
});

test("a rejected replay after an ambiguous launch leaves the original UUID recoverable", async () => {
  let committed: ExperimentOut | undefined;
  let found = false;
  pricedEndpoints();
  const { address, launches, prompts } = setup({
    models: [GROQ],
    launch: [
      (body) => {
        committed = experimentOf(body);
        return HttpResponse.error();
      },
      () => HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 }),
    ],
    lookup: () =>
      found
        ? HttpResponse.json(committed)
        : HttpResponse.json({ error: { code: "not_found" } }, { status: 404 }),
  });
  await requestEstimate();
  expect(await screen.findByText("$0.000001725")).toBeVisible();
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await screen.findByText(/Run not confirmed yet/);
  const marker = address();
  expect(marker).toBe(PATH + "?pendingRun=" + (launches[0]?.id ?? ""));
  await userEvent.click(await screen.findByRole("button", { name: "Retry original launch" }));
  await waitFor(() => {
    expect(launches).toHaveLength(2);
  });
  expect(launches[1]).toEqual(launches[0]);
  expect(prompts).toHaveLength(1);
  expect(address()).toBe(marker);
  found = true;
  await userEvent.click(await screen.findByRole("button", { name: "Check again" }));
  await waitFor(() => {
    expect(address()).toBe(`/orgs/${ORG_ID}/experiments/${launches[0]?.id ?? ""}`);
  });
});

test("a deferred estimate cannot restore a draft after leaving the dataset", async () => {
  let complete: ((value: Response) => void) | undefined;
  const response = new Promise<Response>((resolve) => {
    complete = resolve;
  });
  let calls = 0;
  pricedEndpoints(() => {
    calls += 1;
    return response;
  });
  const { router, launches } = setup({ models: [GROQ] });
  await requestEstimate();
  await waitFor(() => {
    expect(calls).toBe(1);
  });
  await act(async () => {
    await router.navigate(`/orgs/${ORG_ID}/budget`);
  });
  complete?.(HttpResponse.json(QUOTE));
  await act(async () => {
    await router.navigate(PATH);
  });
  const current = await form();
  expect(within(current).getByRole("textbox", { name: "Prompt" })).toHaveValue("");
  expect(screen.queryByText("Estimated reserve", { exact: true })).not.toBeInTheDocument();
  expect(launches).toHaveLength(0);
});

test("a reloaded pending URL offers unverified inspection even with an empty catalog", async () => {
  const original = experimentOf({
    id: "00000000-0000-4000-8000-000000000033",
    name: "Recovered",
    dataset_id: DATASET_ID,
    prompt_version_ids: [VERSION_ID],
    models: [{ provider: GROQ.provider, model: GROQ.model }],
    max_output_tokens: 16,
  });
  const { address, launches } = setup({
    models: [],
    startPath: PATH + "?pendingRun=" + original.id,
    lookup: () => HttpResponse.json(original),
  });
  const inspect = await screen.findByRole("link", { name: "Open saved run" });
  expect(await screen.findByText(/original settings could not be verified/)).toBeVisible();
  expect(screen.queryByText("Retry original launch")).not.toBeInTheDocument();
  expect(address()).toBe(PATH + "?pendingRun=" + original.id);
  await userEvent.click(inspect);
  await waitFor(() => {
    expect(address()).toBe(`/orgs/${ORG_ID}/experiments/${original.id}`);
  });
  expect(launches).toHaveLength(0);
});

test("an empty catalog retires a quote without silently replacing the visible prompt", async () => {
  pricedEndpoints();
  const { queryClient, launches } = setup({ models: [GROQ] });
  await requestEstimate();
  expect(await screen.findByRole("button", { name: "Run experiment" })).toBeVisible();
  expect(screen.getByText("Estimate ready. Review the reserve before launching.")).toHaveAttribute(
    "role",
    "status",
  );

  act(() => {
    queryClient.setQueryData(getListModelsQueryKey(), []);
  });
  await screen.findByText("This model is no longer available. Choose another model.");
  expect(screen.queryByRole("button", { name: "Run experiment" })).not.toBeInTheDocument();
  act(() => {
    queryClient.setQueryData(getListModelsQueryKey(), [GROQ]);
  });
  await screen.findByRole("checkbox", { name: "groq / synthetic-model" });
  expect(screen.getByRole("textbox", { name: "Prompt" })).toHaveValue("{{question}}");
  expect(screen.queryByRole("button", { name: "Run experiment" })).not.toBeInTheDocument();
  expect(launches).toHaveLength(0);
});

const SECOND: ModelOut = { ...GROQ, model: "second", max_output_tokens: 32 };
const OLD: VersionMetadata = {
  id: VERSION_ID,
  prompt_id: "00000000-0000-4000-8000-0000000000e1",
  name: "Saved",
  version: 1,
  latest_version: 2,
  created_at: "2026-11-25T00:00:00Z",
  can_append: false,
  variables: ["question"],
  has_literal_open_braces: false,
};
const NEW = { ...OLD, version: 2, id: "00000000-0000-4000-8000-0000000000f2" };

function matrixForm({ cells = 4, calls = 8 } = {}) {
  pricedEndpoints();
  const api = setup({ models: [FAKE, GROQ, SECOND] });
  const selections: unknown[] = [];
  const reads: string[] = [];
  server.use(
    http.get("/api/limits", () =>
      HttpResponse.json({
        names: { dataset_name: { max_chars: 200, max_bytes: 600 } },
        run: {
          ...CHECK_LIMITS,
          max_output_tokens_cap: 512,
          prompt_text_max_bytes: 40,
          max_calls_per_experiment: calls,
          max_cells_per_experiment: cells,
        },
      }),
    ),
    http.get(PROJECT_API + "/prompt-versions", () =>
      HttpResponse.json({ items: [NEW, OLD], has_more: false }),
    ),
    http.get(PROJECT_API + "/prompt-versions/:id", ({ params }) => {
      reads.push(String(params.id));
      const item = params.id === NEW.id ? NEW : OLD;
      return HttpResponse.json<PromptOut>({
        id: OLD.prompt_id,
        name: OLD.name,
        project_id: PROJECT_ID,
        created_by: USER_B.id,
        created_at: OLD.created_at,
        version: {
          id: item.id,
          version: item.version,
          system: "",
          user_template: item === OLD ? "Original {{question}}" : "{{question}} {{q-a}}",
          variables: OLD.variables,
          created_at: OLD.created_at,
        },
      });
    }),
    http.post(PROJECT_API + "/experiments/estimate", async ({ request }) => {
      selections.push(await request.json());
      return HttpResponse.json<EstimateOut>({
        ...QUOTE,
        cell_count: 4,
        base_calls: 8,
        max_calls: 72,
        max_tokens: 400,
        nominal_reserve_usd: "0.0000069",
        cells: [GROQ, SECOND].flatMap((m) =>
          [OLD, NEW].map((v) => ({
            model: m.model,
            provider: m.provider,
            prompt_version_id: v.id,
            max_calls: 18,
            max_tokens: 100,
            nominal_reserve_usd: "0.000001725",
          })),
        ),
      });
    }),
  );
  return { ...api, selections, reads };
}

describe("prompt inputs", () => {
  const confirmation = { name: /I intend to send double braces as text/ };
  const consent = () => screen.getByRole("checkbox", confirmation);
  const oldServer = { ...OLD, has_literal_open_braces: undefined };
  const mixed = { ...NEW, has_literal_open_braces: true };
  const versionKey = getListPromptVersionsQueryKey(ORG_ID, PROJECT_ID);

  function list(...items: unknown[]) {
    server.use(
      http.get(PROJECT_API + "/prompt-versions", () =>
        HttpResponse.json({ items, has_more: false }),
      ),
    );
  }

  test("a reference removes only its own suggestion and still blocks a conflicting input", async () => {
    const { launches } = matrixForm();
    const panel = within(await form());
    await userEvent.click(await panel.findByRole("button", { name: "Add check" }));
    const column = panel.getByRole("combobox", { name: /Expected column/ });
    await userEvent.selectOptions(column, "question");
    const prompt = panel.getByRole("textbox", { name: "Prompt" });
    expect(prompt).not.toHaveAccessibleDescription(/\{\{question\}\}/);
    expect(prompt).toHaveAccessibleDescription(/\{\{score\}\}/);
    await userEvent.click(panel.getByRole("checkbox", { name: /Saved · v2/ }));
    await userEvent.click(panel.getByRole("button", { name: "Run" }));
    expect(await panel.findByText(/selected prompt uses this column/)).toBeVisible();
    expect(launches).toHaveLength(0);
    await userEvent.selectOptions(column, "score");
    expect(prompt).toHaveAccessibleDescription(/\{\{question\}\}/);
  });

  test("a constant has no prompt inputs even when the static system message contains braces", async () => {
    const { launches, prompts } = setup();
    list({ ...NEW, variables: ["missing"] });
    const panel = within(await form());
    expect(await panel.findByRole("checkbox", { name: /Missing columns missing/ })).toBeDisabled();
    await typeText(panel.getByLabelText(/System message/), "{{ x }}");
    await typeText(panel.getByLabelText("Prompt"), "Constant");
    expect(panel.getByLabelText("Prompt")).toHaveAccessibleDescription(/No dataset fields used/);
    expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
    await userEvent.click(panel.getByRole("button", { name: "Run" }));
    await waitFor(() => {
      expect(launches).toHaveLength(1);
    });
    expect(prompts[0]?.system).toBe("{{ x }}");
  });

  test("opening a different version never substitutes it for the checked one", async () => {
    const { launches, reads } = matrixForm();
    list(mixed, OLD);
    const panel = within(await form());
    const v2 = await panel.findByRole("checkbox", { name: /Saved · v2/ });
    await userEvent.click(v2);
    await userEvent.click(panel.getByRole("button", { name: /Open Saved · v1/ }));
    await panel.findByDisplayValue("Original {{question}}");
    expect(consent()).toHaveAccessibleDescription(/Saved · v2 .*Uses question/);
    await userEvent.click(panel.getByRole("button", { name: "Run" }));
    expect(launches).toHaveLength(0);
    await userEvent.click(v2);
    await userEvent.click(panel.getByRole("checkbox", { name: /Saved · v1/ }));
    await userEvent.click(panel.getByRole("button", { name: /Open Saved · v2/ }));
    await panel.findByDisplayValue("{{question}} {{q-a}}");
    expect(reads).toEqual([OLD.id, NEW.id]);
    expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
    await userEvent.click(panel.getByRole("button", { name: "Run" }));
    await waitFor(() => {
      expect(launches).toHaveLength(1);
    });
    expect(launches[0]?.prompt_version_ids).toEqual([OLD.id]);
  });
  test.each([false, true])(
    "Open verifies an unknown quoted version without replacing the estimate, literal=%s",
    async (literal) => {
      const { launches, selections, reads, queryClient } = matrixForm();
      const version = literal ? NEW : OLD;
      const unknown = { ...version, has_literal_open_braces: undefined };
      list(unknown);
      const panel = within(await form());
      const selected = await panel.findByRole("checkbox", { name: /Saved · v/ });
      await userEvent.click(selected);
      expect(panel.getByRole("button", { name: "Run" })).toBeDisabled();
      expect(panel.getByText(/Use Open in Saved versions/)).toBeVisible();
      await userEvent.click(panel.getByRole("checkbox", { name: "groq / synthetic-model" }));
      await userEvent.click(panel.getByRole("button", { name: "Get estimate" }));
      const launch = await panel.findByRole("button", { name: "Run experiment" });
      expect(launch).toBeDisabled();
      expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
      await userEvent.click(launch);
      expect(launches).toHaveLength(0);
      expect(reads).toEqual([]);
      await userEvent.click(panel.getByRole("button", { name: /Open Saved/ }));
      await waitFor(() => {
        expect(launch).toBeEnabled();
      });
      expect(reads).toEqual([version.id]);
      expect(selected).toBeChecked();
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      if (literal) {
        await userEvent.click(launch);
        expect(consent()).toHaveFocus();
        expect(launches).toHaveLength(0);
        await userEvent.keyboard(" ");
      } else {
        expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
      }
      expect(selections).toHaveLength(1);
      expect(panel.getByText("Estimated reserve")).toBeVisible();
      await userEvent.click(launch);
      await waitFor(() => {
        expect(launches).toHaveLength(1);
      });
      expect(launches[0]).toMatchObject({
        prompt_version_ids: [version.id],
        estimate_fingerprint: QUOTE.fingerprint,
      });
    },
  );

  test.each([false, true])(
    "a refreshed page verifies a selected version without Open, literal=%s",
    async (literal) => {
      const { queryClient, reads, launches } = matrixForm();
      list(oldServer);
      const panel = within(await form());
      const selected = await panel.findByRole("checkbox", { name: /Saved · v1/ });
      await userEvent.click(selected);
      const run = panel.getByRole("button", { name: "Run" });
      expect(run).toBeDisabled();
      await userEvent.click(panel.getByRole("textbox", { name: "Name" }));
      await userEvent.keyboard("{Enter}");
      expect(launches).toHaveLength(0);
      list({ ...OLD, has_literal_open_braces: literal });
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      await waitFor(() => {
        expect(run).toBeEnabled();
      });
      expect(selected).toBeChecked();
      if (literal) expect(consent()).not.toBeChecked();
      else expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
      list(oldServer);
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      expect(run).toBeEnabled();
      if (literal) expect(consent()).not.toBeChecked();
      await typeText(panel.getByLabelText("Prompt"), "Unsaved");
      list(OLD);
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      expect(panel.getByLabelText("Prompt")).toHaveValue("Unsaved");
      expect(run).toBeDisabled();
      expect(reads).toEqual([]);
    },
  );

  test.each([{ ...OLD, has_literal_open_braces: true }, NEW, { ...OLD, variables: ["score"] }])(
    "a conflict between the list and the explicit text blocks launch until resolved %#",
    async (item) => {
      const { queryClient, launches } = matrixForm();
      list(item);
      const panel = within(await form());
      const choice = await panel.findByRole("checkbox", { name: /Saved · v/ });
      await userEvent.click(choice);
      if (item.has_literal_open_braces) await userEvent.click(consent());
      await userEvent.click(panel.getByRole("button", { name: /Open Saved/ }));
      expect(await panel.findByText(/details disagree/)).toBeVisible();
      const run = panel.getByRole("button", { name: "Run" });
      expect(run).toBeDisabled();
      expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
      // An older page cannot resolve a conflict, even across a deselection.
      list({ ...item, has_literal_open_braces: undefined });
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      await userEvent.click(choice);
      await userEvent.click(choice);
      expect(run).toBeDisabled();
      expect(panel.getByText(/details disagree/)).toBeVisible();
      expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
      await userEvent.click(run);
      expect(launches).toHaveLength(0);
      list(item.id === OLD.id ? OLD : mixed);
      await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
      await waitFor(() => {
        expect(run).toBeEnabled();
      });
      if (item.id === NEW.id) expect(consent()).not.toBeChecked();
    },
  );
  test("a literal quick run requires consent before save and reuses the body after a lost response", async () => {
    const { prompts, launches, lookups } = setup({
      launch: [() => HttpResponse.error(), (body) => HttpResponse.json(experimentOf(body))],
    });
    const panel = within(await form());
    await typeText(panel.getByLabelText("Prompt"), "{{q-a}}");
    const run = panel.getByRole("button", { name: "Run" });
    await userEvent.click(panel.getByLabelText("Name"));
    await userEvent.keyboard("{Enter}");
    expect(consent()).toHaveFocus();
    expect(prompts).toEqual([]);
    expect(launches).toEqual([]);
    await userEvent.keyboard(" ");
    await userEvent.type(panel.getByLabelText("Name"), "!");
    expect(consent()).not.toBeChecked();
    await userEvent.click(consent());
    await userEvent.click(run);
    await panel.findByText(RUN_MESSAGES.not_created);
    expect(launches).toHaveLength(1);
    expect(lookups).toEqual([launches[0]?.id]);
    expect(consent()).not.toBeChecked();
    await userEvent.click(run);
    expect(launches).toHaveLength(1);
    await userEvent.click(consent());
    await userEvent.click(run);
    await waitFor(() => {
      expect(launches).toHaveLength(2);
    });
    expect(launches[1]).toEqual(launches[0]);
    expect(prompts).toHaveLength(1);
  });

  test("confirmation follows the selected warnings, not the editor or another estimate", async () => {
    const { queryClient, launches, selections } = matrixForm();
    list(mixed, OLD);
    const panel = await selectMatrix();
    await userEvent.click(panel.getByRole("button", { name: "Get estimate" }));
    const launch = () => panel.getByRole("button", { name: "Run experiment" });
    await panel.findByRole("checkbox", confirmation);
    await userEvent.click(consent());
    await userEvent.click(panel.getByRole("button", { name: /Open Saved · v1/ }));
    await panel.findByDisplayValue("Original {{question}}");
    expect(consent()).toBeChecked();
    await userEvent.click(panel.getByRole("button", { name: "Refresh estimate" }));
    await waitFor(() => {
      expect(selections).toHaveLength(2);
    });
    expect(await panel.findByRole("checkbox", confirmation)).not.toBeChecked();
    await userEvent.click(panel.getByRole("checkbox", { name: /Saved · v1/ }));
    expect(panel.queryByRole("button", { name: "Run experiment" })).toBeNull();
    await userEvent.click(panel.getByRole("button", { name: "Get estimate" }));
    await userEvent.click(await panel.findByRole("checkbox", confirmation));
    list(NEW, OLD);
    await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
    await waitFor(() => {
      expect(panel.queryByRole("checkbox", confirmation)).toBeNull();
    });
    list(mixed, OLD);
    await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
    expect(await panel.findByRole("checkbox", confirmation)).not.toBeChecked();
    await userEvent.click(launch());
    expect(launches).toHaveLength(0);
    expect(selections).toHaveLength(3);
  });

  test("a late Open cannot check the same version on a different dataset", async () => {
    const { router, launches } = matrixForm();
    list(oldServer);
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((ready) => {
      resolve = ready;
    });
    let reads = 0;
    server.use(
      http.get(PROJECT_API + "/prompt-versions/:id", () => {
        reads++;
        return pending;
      }),
    );
    const first = within(await form());
    await userEvent.click(await first.findByRole("button", { name: /Open Saved/ }));
    await waitFor(() => {
      expect(reads).toBe(1);
    });
    const other = DATASET_ID.slice(0, -1) + "2";
    server.use(
      http.get(`/api/orgs/${ORG_ID}/datasets/${other}/items`, () =>
        HttpResponse.json<ItemsPage>({ dataset: { ...dataset, id: other }, offset: 0, items: [] }),
      ),
    );
    await act(() => router.navigate(PATH.replace(DATASET_ID, other)));
    const panel = within(await form());
    await userEvent.click(await panel.findByRole("checkbox", { name: /Saved · v1/ }));
    resolve(
      HttpResponse.json({
        id: OLD.prompt_id,
        project_id: PROJECT_ID,
        version: { id: OLD.id, system: "", user_template: "{{question}}", variables: ["question"] },
      }),
    );
    await settle();
    expect(panel.getByLabelText("Prompt")).toHaveValue("");
    expect(panel.getByRole("button", { name: "Run" })).toBeDisabled();
    expect(panel.getByText(/Use Open in Saved versions/)).toBeVisible();
    expect(launches).toHaveLength(0);
  });

  test("saving an edited version as a new prompt verifies only the new ID", async () => {
    const { prompts, launches } = matrixForm();
    list(OLD);
    const panel = within(await form());
    await userEvent.click(await panel.findByRole("button", { name: /Open Saved/ }));
    await typeText(await panel.findByDisplayValue("Original {{question}}"), " {{ x }}");
    await userEvent.click(panel.getByRole("button", { name: "Save as new prompt" }));
    expect(await panel.findByRole("checkbox", confirmation)).not.toBeChecked();
    expect(consent()).toHaveAccessibleDescription(/Tickets run · v1/);
    expect(panel.getByRole("checkbox", { name: /Saved · v1/ })).not.toBeChecked();
    expect(prompts).toHaveLength(1);
    expect(launches).toHaveLength(0);
  });

  test("a quick save cannot substitute a different template and launch it immediately", async () => {
    const { launches } = matrixForm();
    list();
    server.use(
      http.post(PROJECT_API + "/prompts", () =>
        HttpResponse.json(
          {
            id: OLD.prompt_id,
            name: OLD.name,
            project_id: PROJECT_ID,
            version: {
              id: OLD.id,
              version: 1,
              system: "",
              created_at: OLD.created_at,
              user_template: "{{question}} {{q-a}}",
              variables: OLD.variables,
            },
          },
          { status: 201 },
        ),
      ),
    );
    await fillAndRun("{{question}}");
    const panel = within(await form());
    expect(await panel.findByText(/details disagree/)).toBeVisible();
    expect(panel.getByRole("button", { name: "Run" })).toBeDisabled();
    expect(launches).toHaveLength(0);
  });

  test("a changed warning cannot block replay of an already submitted priced body", async () => {
    pricedEndpoints();
    const { launches, queryClient } = setup({
      models: [GROQ],
      launch: [() => HttpResponse.error(), (body) => HttpResponse.json(experimentOf(body))],
    });
    list({ ...OLD, has_literal_open_braces: true });
    server.use(
      http.get(PROJECT_API + "/prompt-versions/:id", () =>
        HttpResponse.json({
          id: OLD.prompt_id,
          project_id: PROJECT_ID,
          version: {
            id: OLD.id,
            system: "",
            user_template: "{{question}} {{q-a}}",
            variables: OLD.variables,
          },
        }),
      ),
    );
    const panel = within(await form());
    await userEvent.click(panel.getByRole("checkbox", { name: "groq / synthetic-model" }));
    await userEvent.click(await panel.findByRole("checkbox", { name: /Saved · v1/ }));
    await userEvent.click(panel.getByRole("button", { name: /Open Saved/ }));
    await panel.findByDisplayValue("{{question}} {{q-a}}");
    await userEvent.click(panel.getByRole("button", { name: "Get estimate" }));
    await userEvent.click(await panel.findByRole("checkbox", confirmation));
    await userEvent.click(panel.getByRole("button", { name: "Run experiment" }));
    const retry = await screen.findByRole("button", { name: "Retry original launch" });
    // The refreshed flag now contradicts the opened text. This would block a new launch.
    list(OLD);
    await act(() => queryClient.refetchQueries({ queryKey: versionKey }));
    expect(launches).toHaveLength(1);
    expect(screen.queryByRole("checkbox", confirmation)).toBeNull();
    await userEvent.click(retry);
    await waitFor(() => {
      expect(launches).toHaveLength(2);
    });
    expect(launches[1]).toEqual(launches[0]);
    expect(launches[0]?.estimate_fingerprint).toBe(QUOTE.fingerprint);
  });

  test("suggests only complete variable names, while reference columns keep their own rules", async () => {
    setup();
    server.use(
      http.get(`/api/orgs/${ORG_ID}/datasets/:datasetId/items`, () =>
        HttpResponse.json<ItemsPage>({
          dataset: { ...dataset, columns: ["user question", "user_question", "right answer"] },
          offset: 0,
          items: [
            { "user question": "Red", user_question: "Red", "right answer": "echo: red" },
            { "user question": "Blue", user_question: "Blue", "right answer": "echo: blue" },
          ],
        }),
      ),
    );
    const panel = within(await form());
    const prompt = panel.getByRole("textbox", { name: "Prompt" });
    expect(prompt).toHaveAccessibleDescription(/\{\{user_question\}\}/);
    expect(prompt).not.toHaveAccessibleDescription(/\{\{user question\}\}/);
    await userEvent.click(await panel.findByRole("button", { name: "Add check" }));
    const column = panel.getByRole("combobox", { name: /Expected column/ });
    await userEvent.selectOptions(column, "right answer");
    expect(column).toHaveValue("right answer");
    await userEvent.selectOptions(column, "user_question");
    expect(prompt).toHaveAccessibleDescription(/same text for every row/);
    expect(prompt).toHaveAccessibleDescription(/rename it in your file and upload a new dataset/);
  });

  test("selecting a mixed version without Open cannot launch silently", async () => {
    const { launches, reads } = matrixForm();
    server.use(
      http.get(PROJECT_API + "/prompt-versions", () =>
        HttpResponse.json({ items: [{ ...OLD, has_literal_open_braces: true }], has_more: false }),
      ),
    );
    const panel = within(await form());
    await userEvent.click(await panel.findByRole("checkbox", { name: /Saved · v1/ }));
    expect(panel.getByRole("textbox", { name: "Prompt" })).toHaveValue("");
    await userEvent.click(panel.getByRole("button", { name: "Run" }));
    await settle();
    expect(reads).toHaveLength(0);
    expect(launches).toHaveLength(0);
    expect(
      panel.getByRole("checkbox", { name: /I intend to send double braces as text/ }),
    ).toHaveFocus();
  });
});

async function selectMatrix() {
  const panel = within(await form());
  const local = panel.getByRole("checkbox", { name: "fake / fake" });
  expect(local).toBeChecked();
  for (const name of [/groq \/ synthetic-model/, /groq \/ second/, /Saved · v1/, /Saved · v2/]) {
    const target = await panel.findByRole("checkbox", { name });
    expect(target).not.toBeChecked();
    target.focus();
    await userEvent.keyboard(" ");
    expect(target).toBeChecked();
  }
  expect(local).not.toBeChecked();
  expect(panel.getByRole("textbox", { name: "Max output tokens" })).toHaveValue("32");
  return panel;
}

test("keyboard matrix selection uses saved ids, the shared minimum and the accepted fingerprint", async () => {
  const { prompts, launches, selections, reads } = matrixForm();
  const panel = await selectMatrix();
  expect(await screen.findByText("2 models × 2 versions × 2 rows")).toBeVisible();
  await userEvent.click(panel.getByRole("button", { name: "Get estimate" }));
  const refresh = await panel.findByRole("button", { name: "Refresh estimate" });
  const reserves = screen.getByRole("list", { name: "Reserve by configuration" });
  expect(within(reserves).getAllByRole("listitem")).toHaveLength(4);
  await userEvent.click(refresh);
  const run = await screen.findByRole("button", { name: "Run experiment" });
  const expected = {
    dataset_id: DATASET_ID,
    models: [GROQ, SECOND].map(({ provider, model }) => ({ provider, model })),
    prompt_version_ids: [OLD.id, NEW.id],
    max_output_tokens: 32,
  };
  expect(selections).toEqual([expected, expected]);
  await userEvent.dblClick(run);
  await screen.findByRole("heading", { level: 1, name: "Tickets run" });
  expect(launches).toHaveLength(1);
  expect(launches[0]).toMatchObject({ ...expected, estimate_fingerprint: QUOTE.fingerprint });
  expect(prompts).toEqual([]);
  expect(reads).toEqual([]);
});

test.each([
  { cells: 3, calls: 8 },
  { cells: 4, calls: 7 },
])("the deployment caps the matrix at $cells cells and $calls calls", async (limits) => {
  const { selections } = matrixForm(limits);
  const panel = await selectMatrix();
  expect(await panel.findByText(/Reduce the selection/)).toBeVisible();
  expect(panel.getByRole("button", { name: "Get estimate" })).toBeDisabled();
  await userEvent.click(panel.getByRole("checkbox", { name: "fake / fake" }));
  expect(panel.getByRole("button", { name: "Run" })).toBeEnabled();
  expect(panel.getByRole("checkbox", { name: "groq / second" })).not.toBeChecked();
  expect(selections).toEqual([]);
});

test("opening a shared version is explicit and editing it requires an independent copy", async () => {
  const { reads, prompts, launches } = matrixForm();
  const panel = await selectMatrix();
  expect(reads).toEqual([]);
  await userEvent.click(panel.getByRole("button", { name: /Open Saved · v1/ }));
  const template = await panel.findByDisplayValue("Original {{question}}");
  expect(reads).toEqual([VERSION_ID]);
  await userEvent.type(template, "!");
  expect(panel.queryByRole("button", { name: /Save v/ })).not.toBeInTheDocument();
  expect(panel.getByRole("button", { name: "Get estimate" })).toBeDisabled();
  await userEvent.click(panel.getByRole("button", { name: "Save as new prompt" }));
  await waitFor(() => {
    expect(prompts).toHaveLength(1);
  });
  expect(prompts[0]?.user_template).toBe("Original {{question}}!");
  expect(launches).toEqual([]);
});

test("a lost prompt save reloads the list and blocks an accidental second save", async () => {
  const { launches } = setup();
  let writes = 0;
  server.use(
    http.post(PROJECT_API + "/prompts", () => {
      writes += 1;
      return HttpResponse.error();
    }),
    http.get(PROJECT_API + "/prompt-versions", () =>
      HttpResponse.json({ items: writes ? [NEW] : [], has_more: false }),
    ),
  );
  await fillAndRun();
  const panel = within(await form());
  await panel.findByRole("checkbox", { name: /Saved · v2/ });
  await userEvent.type(panel.getByRole("textbox", { name: "Prompt" }), "!");
  expect(panel.getByText(/save was not confirmed/)).toBeVisible();
  expect(panel.getByRole("button", { name: "Save prompt" })).toBeDisabled();
  expect(panel.getByRole("button", { name: "Run" })).toBeDisabled();
  await userEvent.click(panel.getByRole("button", { name: "Clear editor" }));
  await userEvent.click(await screen.findByRole("button", { name: "Discard edits" }));
  await waitFor(() => {
    expect(panel.getByRole("textbox", { name: "Prompt" })).toHaveFocus();
  });
  expect(panel.queryByText(/save was not confirmed/)).not.toBeInTheDocument();
  expect(writes).toBe(1);
  expect(launches).toEqual([]);
});

test.each(["cookie", "role", "csrf", "pending"])(
  "an ambiguous launch is bound to the initial identity and UUID (%s)",
  async (change) => {
    pricedEndpoints();
    const { launches, router, lookups } = setup({
      models: [GROQ],
      launch: [
        () => HttpResponse.error(),
        () => HttpResponse.json({ error: { code: "csrf_invalid" } }, { status: 403 }),
      ],
    });
    await requestEstimate();
    await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
    await screen.findByText(/Run not confirmed yet/);
    const retry = await screen.findByRole("button", { name: "Retry original launch" });
    const pending = router.state.location.search;
    let preflights = 0;
    if (change === "pending") {
      await act(async () => {
        await router.navigate(PATH + "?pendingRun=" + DATASET_ID);
      });
      await waitFor(() => {
        expect(lookups).toContain(DATASET_ID);
      });
      await act(async () => {
        await router.navigate(PATH + pending);
      });
    } else {
      server.use(
        http.get("/api/auth/session", () => {
          preflights++;
          return HttpResponse.json<SessionOut>({
            ...sessionOf(change === "cookie" ? USER_B : USER_A, "fresh"),
            organizations: [
              { id: ORG_ID, name: "Acme", role: change === "role" ? "admin" : "member" },
            ],
          });
        }),
      );
      await userEvent.click(retry);
      await waitFor(() => {
        expect(preflights).toBeGreaterThan(0);
      });
      if (change === "csrf") {
        await waitFor(() => {
          expect(launches).toHaveLength(2);
        });
        expect(launches[1]).toEqual(launches[0]);
      }
    }
    await settle();
    expect(screen.queryByRole("button", { name: "Retry original launch" })).not.toBeInTheDocument();
    expect(launches).toHaveLength(change === "csrf" ? 2 : 1);
    if (change !== "cookie") expect(router.state.location.search).toBe(pending);
  },
);

test("a reload of a pending URL cannot issue a write for another user's experiment", async () => {
  const { lookups, launches } = setup({
    models: [GROQ],
    startPath: PATH + "?pendingRun=" + VERSION_ID,
    lookup: (id) =>
      HttpResponse.json({
        ...experimentOf({
          id,
          name: "Another member",
          dataset_id: DATASET_ID,
          prompt_version_ids: [VERSION_ID],
          models: [GROQ],
          max_output_tokens: 128,
        }),
        created_by: USER_B.id,
      }),
  });
  await screen.findByText(/Run not confirmed yet/);
  expect(lookups).toEqual([VERSION_ID]);
  expect(launches).toEqual([]);
  expect(screen.queryByText("Retry original launch")).not.toBeInTheDocument();
  expect(screen.queryByText("Another member")).not.toBeInTheDocument();
});

test("replay cannot borrow a new session of the same account", async () => {
  pricedEndpoints();
  const { address } = setup({ models: [GROQ] });
  const tokens: (string | null)[] = [];
  let created = 0;
  server.use(
    http.post(PROJECT_API + "/experiments", async ({ request }) => {
      const token = request.headers.get("X-CSRF-Token");
      tokens.push(token);
      if (tokens.length === 1) return HttpResponse.error();
      if (token !== "new-session")
        return HttpResponse.json({ error: { code: "csrf_invalid" } }, { status: 403 });
      created++;
      return HttpResponse.json(experimentOf((await request.json()) as ExperimentIn));
    }),
  );
  await requestEstimate();
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await screen.findByText(/Run not confirmed yet/);
  const marker = address();
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "new-session"),
        organizations: [{ id: ORG_ID, name: "Acme", role: "member" }],
      }),
    ),
  );
  await userEvent.click(screen.getByRole("button", { name: "Retry original launch" }));
  await waitFor(() => {
    expect(tokens).toHaveLength(2);
  });
  await settle();
  expect(created).toBe(0);
  expect(tokens).toEqual(["tok-a", "tok-a"]);
  expect(address()).toBe(marker);
  expect(screen.queryByText("Retry original launch")).not.toBeInTheDocument();
});

test("a failed identity preflight can be retried with the original launch after reconnection", async () => {
  pricedEndpoints();
  const { launches } = setup({
    models: [GROQ],
    launch: [() => HttpResponse.error(), (body) => HttpResponse.json(experimentOf(body))],
  });
  await requestEstimate();
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await screen.findByText(/Run not confirmed yet/);
  const retry = () => screen.getByRole("button", { name: "Retry original launch" });
  server.use(http.get("/api/auth/session", () => HttpResponse.error(), { once: true }));
  await userEvent.click(retry());
  expect(await screen.findByText(/Could not verify the session/)).toBeVisible();
  expect(launches).toHaveLength(1);
  await userEvent.click(retry());
  await screen.findByRole("heading", { level: 1, name: "Tickets run" });
  expect(launches).toHaveLength(2);
  expect(launches[1]).toEqual(launches[0]);
});

test("opening a shared version asks before replacing a draft after an append conflict", async () => {
  const { reads } = matrixForm();
  server.use(
    http.get(PROJECT_API + "/prompt-versions", () =>
      HttpResponse.json({ items: [{ ...OLD, can_append: true }], has_more: false }),
    ),
    http.post(PROJECT_API + "/prompts/" + OLD.prompt_id + "/versions", () =>
      HttpResponse.json({ error: { code: "conflict" } }, { status: 409 }),
    ),
  );
  const open = () => screen.findByRole("button", { name: /Open Saved · v1/ });
  await userEvent.click(await open());
  const template = await screen.findByDisplayValue("Original {{question}}");
  await userEvent.type(template, "!");
  await userEvent.click(screen.getByRole("button", { name: "Save v3" }));
  await screen.findByText(/A newer version exists/);
  await userEvent.click(await open());
  expect(await screen.findByRole("alertdialog")).toBeVisible();
  await userEvent.keyboard("{Escape}");
  expect(template).toHaveValue("Original {{question}}!");
  expect(reads).toEqual([OLD.id]);
  await userEvent.click(await open());
  await userEvent.click(screen.getByRole("button", { name: "Discard edits" }));
  await waitFor(() => {
    expect(template).toHaveValue("Original {{question}}");
    expect(template).toHaveFocus();
  });
});

test("a retired model is labeled and removable without discarding the surviving selection", async () => {
  const { queryClient } = matrixForm();
  const panel = await selectMatrix();
  act(() => {
    queryClient.setQueryData(getListModelsQueryKey(), [FAKE, GROQ]);
  });
  await panel.findByText(/This model is no longer available/);
  expect(panel.getByRole("button", { name: "Get estimate" })).toBeDisabled();
  const unavailable = panel.getByRole("checkbox", { name: /second .* unavailable/i });
  expect(unavailable).toBeChecked();
  await userEvent.click(unavailable);
  expect(panel.getByRole("checkbox", { name: /groq \/ synthetic-model/ })).toBeChecked();
  expect(panel.getByRole("button", { name: "Get estimate" })).toBeEnabled();
  expect(panel.queryByRole("checkbox", { name: /second/ })).not.toBeInTheDocument();
});

test("leaving recovery clears a transient identity preflight warning", async () => {
  pricedEndpoints();
  const { launches } = setup({ models: [GROQ], launch: [() => HttpResponse.error()] });
  await requestEstimate();
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await screen.findByText(/Run not confirmed yet/);
  server.use(http.get("/api/auth/session", () => HttpResponse.error(), { once: true }));
  await userEvent.click(screen.getByRole("button", { name: "Retry original launch" }));
  await screen.findByText(/Could not verify the session/);
  await userEvent.click(screen.getByRole("button", { name: /Leave recovery/ }));
  const dialog = within(await screen.findByRole("alertdialog"));
  await userEvent.click(dialog.getByRole("button", { name: "Leave recovery" }));
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Get estimate" })).toBeEnabled();
  });
  expect(screen.queryByText(/Could not verify the session/)).not.toBeInTheDocument();
  expect(screen.queryByText("Retry original launch")).not.toBeInTheDocument();
  expect(launches).toHaveLength(1);
});

async function addSchema(text: string) {
  await userEvent.click(await screen.findByRole("button", { name: "Add check" }));
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Check 1" }), "json_schema");
  const field = screen.getByRole("textbox", { name: "Schema for check 1" });
  await typeText(field, text);
  return field;
}

test("keyboard adds a check and keeps focus on a surviving rule or Add after removal", async () => {
  const { launches, prompts } = setup();
  const add = await screen.findByRole("button", { name: "Add check" });
  await typeText(screen.getByRole("textbox", { name: "Prompt" }), "{{question}}");
  add.focus();
  await userEvent.keyboard("{Enter}");
  const first = screen.getByRole("combobox", { name: "Check 1" });
  expect(first).toHaveFocus();
  const choose = screen.getByRole("combobox", { name: "Expected column for check 1" });
  await userEvent.selectOptions(choose, "question");
  const run = screen.getByRole("button", { name: "Run" });
  await userEvent.click(run);
  expect(await screen.findByText(/A selected prompt uses this column/)).toBeVisible();
  expect(prompts).toEqual([]);
  await userEvent.selectOptions(choose, "score");
  await userEvent.click(add);
  await userEvent.selectOptions(
    screen.getByRole("combobox", { name: "Expected column for check 2" }),
    "score",
  );
  expect(screen.getByText(/already included/)).toBeVisible();
  await userEvent.click(run);
  expect(launches).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Remove check 1" }));
  expect(screen.getByRole("combobox", { name: "Check 1" })).toHaveFocus();
  await userEvent.click(screen.getByRole("button", { name: "Remove check 1" }));
  expect(add).toHaveFocus();
});

test("estimate and launch bind the same immutable specs and whitespace invalidates a quote", async () => {
  const { selections, launches } = matrixForm();
  await selectMatrix();
  const schema = await addSchema('{"type":"object"}');
  const get = () => screen.getByRole("button", { name: "Get estimate" });
  await userEvent.click(get());
  expect(await screen.findByRole("list", { name: "Quality checks" })).toBeVisible();
  await userEvent.type(schema, " ");
  expect(screen.queryByRole("button", { name: "Run experiment" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Add check" }));
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Check 2" }), "contains");
  const col = screen.getByRole("combobox", { name: "Expected column for check 2" });
  await userEvent.selectOptions(col, "question");
  await userEvent.click(get());
  expect(await screen.findByText(/A selected prompt uses this column/)).toBeVisible();
  expect(selections).toHaveLength(1);
  await userEvent.selectOptions(col, "score");
  await userEvent.click(get());
  await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
  await screen.findByRole("heading", { level: 1, name: "Tickets run" });
  const checks = [
    { kind: "json_schema", schema_text: '{"type":"object"} ' },
    { kind: "contains", expected_column: "score" },
  ];
  expect(selections[1]).toMatchObject({ checks });
  expect(launches).toHaveLength(1);
  expect(launches[0]).toMatchObject({ checks, estimate_fingerprint: QUOTE.fingerprint });
});

test("the configured request limit includes escaping, name, UUID and fingerprint", async () => {
  pricedEndpoints();
  const { prompts, launches } = setup({ models: [GROQ] });
  server.use(
    http.get("/api/limits", () =>
      HttpResponse.json({
        names: { dataset_name: { max_chars: 200, max_bytes: 600 } },
        run: {
          ...CHECK_LIMITS,
          max_checks_per_experiment: 1,
          experiment_body_max_bytes: 410,
          max_output_tokens_cap: 512,
          prompt_text_max_bytes: 40,
          max_calls_per_experiment: 8,
          max_cells_per_experiment: 4,
        },
      }),
    ),
  );
  await userEvent.click(await screen.findByRole("checkbox", { name: "groq / synthetic-model" }));
  await typeText(screen.getByRole("textbox", { name: "Prompt" }), "{{question}}");
  await addSchema(JSON.stringify({ title: '"🔥'.repeat(12) }));
  expect(screen.getByRole("button", { name: "Add check" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Get estimate" })).toBeDisabled();
  expect(screen.getByText(/Each request can use 410/)).toHaveTextContent(
    "Estimate uses 359 bytes. Launch uses 514 bytes.",
  );
  expect(prompts).toEqual([]);
  expect(launches).toEqual([]);
});

test.each([true, false])(
  "a fresh recovery GET compares the exact schema, priced=%s",
  async (priced) => {
    if (priced) pricedEndpoints();
    let resolve!: (value: Response) => void;
    const wait = new Promise<Response>((ready) => {
      resolve = ready;
    });
    let winner!: ExperimentOut;
    const { address, queryClient, launches, lookups } = setup({
      models: [priced ? GROQ : FAKE],
      launch: [
        (body) => {
          const stale = experimentOf(body);
          queryClient.setQueryData(getGetExperimentQueryKey(ORG_ID, body.id), stale);
          winner = {
            ...stale,
            checks: [{ position: 1, spec: { kind: "json_schema", schema_text: "{} " } }],
          };
          return HttpResponse.error();
        },
      ],
      lookup: () => wait,
    });
    const panel = within(await form());
    if (priced)
      await userEvent.click(panel.getByRole("checkbox", { name: "groq / synthetic-model" }));
    await typeText(panel.getByRole("textbox", { name: "Prompt" }), "{{question}}");
    await addSchema("{}");
    await userEvent.click(panel.getByRole("button", { name: priced ? "Get estimate" : "Run" }));
    if (priced)
      await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
    await waitFor(() => {
      expect(lookups).toHaveLength(1);
    });
    expect(address()).toContain(PATH);
    expect(screen.queryByText("Retry original launch")).toBeNull();
    act(() => {
      resolve(HttpResponse.json(winner));
    });
    expect(await screen.findByText(RUN_MESSAGES.different_launch)).toBeVisible();
    expect(screen.queryByText("Retry original launch")).toBeNull();
    expect(screen.queryByText("Open saved run")).toBeNull();
    expect(address()).toBe(priced ? PATH + "?pendingRun=" + winner.id : PATH);
    if (!priced) expect(panel.getByRole("button", { name: "Run" })).toBeDisabled();
    expect(launches).toHaveLength(1);
  },
);

test.each([true, false])(
  "a checked launch can be confirmed only with the original input, priced=%s",
  async (priced) => {
    if (priced) pricedEndpoints();
    let saved!: ExperimentOut;
    const { launches, lookups, address } = setup({
      models: [priced ? GROQ : FAKE],
      launch: [
        (body) => {
          saved = experimentOf(body);
          return new HttpResponse(null, { status: 502 });
        },
      ],
      lookup: () => HttpResponse.json(saved),
    });
    const panel = within(await form());
    if (priced)
      await userEvent.click(panel.getByRole("checkbox", { name: "groq / synthetic-model" }));
    await typeText(panel.getByRole("textbox", { name: "Prompt" }), "{{question}}");
    await addSchema('{"type":"object"}');
    await userEvent.click(panel.getByRole("button", { name: priced ? "Get estimate" : "Run" }));
    if (priced)
      await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
    await screen.findByRole("heading", { level: 1, name: "Tickets run" });
    expect(launches).toHaveLength(1);
    expect(lookups).toEqual([saved.id]);
    expect(address()).toBe("/orgs/" + ORG_ID + "/experiments/" + saved.id);
  },
);

test("fake changes after an ambiguous response rotate the UUID and the rules", async () => {
  const { launches, lookups } = setup({
    launch: [() => HttpResponse.error(), (body) => HttpResponse.json(experimentOf(body))],
  });
  await typeText(within(await form()).getByRole("textbox", { name: "Prompt" }), "{{question}}");
  const schema = await addSchema("{}");
  const run = screen.getByRole("button", { name: "Run" });
  await userEvent.click(run);
  await screen.findByText(RUN_MESSAGES.not_created);
  await userEvent.type(schema, " ");
  await userEvent.click(run);
  await screen.findByRole("heading", { level: 1, name: "Tickets run" });
  expect(launches[0]?.id).not.toBe(launches[1]?.id);
  expect(launches[1]?.checks).toEqual([{ kind: "json_schema", schema_text: "{} " }]);
  expect(lookups).toEqual([launches[0]?.id]);
});

test("recovery requires exactly the Cartesian product, shared H and ordered criteria", () => {
  const body: ExperimentIn = {
    id: "00000000-0000-4000-8000-000000000033",
    name: "Recovery",
    dataset_id: DATASET_ID,
    prompt_version_ids: [OLD.id, NEW.id],
    models: [GROQ, SECOND],
    max_output_tokens: 16,
    checks: [{ kind: "contains", expected_column: "score" }, { kind: "json_valid" }],
  };
  const initial = experimentOf(body);
  const first = initial.cell;
  if (!first) throw new Error("Missing cell");
  const cells = body.models
    .flatMap((model) =>
      body.prompt_version_ids.map((version) => ({
        ...first,
        model: model.model,
        prompt_version_id: version,
      })),
    )
    .reverse();
  const run = { ...initial, cells, cell_count: 4, cell: null };
  expect(sameLaunch(body, run)).toBe(true);
  for (const edited of [
    { checks: [] },
    { checks: run.checks.map((item, i) => ({ ...item, position: 2 - i })) },
    {
      checks: run.checks.map((item, i) => ({
        ...item,
        spec: run.checks[1 - i]?.spec ?? item.spec,
      })),
    },
    { cell_count: 3 },
    { cells: cells.slice(0, 3) },
    { cells: cells.map(() => first) },
    ...[
      { model: "changed" },
      { provider: "changed" },
      { prompt_version_id: "changed" },
      { max_output_tokens: 8 },
    ].map((change) => ({ cells: cells.map((c, i) => (i === 1 ? { ...c, ...change } : c)) })),
  ])
    expect(sameLaunch(body, { ...run, ...edited })).toBe(false);
});

test.each([true, false])(
  "first definitive validation refusal issues zero recovery GETs, priced=%s",
  async (priced) => {
    if (priced) pricedEndpoints();
    const { launches, lookups } = setup({
      models: [priced ? GROQ : FAKE],
      launch: [
        () =>
          HttpResponse.json(
            { error: { code: "invalid_schema", reason: "private-canary" } },
            { status: 422 },
          ),
      ],
    });
    const panel = within(await form());
    if (priced)
      await userEvent.click(panel.getByRole("checkbox", { name: "groq / synthetic-model" }));
    await typeText(panel.getByRole("textbox", { name: "Prompt" }), "{{question}}");
    await addSchema('{"type":"oops"}');
    await userEvent.click(panel.getByRole("button", { name: priced ? "Get estimate" : "Run" }));
    if (priced)
      await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
    expect(await screen.findByText(/Review the JSON schema/)).toBeVisible();
    expect(screen.queryByText(/private-canary/)).toBeNull();
    expect(lookups).toEqual([]);
    expect(launches).toHaveLength(1);
  },
);
