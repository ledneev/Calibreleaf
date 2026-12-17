import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { getGetSessionQueryKey, getListExperimentResultsQueryKey } from "api-client";
import type {
  CellOut,
  ExperimentOut,
  MyOrganization,
  ResultOut,
  ResultsPage,
  Role,
  SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { cacheEntries, renderRoutes, sessionOf, settle, USER_A, USER_B } from "@/test/harness";
import { server } from "@/test/msw-server";
import { EXPERIMENT_MESSAGES } from "./messages";
import { CELL_ERROR, POLL_MS, RESULT_ERROR, UNKNOWN_ROW } from "./status";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT_ID = "00000000-0000-4000-8000-0000000000b1";
const DATASET_ID = "00000000-0000-4000-8000-0000000000d1";
const EXPERIMENT_ID = "00000000-0000-4000-8000-0000000000e1";
const OTHER_USER = "00000000-0000-4000-8000-0000000000c9";
const PATH = `/orgs/${ORG_ID}/experiments/${EXPERIMENT_ID}`;

const experiment = (overrides: Partial<ExperimentOut> = {}): ExperimentOut & { cell: CellOut } => {
  const counts = overrides.counts ?? {};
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
    prompt_version_id: "00000000-0000-4000-8000-0000000000f1",
    prompt_name: "Prompt",
    version: 1,
    provider: "fake",
    model: "fake",
    max_output_tokens: 256,
    status: overrides.status === "cancelled" ? "cancelled" : "queued",
    error_code: null,
    finished_at: null,
    total: 3,
    unstarted_rows: 0,
    cost,
    ...overrides.cell,
    counts,
  };
  return {
    check_profile: null,
    checks: [],
    id: EXPERIMENT_ID,
    project_id: PROJECT_ID,
    dataset_id: DATASET_ID,
    name: "Tickets run",
    status: "queued",
    created_by: USER_A.id,
    created_at: "2026-11-25T00:00:00Z",
    finished_at: null,
    total: 3,
    dataset_rows: 3,
    cell_count: 1,
    unstarted_rows: 0,
    resolved_rows:
      (counts.succeeded ?? 0) +
      (counts.failed ?? 0) +
      (counts.unknown ?? 0) +
      (counts.cancelled ?? 0),
    cost,
    reserved_usd: null,
    released_usd: null,
    overrun_usd: null,
    open_reserved_usd: null,
    open_reservations: 0,
    ...overrides,
    counts,
    cell,
    cells: [cell],
  };
};

const row = (overrides: Partial<ResultOut> & Pick<ResultOut, "item_idx">): ResultOut => ({
  evaluation_state: null,
  check_results: [],
  status: "pending",
  attempts: 0,
  output_text: null,
  output_truncated: false,
  finish_reason: null,
  input_tokens: null,
  output_tokens: null,
  latency_ms: null,
  error_code: null,
  started_at: null,
  finished_at: null,
  ...overrides,
});

const page = (meta: ExperimentOut, items: ResultOut[] = []): ResultsPage => ({
  experiment: meta,
  latencies: meta.cells.map((cell) => ({ cell_id: cell.id, observed: 0, p50_ms: null })),
  selected_cell_id: meta.cells[0]?.id ?? "",
  offset: 0,
  items,
});

