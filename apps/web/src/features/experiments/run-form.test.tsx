import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { getListModelsQueryKey } from "api-client";
import type {
  DatasetOut,
  EstimateOut,
  Summary,
  ExperimentIn,
  ExperimentOut,
  ItemsPage,
  ModelOut,
  MyOrganization,
  PromptIn,
  PromptOut,
  ResultsPage,
  SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { renderRoutes, sessionOf, settle, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";
import { RUN_MESSAGES } from "./messages";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT_ID = "00000000-0000-4000-8000-0000000000b1";
const DATASET_ID = "00000000-0000-4000-8000-0000000000d1";
const VERSION_ID = "00000000-0000-4000-8000-0000000000f1";
const PATH = `/orgs/${ORG_ID}/projects/${PROJECT_ID}/datasets/${DATASET_ID}`;
const FAKE: ModelOut = { provider: "fake", model: "fake", max_output_tokens: 16384 };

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
  return {
    id: body.id,
    project_id: PROJECT_ID,
    dataset_id: body.dataset_id,
    name: body.name,
    status: "queued",
    created_by: USER_A.id,
    created_at: "2026-11-25T00:00:00Z",
    finished_at: null,
    cell: {
      id: "00000000-0000-4000-8000-0000000000c1",
      prompt_version_id: body.prompt_version_id,
      provider: body.provider,
      model: body.model,
      max_output_tokens: body.max_output_tokens,
      status: "queued",
      error_code: null,
      finished_at: null,
    },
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
  lookup?: (id: string) => Response;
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
    http.get("/api/models", () => HttpResponse.json(models)),
    http.get("/api/limits", () =>
      HttpResponse.json({
        names: { dataset_name: { max_chars: 200, max_bytes: 600 } },
        run: { max_output_tokens_cap: 16384, prompt_text_max_bytes: 20 },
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
            id: VERSION_ID,
            version: 1,
            system: body.system ?? "",
            user_template: body.user_template,
            variables: [],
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
          prompt_version_id: VERSION_ID,
          provider: "fake",
          model: "fake",
          max_output_tokens: 256,
        }),
        offset: 0,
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
      prompt_version_id: VERSION_ID,
      provider: "fake",
      model: "fake",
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
  await typeText(within(panel).getByRole("textbox", { name: "Prompt" }), "{{question}}");
  await userEvent.click(within(panel).getByRole("button", { name: "Get estimate" }));
}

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

test("a pending URL uses the original run even when the deployment catalog is empty", async () => {
  const original = experimentOf({
    id: "00000000-0000-4000-8000-000000000033",
    name: "Recovered",
    dataset_id: DATASET_ID,
    prompt_version_id: VERSION_ID,
    model: GROQ.model,
    provider: GROQ.provider,
    max_output_tokens: 16,
  });
  const { address, launches } = setup({
    models: [],
    startPath: PATH + "?pendingRun=" + original.id,
    lookup: () => HttpResponse.json(original),
  });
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
  await screen.findByRole("option", { name: "groq / synthetic-model" });
  expect(screen.getByRole("textbox", { name: "Prompt" })).toHaveValue("{{question}}");
  expect(screen.queryByRole("button", { name: "Run experiment" })).not.toBeInTheDocument();
  expect(launches).toHaveLength(0);
});