function setup({
  role = "member",
  answers = [() => HttpResponse.json(page(experiment()))],
  cancel = [() => HttpResponse.json(experiment({ status: "cancelled" }))],
}: {
  role?: Role;
  answers?: (() => Response)[];
  cancel?: (() => Response)[];
} = {}) {
  let polls = 0;
  let cancels = 0;
  let orgCalls = 0;
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [{ id: ORG_ID, name: "Acme", role }],
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}`, () => {
      orgCalls += 1;
      return HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role });
    }),
    http.get(`/api/orgs/${ORG_ID}/experiments/:id/results`, () => {
      polls += 1;
      return (answers[Math.min(polls - 1, answers.length - 1)] as () => Response)();
    }),
    http.post(`/api/orgs/${ORG_ID}/experiments/:id/cancel`, () => {
      cancels += 1;
      return (cancel[Math.min(cancels - 1, cancel.length - 1)] as () => Response)();
    }),
  );
  return {
    ...renderRoutes(PATH, routes),
    polls: () => polls,
    cancels: () => cancels,
    orgCalls: () => orgCalls,
  };
}

const heading = () => screen.findByRole("heading", { name: "Tickets run", level: 1 });

describe("the run page", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  test("polls while the run can change: rows appear and fill, then polling stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = experiment({ status: "running", counts: { succeeded: 1, pending: 2 } });
    const done = experiment({ status: "completed", counts: { succeeded: 3 } });
    const answer = (index: number) =>
      row({
        item_idx: index,
        status: "succeeded",
        output_text: `echo: q${String(index)}`,
        input_tokens: 4,
        output_tokens: 2,
        latency_ms: 512,
      });
    const { polls } = setup({
      answers: [
        () => HttpResponse.json(page(experiment())),
        () =>
          HttpResponse.json(page(running, [answer(0), row({ item_idx: 1 }), row({ item_idx: 2 })])),
        () => HttpResponse.json(page(done, [answer(0), answer(1), answer(2)])),
      ],
    });

    await heading();
    expect(screen.getByText(EXPERIMENT_MESSAGES.waiting)).toBeVisible();
    expect(screen.getByText("Queued")).toBeVisible();

    await vi.advanceTimersByTimeAsync(POLL_MS);
    const rows = await screen.findByRole("table", { name: "Rows" });
    expect(within(rows).getByText("echo: q0")).toBeVisible();
    expect(within(rows).getAllByText("Pending")).toHaveLength(2);
    expect(screen.getByText("1 of 3 rows resolved")).toBeVisible();

    await vi.advanceTimersByTimeAsync(POLL_MS);
    await screen.findByText("Completed");
    expect(within(rows).getAllByText("Succeeded")).toHaveLength(3);
    expect(screen.getByText("3 of 3 rows resolved")).toBeVisible();
    const after = polls();

    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(polls()).toBe(after);
    // A finished run offers no stop.
    expect(screen.queryByRole("button", { name: "Stop run…" })).toBeNull();
  });

  test("output is text, never markup; row and run problems are explained", async () => {
    setup({
      answers: [
        () =>
          HttpResponse.json(
            page(
              experiment({
                status: "completed_with_errors",
                counts: { succeeded: 1, failed: 1, unknown: 1 },
                cell: {
                  ...experiment().cell,
                  status: "failed",
                  error_code: "provider_limit_wait_too_long",
                },
              }),
              [
                row({ item_idx: 0, status: "succeeded", output_text: "<b>bold</b>" }),
                row({ item_idx: 1, status: "failed", error_code: "request_refused_by_provider" }),
                row({ item_idx: 2, status: "unknown" }),
              ],
            ),
          ),
      ],
    });

    await heading();
    const rows = screen.getByRole("table", { name: "Rows" });
    expect(within(rows).getByText("<b>bold</b>")).toBeVisible();
    expect(rows.querySelector("b")).toBeNull();
    expect(within(rows).getByText(RESULT_ERROR.request_refused_by_provider)).toBeVisible();
    expect(within(rows).getByText(UNKNOWN_ROW)).toBeVisible();
    expect(screen.getByText(CELL_ERROR.provider_limit_wait_too_long)).toBeVisible();
    expect(screen.getByText("Completed with errors")).toBeVisible();
  });

  test("a run cancelled before it started says so, not 'waiting'", async () => {
    setup({ answers: [() => HttpResponse.json(page(experiment({ status: "cancelled" })))] });

    await heading();
    expect(screen.getByText(EXPERIMENT_MESSAGES.cancelled_before_start)).toBeVisible();
    expect(screen.queryByText(EXPERIMENT_MESSAGES.waiting)).toBeNull();
  });

  test("its author stops it through a confirmation; the page shows what the server says", async () => {
    const { cancels } = setup({
      answers: [
        () => HttpResponse.json(page(experiment())),
        () => HttpResponse.json(page(experiment({ status: "cancelled" }))),
      ],
    });

    await heading();
    await userEvent.click(screen.getByRole("button", { name: "Stop run…" }));
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop run" }));

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(await screen.findByText("Cancelled")).toBeVisible();
    expect(cancels()).toBe(1);
  });

  test.each([
    ["member", OTHER_USER, false],
    ["member", USER_A.id, true],
    ["admin", OTHER_USER, true],
    ["owner", OTHER_USER, true],
  ] as const)("a %s, author %s: Stop offered %s", async (role, author, offered) => {
    setup({
      role,
      answers: [() => HttpResponse.json(page(experiment({ created_by: author })))],
    });

    await heading();
    expect(screen.queryByRole("button", { name: "Stop run…" }) !== null).toBe(offered);
  });

  test("refused (the role changed meanwhile): the text in the dialog, the organization asked again", async () => {
    const { orgCalls } = setup({
      cancel: [() => HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 })],
    });
    await heading();
    const before = orgCalls();

    await userEvent.click(screen.getByRole("button", { name: "Stop run…" }));
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop run" }));

    expect(await within(dialog).findByText(EXPERIMENT_MESSAGES.forbidden)).toBeVisible();
    await waitFor(() => {
      expect(orgCalls()).toBeGreaterThan(before);
    });
  });

  test("no answer to Stop: says it is unconfirmed and reads the run again; no second request", async () => {
    const { cancels, polls } = setup({ cancel: [() => HttpResponse.error()] });
    await heading();
    const before = polls();

    await userEvent.click(screen.getByRole("button", { name: "Stop run…" }));
    await userEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Stop run" }),
    );

    expect(await screen.findByText(EXPERIMENT_MESSAGES.cancel_unconfirmed)).toBeVisible();
    await waitFor(() => {
      expect(polls()).toBeGreaterThan(before);
    });
    await settle();
    expect(cancels()).toBe(1);
  });

  test.each(["cancelling", "cancelled"] as const)(
    "a poll confirms %s after the Stop response is lost and a poll fails",
    async (status) => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      let recovered = false;
      const { cancels } = setup({
        answers: [
          () => HttpResponse.json(page(experiment({ status: "running" }))),
          () =>
            recovered
              ? HttpResponse.json(page(experiment({ status })))
              : HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 }),
        ],
        cancel: [() => HttpResponse.error()],
      });
      await heading();
      await user.click(screen.getByRole("button", { name: "Stop run…" }));
      await user.click(
        within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Stop run" }),
      );

      expect(await screen.findByText(EXPERIMENT_MESSAGES.status_stale)).toBeVisible();
      expect(screen.getByText(EXPERIMENT_MESSAGES.cancel_unconfirmed)).toBeVisible();
      recovered = true;
      await vi.advanceTimersByTimeAsync(POLL_MS);
      expect(
        await screen.findByText(status === "cancelling" ? "Stopping" : "Cancelled"),
      ).toHaveAttribute("role", "status");
      expect(screen.queryByText(EXPERIMENT_MESSAGES.status_stale)).toBeNull();
      expect(screen.queryByText(EXPERIMENT_MESSAGES.cancel_unconfirmed)).toBeNull();
      expect(cancels()).toBe(1);
    },
  );

  test("not found: another organization's run, a deleted one, or an id the API would not write", async () => {
    setup({
      answers: [() => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 })],
    });
    expect(await screen.findByText(MESSAGES.experiment_not_found)).toBeVisible();
  });

  test("an error without data offers a retry", async () => {
    const { polls } = setup({
      answers: [
        // Not retried by the query client (a 5xx would be, once): the error state shows.
        () => HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 }),
        () => HttpResponse.json(page(experiment())),
      ],
    });

    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));

    await heading();
    expect(polls()).toBe(2);
  });
});

test("a non-canonical id is not found without a request", async () => {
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
  );
  renderRoutes(`/orgs/${ORG_ID}/experiments/${EXPERIMENT_ID.toUpperCase()}`, routes);

  expect(await screen.findByText(MESSAGES.experiment_not_found)).toBeVisible();
});

const first = {
  ...experiment().cell,
  status: "completed",
  total: 51,
  counts: { succeeded: 51 },
} satisfies CellOut;
const second = {
  ...first,
  id: "00000000-0000-4000-8000-0000000000c2",
  prompt_version_id: "00000000-0000-4000-8000-0000000000f2",
  version: 2,
};

function matrix(
  sibling: CellOut = second,
  status: ExperimentOut["status"] = "completed",
): ExperimentOut {
  return {
    ...experiment(),
    status,
    cell: null,
    cells: [first, sibling],
    cell_count: 2,
    dataset_rows: 51,
    total: 102,
    unstarted_rows: sibling.unstarted_rows,
    resolved_rows: 51 + (sibling.counts.succeeded ?? 0) + (sibling.counts.not_run ?? 0),
    counts: { ...sibling.counts, succeeded: 51 + (sibling.counts.succeeded ?? 0) },
  };
}

test("cell navigation resets the page and never labels the old outputs as new ones", async () => {
  const { address } = setup();
  let resolve: (() => void) | undefined;
  const delayed = new Promise<void>((ready) => {
    resolve = ready;
  });
  let completePage: (() => void) | undefined;
  const waiting = new Promise<void>((ready) => {
    completePage = ready;
  });
  let selected: URLSearchParams | undefined;
  server.use(
    http.get("/api/orgs/" + ORG_ID + "/experiments/:id/results", async ({ request }) => {
      const params = new URL(request.url).searchParams;
      const offset = Number(params.get("offset"));
      if (offset > 0) await waiting;
      const cell = params.get("cell_id") === second.id ? second : first;
      if (cell === second) {
        selected = params;
        await delayed;
      }
      const items = Array.from({ length: Math.min(50, 51 - offset) }, (_, i) =>
        row({
          item_idx: offset + i,
          status: "succeeded",
          output_text: "v" + String(cell.version) + " row " + String(offset + i + 1),
        }),
      );
      return HttpResponse.json<ResultsPage>({
        ...page(matrix(), items),
        offset,
        selected_cell_id: cell.id,
      });
    }),
  );
  await screen.findByText("v1 row 1");
  const scroll = vi.fn();
  screen.getByRole("navigation", { name: "Pages" }).scrollIntoView = scroll;
  const next = screen.getByRole("button", { name: "Next" });
  next.focus();
  await userEvent.keyboard("{Enter}");
  try {
    await waitFor(() => {
      expect(address()).toBe(PATH + "?offset=50");
    });
    expect(next).toHaveFocus();
    expect(next).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByText("v1 row 1")).not.toBeInTheDocument();
  } finally {
    completePage?.();
  }
  await screen.findByText("v1 row 51");
  expect(next).toHaveFocus();
  const previous = screen.getByRole("button", { name: "Previous" });
  previous.focus();
  await userEvent.keyboard("{Enter}");
  await screen.findByText("v1 row 1");
  expect(previous).toHaveFocus();
  expect(scroll).toHaveBeenCalledWith({ block: "center" });
  await userEvent.click(next);
  await screen.findByText("v1 row 51");
  expect(address()).toBe(PATH + "?offset=50");
  await userEvent.click(screen.getByRole("button", { name: /View rows for .*Prompt v2/ }));
  await waitFor(() => {
    expect(selected?.get("cell_id")).toBe(second.id);
  });
  expect(selected?.get("offset")).toBe("0");
  expect(address()).toBe(PATH + "?cell=" + second.id);
  expect(screen.queryByText("v1 row 51")).not.toBeInTheDocument();
  const prompt = screen.getByRole("combobox", { name: "Prompt version" });
  prompt.focus();
  resolve?.();
  expect(await screen.findByText("v2 row 1")).toBeVisible();
  expect(prompt).toHaveFocus();
  expect(screen.getByRole("button", { name: /View rows for .*Prompt v2/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("a missing configuration can be cleared without losing the experiment", async () => {
  const { address } = setup({
    answers: [
      () => HttpResponse.json(page(matrix())),
      () => HttpResponse.json({ error: { code: "not_found" } }, { status: 404 }),
      () => HttpResponse.json(page(matrix())),
    ],
  });
  await userEvent.click(await screen.findByRole("button", { name: /View rows for .*Prompt v2/ }));
  await userEvent.click(await screen.findByRole("button", { name: "Open experiment" }));
  await heading();
  expect(address()).toBe(PATH);
});

test("polling a finished cell continues until the parent stops, even at 50 percent", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const active = matrix({ ...second, status: "queued", counts: {} }, "running");
    const stopped = matrix(
      { ...second, status: "cancelled", counts: {}, unstarted_rows: 51 },
      "cancelled",
    );
    const { polls } = setup({
      answers: [() => HttpResponse.json(page(active)), () => HttpResponse.json(page(stopped))],
    });
    await heading();
    expect(screen.getByRole("button", { name: "Stop run…" })).toBeEnabled();
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await screen.findByText(/51 of 102 rows resolved .* 51 never started/);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");
    expect(screen.queryByRole("button", { name: "Stop run…" })).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(2 * POLL_MS);
    expect(polls()).toBe(2);
  } finally {
    vi.useRealTimers();
  }
});

test("a shared cap is visible even when the affected cell is not selected", async () => {
  const failed = matrix(
    { ...second, status: "failed", counts: { not_run: 51 }, error_code: "cap_exhausted" },
    "completed_with_errors",
  );
  setup({ answers: [() => HttpResponse.json(page(failed))] });
  await heading();
  expect(screen.getByText(CELL_ERROR.cap_exhausted)).toBeVisible();
  expect(screen.getByText(/102 of 102 rows resolved .* 51 succeeded .* 51 not run/)).toBeVisible();
});

test("checked fake answers separate evaluation, coverage and execution and escape the schema", async () => {
  const text = '{"title":"<img src=x onerror=alert(1)>"}';
  const base = experiment({ status: "completed", counts: { succeeded: 3 } });
  const meta = experiment({
    ...base,
    check_profile: {
      version: 1,
      schema_max_bytes: 1024,
      json_check_max_bytes: 16384,
      schema_max_depth: 8,
    },
    checks: [
      { position: 1, spec: { kind: "exact", expected_column: "answer" } },
      { position: 2, spec: { kind: "json_schema", schema_text: text } },
    ],
    cell: {
      ...base.cell,
      status: "completed",
      quality: {
        planned: 3,
        passed: 1,
        evaluated: 2,
        failed: 1,
        not_evaluated: 1,
        evaluator_error_rows: 1,
        limit_rows: 0,
        incomplete_rows: 0,
      },
    },
  });
  const items = [
    row({
      item_idx: 0,
      status: "succeeded",
      output_text: "partial",
      output_truncated: true,
      evaluation_state: "passed",
      check_results: [
        { position: 1, passed: true, detail_code: null },
        { position: 2, passed: true, detail_code: null },
      ],
    }),
    row({
      item_idx: 1,
      status: "succeeded",
      output_text: "",
      empty_truncated: true,
      finish_reason: "length",
      evaluation_state: "failed",
      check_results: [
        { position: 1, passed: false, detail_code: "empty_output" },
        { position: 2, passed: false, detail_code: "json_invalid" },
      ],
    }),
    row({
      item_idx: 2,
      status: "succeeded",
      output_text: "ok",
      evaluation_state: "not_evaluated",
      check_results: [
        { position: 1, passed: false, detail_code: "exact_mismatch" },
        { position: 2, passed: null, detail_code: "evaluator_error" },
      ],
    }),
  ];
  setup({ answers: [() => HttpResponse.json(page(meta, items))] });
  const summary = await screen.findByRole("region", { name: "Quality summary" });
  expect(summary).toHaveTextContent("33.33%");
  expect(summary).toHaveTextContent("66.67%");
  expect(summary).toHaveTextContent("50%");
  expect(summary).toHaveTextContent("1 passed · 1 failed · 1 not evaluated");
  await userEvent.click(within(summary).getByText("View schema"));
  expect(within(summary).getByText(text)).toBeVisible();
  expect(within(summary).queryByRole("img")).not.toBeInTheDocument();
  const rows = screen.getByRole("table", { name: "Rows" });
  expect(within(rows).getAllByText("Succeeded")).toHaveLength(3);
  expect(within(rows).getByText("Not evaluated")).toBeVisible();
  for (const [index, detail] of [
    "Checks used the full answer",
    "without returning text",
    "evaluator could not finish",
  ].entries()) {
    await userEvent.click(
      within(rows).getByRole("button", { name: "Details for row " + String(index + 1) }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(detail);
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(2);
    expect(dialog).not.toHaveTextContent("Nominal cost");
    await userEvent.keyboard("{Escape}");
  }
});

test("an unchecked legacy experiment has no quality score", async () => {
  setup();
  expect(await screen.findByText(/coverage and pass rate are N\/A/)).toBeVisible();
  expect(screen.queryByText("0%")).not.toBeInTheDocument();
});

test("filtering out the winner preserves the global decision without refetching", async () => {
  const { polls } = setup({ answers: [() => HttpResponse.json(privateRun())] });
  expect(await screen.findByText("Best value", { exact: true })).toBeVisible();
  const select = screen.getByRole("combobox", { name: "Prompt version" });
  await userEvent.selectOptions(select, second.prompt_version_id);
  expect(await screen.findByText(/1 best value hidden/)).toBeVisible();
  expect(screen.queryByText("Best value", { exact: true })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Show all" }));
  expect(await screen.findByText("Best value", { exact: true })).toBeVisible();
  expect(select).toHaveFocus();
  expect(polls()).toBe(1);
});

function privateRun() {
  const cells = [first, second].map((cell, i): CellOut => ({
    ...cell,
    provider: "groq",
    model: "Private model",
    total: 3,
    counts: { succeeded: 3 },
    reserved_usd: "1",
    released_usd: "0.087654321099",
    cost: {
      state: "measured",
      nominal_usd: "0.912345678901",
      measured_usd: "0.912345678901",
      estimated_usd: null,
      has_unavailable_cost: false,
    },
    quality: {
      planned: 3,
      passed: i === 0 ? 3 : 1,
      failed: i === 0 ? 0 : 2,
      evaluated: 3,
      not_evaluated: 0,
      evaluator_error_rows: 0,
      limit_rows: 0,
      incomplete_rows: 0,
    },
  }));
  return page(
    {
      ...matrix(),
      cells,
      dataset_rows: 3,
      total: 6,
      resolved_rows: 6,
      counts: { succeeded: 6 },
      reserved_usd: "2",
      released_usd: "0.175308642198",
      cost: {
        state: "measured",
        nominal_usd: "1.824691357802",
        measured_usd: "1.824691357802",
        estimated_usd: null,
        has_unavailable_cost: false,
      },
      checks: [{ position: 1, spec: { kind: "json_valid" } }],
    },
    [0, 1, 2].map((i) =>
      row({ item_idx: i, status: "succeeded", output_text: i === 0 ? "Private answer" : "OK" }),
    ),
  );
}

test.each(["missing cost flag", "wrong total", "short page"])(
  "withholds Best value on a contradictory snapshot (%s)",
  async (problem) => {
    const data = privateRun();
    const [cell] = data.experiment.cells;
    if (!cell) throw Error();
    if (problem === "missing cost flag") Reflect.deleteProperty(cell.cost, "has_unavailable_cost");
    if (problem === "wrong total") data.experiment.total += 1;
    if (problem === "short page") data.items.pop();
    setup({ answers: [() => HttpResponse.json(data)] });
    await screen.findByText("Private answer");
    expect(screen.queryByText("Best value", { exact: true })).toBeNull();
  },
);

test.each([true, false])(
  "warm terminal results never cross a real session change (late A first %s)",
  async (lateFirst) => {
    const data = privateRun();
    const { router, queryClient } = setup({ answers: [() => HttpResponse.json(data)] });
    await screen.findByText("Private answer");
    expect(screen.getByText("Best value", { exact: true })).toBeVisible();
    expect(screen.getAllByText("$0.912345678901").length).toBeGreaterThan(0);
    const marker = /Private answer|Private model|0\.912345678901|Best value is/;
    expect(cacheEntries(queryClient).join(" ")).toMatch(marker);
    let releaseA = () => {};
    let denyB = () => {};
    const late = new Promise<void>((resolve) => {
      releaseA = resolve;
    });
    const refused = new Promise<void>((resolve) => {
      denyB = resolve;
    });
    let waiting = false;
    let checking = false;
    let finished = false;
    server.use(
      http.get("/api/orgs/" + ORG_ID + "/experiments/:id/results", async () => {
        waiting = true;
        await late;
        finished = true;
        return HttpResponse.json(data);
      }),
    );
    const old = queryClient.refetchQueries({
      queryKey: getListExperimentResultsQueryKey(ORG_ID, EXPERIMENT_ID),
    });
    await waitFor(() => {
      expect(waiting).toBe(true);
    });
    server.use(
      http.get("/api/auth/session", () => HttpResponse.json(sessionOf(USER_B, "tok-b"))),
      http.get("/api/orgs/" + ORG_ID, async () => {
        checking = true;
        await refused;
        return HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });
      }),
    );
    await queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeVisible();
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.identity_changed);
    const seen: string[] = [];
    const observe = () => {
      if (marker.test(document.body.textContent)) seen.push("DOM");
      if (marker.test(cacheEntries(queryClient).join(" "))) seen.push("cache");
    };
    const observer = new MutationObserver(observe);
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    const unsubscribe = queryClient.getQueryCache().subscribe(observe);
    try {
      observe();
      await router.navigate(PATH);
      await waitFor(() => {
        expect(checking).toBe(true);
      });
      observe();
      if (lateFirst) {
        releaseA();
        await waitFor(() => {
          expect(finished).toBe(true);
        });
      }
      denyB();
      expect(await screen.findByText(MESSAGES.organization_not_found)).toBeVisible();
      if (!lateFirst) releaseA();
      await old;
      await waitFor(() => {
        expect(finished).toBe(true);
      });
      await settle();
      observe();
      expect(seen).toEqual([]);
    } finally {
      observer.disconnect();
      unsubscribe();
      releaseA();
      denyB();
    }
  },
);

test("a stale terminal snapshot loses its recommendation and a refusal hides private details", async () => {
  const { queryClient } = setup({
    answers: [
      () => HttpResponse.json(privateRun()),
      () => HttpResponse.json({ error: { code: "invalid_input" } }, { status: 422 }),
      () => HttpResponse.json(privateRun()),
      () => HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 }),
    ],
  });
  const refresh = () =>
    queryClient.refetchQueries({
      queryKey: getListExperimentResultsQueryKey(ORG_ID, EXPERIMENT_ID),
    });
  await screen.findByText("Best value", { exact: true });
  await refresh();
  await screen.findByText(EXPERIMENT_MESSAGES.status_stale);
  expect(screen.queryByText("Best value", { exact: true })).toBeNull();
  await refresh();
  await screen.findByText("Best value", { exact: true });
  await refresh();
  await screen.findByText(EXPERIMENT_MESSAGES.status_stale);
  expect(document.body).not.toHaveTextContent(
    /Private answer|Private model|0\.912345678901|Best value/,
  );
});

test("same experiment URL in another organization never borrows the cached comparison", async () => {
  const { router } = setup({ answers: [() => HttpResponse.json(privateRun())] });
  await screen.findByText("Private answer");
  const other = "0a000000-0000-4000-8000-00000000000b";
  let release = () => {};
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  let pending = false;
  server.use(
    http.get("/api/orgs/" + other, () =>
      HttpResponse.json<MyOrganization>({ id: other, name: "Another", role: "member" }),
    ),
    http.get("/api/orgs/" + other + "/experiments/:id/results", async () => {
      pending = true;
      await wait;
      return HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });
    }),
  );
  try {
    await router.navigate(PATH.replace(ORG_ID, other));
    await waitFor(() => {
      expect(pending).toBe(true);
    });
    expect(document.body).not.toHaveTextContent(
      /Private answer|Private model|0\.912345678901|Best value/,
    );
  } finally {
    release();
  }
  expect(await screen.findByText(MESSAGES.experiment_not_found)).toBeVisible();
  expect(document.body).not.toHaveTextContent(
    /Private answer|Private model|0\.912345678901|Best value/,
  );
});

test("incomplete coverage and latency stay distinct on a completed configuration", async () => {
  const data = privateRun();
  const cell = data.experiment.cells[0];
  const sibling = data.experiment.cells[1];
  if (!cell || !sibling) throw Error();
  cell.model = "model".repeat(40);
  cell.quality = {
    planned: 3,
    evaluated: 2,
    passed: 1,
    failed: 1,
    not_evaluated: 1,
    evaluator_error_rows: 1,
    limit_rows: 0,
    incomplete_rows: 0,
  };
  sibling.quality = {
    ...cell.quality,
    evaluated: 3,
    passed: 3,
    failed: 0,
    not_evaluated: 0,
    evaluator_error_rows: 0,
  };
  data.latencies = [
    { cell_id: cell.id, p50_ms: 10, observed: 3 },
    { cell_id: sibling.id, p50_ms: 0, observed: 2 },
  ];
  setup({ answers: [() => HttpResponse.json(data)] });
  const table = await screen.findByRole("table", { name: "Configurations" });
  const incomplete = within(within(table).getByRole("row", { name: /Evaluation error/ }));
  expect(incomplete.getByText("10 ms")).toBeVisible();
  expect(incomplete.getByText("3/3 observed")).toBeVisible();
  expect(incomplete.getByText(/33.33% · 1\/3/)).toBeVisible();
  expect(incomplete.getByText(/Coverage 66.67% · 2\/3/)).toBeVisible();
  const winner = within(within(table).getByRole("row", { name: /Best value/ }));
  expect(winner.getByText("0 ms")).toBeVisible();
  expect(winner.getByText(/2\/3 observed · Partial sample/)).toBeVisible();
  const threshold = screen.getByRole("spinbutton", { name: "Minimum quality percent" });
  await userEvent.clear(threshold);
  await userEvent.type(threshold, "101{Enter}");
  expect(screen.getByRole("alert")).toHaveTextContent("Current minimum 85%");
  await userEvent.keyboard("{Escape}");
  expect(threshold).toHaveValue(85);
});

test("partial measured spend is visible but never recommends a row with an unknown cost", async () => {
  const data = privateRun();
  const [x, y] = data.experiment.cells;
  if (!x || !y) throw Error();
  x.cost.has_unavailable_cost = true;
  y.cost = {
    state: "unknown",
    nominal_usd: null,
    measured_usd: null,
    estimated_usd: null,
    has_unavailable_cost: true,
  };
  setup({ answers: [() => HttpResponse.json(data)] });
  const table = await screen.findByRole("table", { name: "Configurations" });
  expect(within(table).getByText("Unknown")).toBeVisible();
  expect(within(table).getByText(/measured · Partial/)).toBeVisible();
  expect(within(table).queryByText("Best value", { exact: true })).toBeNull();
  expect(within(table).getAllByText("N/A")).toHaveLength(2);
  expect(within(table).queryByText("0 ms")).toBeNull();
});

test("a refusal for another cell keeps cached answers hidden during recovery", async () => {
  const { polls } = setup({ answers: [() => HttpResponse.json(privateRun())] });
  await screen.findByText("Best value", { exact: true });
  let release = () => {};
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  let pending = false;
  server.use(
    http.get("/api/orgs/:org/experiments/:id/results", async ({ request }) => {
      if (!new URL(request.url).searchParams.has("cell_id")) {
        pending = true;
        await wait;
      }
      return HttpResponse.json({ error: { code: "not_found" } }, { status: 404 });
    }),
  );
  try {
    await userEvent.click(screen.getByRole("button", { name: /View rows for .*Prompt v2/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Open experiment" }));
    await waitFor(() => {
      expect(pending).toBe(true);
    });
    expect(polls()).toBe(1);
    expect(document.body).not.toHaveTextContent(
      /Private answer|Private model|0\.912345678901|Best value/,
    );
  } finally {
    release();
  }
  expect(await screen.findByText(MESSAGES.experiment_not_found)).toBeVisible();
});

test("a network failure after a refusal keeps cached results hidden", async () => {
  const { queryClient } = setup({
    answers: [
      () => HttpResponse.json(privateRun()),
      () => HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 }),
      () => HttpResponse.error(),
      () => HttpResponse.error(),
      () => HttpResponse.json(privateRun()),
    ],
  });
  const refresh = () =>
    queryClient.refetchQueries({
      queryKey: getListExperimentResultsQueryKey(ORG_ID, EXPERIMENT_ID),
    });
  await screen.findByText("Best value", { exact: true });
  await refresh();
  await screen.findByText(EXPERIMENT_MESSAGES.status_stale);
  await refresh();
  await settle();
  expect(document.body).not.toHaveTextContent(
    /Private answer|Private model|0\.912345678901|Best value/,
  );

  await refresh();
  expect(await screen.findByText("Private answer")).toBeVisible();
  expect(screen.getByText("Best value", { exact: true })).toBeVisible();
});

test("a cached recommendation waits for a successful revalidation", async () => {
  const { queryClient } = setup({ answers: [() => HttpResponse.json(privateRun())] });
  await screen.findByText("Best value", { exact: true });
  let release = () => {};
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  server.use(
    http.get("/api/orgs/:org/experiments/:id/results", async () => {
      await wait;
      return HttpResponse.json({ error: { code: "forbidden" } }, { status: 403 });
    }),
  );
  const pending = queryClient.refetchQueries({
    queryKey: getListExperimentResultsQueryKey(ORG_ID, EXPERIMENT_ID),
  });
  try {
    await waitFor(() => {
      expect(screen.queryByText("Best value", { exact: true })).toBeNull();
    });
  } finally {
    release();
    await pending;
  }
  await screen.findByText(EXPERIMENT_MESSAGES.status_stale);
  expect(screen.queryByText("Private answer")).toBeNull();
});

test.each(["resolved", "succeeded", "both"])(
  "disables the recommendation when %s counts contradict the cells",
  async (problem) => {
    const data = privateRun();
    if (problem !== "succeeded") data.experiment.resolved_rows = 5;
    if (problem !== "resolved") data.experiment.counts.succeeded = 5;
    setup({ answers: [() => HttpResponse.json(data)] });
    await screen.findByText("Private answer");
    expect(screen.queryByText("Best value", { exact: true })).toBeNull();
    expect(screen.getAllByText("Incomplete results").length).toBeGreaterThan(0);
  },
);

test("an unexpected offset conceals the response and allows a fresh read", async () => {
  const wrong = { ...privateRun(), offset: 50 };
  setup({ answers: [() => HttpResponse.json(wrong), () => HttpResponse.json(privateRun())] });
  const retry = await screen.findByRole("button", { name: "Try again" });
  expect(screen.queryByText("Private answer")).toBeNull();
  await userEvent.click(retry);
  expect(await screen.findByText("Private answer")).toBeVisible();
});

test.each(["gap", "short failed cell"])(
  "a missing response position suppresses the decision (%s)",
  async (problem) => {
    const data = privateRun();
    const [cell, sibling] = data.experiment.cells;
    const last = data.items[2];
    if (!cell || !sibling || !last || !sibling.quality) throw Error();
    if (problem === "gap") last.item_idx = 3;
    else {
      data.experiment.status = "completed_with_errors";
      data.experiment.counts = { succeeded: 5, failed: 1 };
      cell.status = "failed";
      cell.counts = { succeeded: 2, failed: 1 };
      sibling.quality = { ...sibling.quality, passed: 3, failed: 0 };
      data.items.pop();
    }
    setup({ answers: [() => HttpResponse.json(data)] });
    await screen.findByText("Private answer");
    expect(screen.queryByText("Best value", { exact: true })).toBeNull();
    expect(screen.getByText(/Incomplete response page/)).toBeVisible();
  },
);
