import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ExperimentListItem, ExperimentListPage } from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { renderRoutes, sessionOf, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const org = "00000000-0000-4000-8000-000000000001";
const project = "00000000-0000-4000-8000-000000000002";
const otherProject = "00000000-0000-4000-8000-000000000003";
const dataset = "00000000-0000-4000-8000-000000000004";
const experiment = "00000000-0000-4000-8000-000000000005";
const path = `/orgs/${org}/projects/${project}/experiments`;
const row: ExperimentListItem = {
  id: experiment,
  dataset_id: dataset,
  dataset_name: "Tickets",
  name: "First experiment",
  status: "running",
  created_at: "2026-12-10T00:00:00Z",
  author: { kind: "self", label: null },
  provider: "groq",
  model: "synthetic-model",
  dataset_rows: 3,
  cell_count: 1,
  model_count: 1,
  version_count: 1,
  models: [{ provider: "groq", model: "synthetic-model" }],
  unstarted_rows: 0,
  open_reservations: 1,
  resolved_rows: 1,
  total_rows: 3,
  cost: {
    state: "measured",
    nominal_usd: "0.000000075000",
    measured_usd: "0.000000075000",
    estimated_usd: null,
    has_unavailable_cost: false,
  },
};

function projectMocks(list: Parameters<typeof http.get>[1]) {
  const orgData = { id: org, name: "Acme", role: "member" as const };
  server.use(
    http.get("/api/limits", () =>
      HttpResponse.json({ names: { project_name: { max_chars: 200, max_bytes: 600 } } }),
    ),
    http.get("/api/auth/session", () =>
      HttpResponse.json({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [orgData],
      }),
    ),
    http.get(`/api/orgs/${org}`, () => HttpResponse.json(orgData)),
    http.get(`/api/orgs/${org}/projects/:projectId`, ({ params }) =>
      HttpResponse.json({
        id: params.projectId,
        name: "Support",
        description: "",
        created_by: USER_A.id,
      }),
    ),
    http.get(`/api/orgs/${org}/projects/:projectId/datasets`, () =>
      HttpResponse.json([{ id: dataset, name: "Tickets" }]),
    ),
    http.get(`/api/orgs/${org}/projects/:projectId/experiments`, list),
  );
}

function response(
  items: ExperimentListItem[],
  next: string | null = null,
  prev: string | null = null,
) {
  return HttpResponse.json<ExperimentListPage>({ items, next_cursor: next, prev_cursor: prev });
}

it("keeps the filters in the URL, clears cursors on filter change and formats exact amounts", async () => {
  const user = userEvent.setup();
  const requests: URLSearchParams[] = [];
  projectMocks(({ request }) => {
    const search = new URL(request.url).searchParams;
    requests.push(search);
    return response(
      [{ ...row, name: search.has("after") ? "Older experiment" : row.name }],
      "next-page",
    );
  });
  const { router } = renderRoutes(path + `?dataset_id=${dataset}`, routes);
  await screen.findByRole("link", { name: row.name });
  expect(screen.getAllByText("$0.000000075", { exact: true }).length).toBeGreaterThan(0);
  await user.click(screen.getByRole("button", { name: "Next page" }));
  await screen.findByRole("link", { name: "Older experiment" });
  expect(router.state.location.search).toContain("after=next-page");
  expect(screen.getByRole("heading", { name: "Experiments" })).toHaveFocus();
  await user.selectOptions(screen.getByLabelText("Status"), "running");
  await waitFor(() => {
    expect(requests.at(-1)?.get("status")).toBe("running");
    expect(requests.at(-1)?.get("dataset_id")).toBe(dataset);
    expect(requests.at(-1)?.has("after")).toBe(false);
  });
  await user.type(screen.getByRole("searchbox", { name: "Search by name" }), "First");
  await user.keyboard("{Enter}");
  await waitFor(() => {
    expect(router.state.location.search).toContain("q=First");
  });
  expect(screen.getByRole("searchbox", { name: "Search by name" })).toHaveFocus();
});

it("hides previous project data during a context switch and on access loss during refresh", async () => {
  let blocked = false;
  let finish: (() => void) | undefined;
  projectMocks(async ({ params }) => {
    if (params.projectId === otherProject) {
      await new Promise<void>((resolve) => {
        finish = resolve;
      });
      return response([{ ...row, name: "Other project run" }]);
    }
    return blocked
      ? HttpResponse.json({ error: { code: "not_found" } }, { status: 404 })
      : response([row]);
  });
  const { router, queryClient } = renderRoutes(path, routes);
  await screen.findByRole("link", { name: row.name });
  await act(async () => router.navigate(path.replace(project, otherProject)));
  expect(screen.queryByRole("link", { name: row.name })).not.toBeInTheDocument();
  await waitFor(() => {
    expect(finish).toBeDefined();
  });
  finish?.();
  await screen.findByRole("link", { name: "Other project run" });
  await act(async () => router.navigate(path));
  await screen.findByRole("link", { name: row.name });
  blocked = true;
  await act(async () => {
    await queryClient.invalidateQueries();
  });
  expect(await screen.findByRole("heading", { name: "Not found" })).toBeVisible();
  expect(screen.queryByRole("link", { name: row.name })).not.toBeInTheDocument();
});

it("keeps history visible and lets the user retry failed dataset options", async () => {
  projectMocks(() => response([row]));
  let attempts = 0;
  let failed = true;
  // Wait for the query client's real retry before looking for the manual action.
  const retried = new Promise<void>((resolve) => {
    server.use(
      http.get(`/api/orgs/${org}/projects/${project}/datasets`, () => {
        if (++attempts === 2) resolve();
        return failed
          ? new HttpResponse(null, { status: 500 })
          : HttpResponse.json([{ id: dataset, name: "Tickets" }]);
      }),
    );
  });
  renderRoutes(path, routes);
  await screen.findByRole("link", { name: row.name });
  await act(async () => retried);
  const retry = await screen.findByRole("button", { name: "Retry datasets" });
  expect(screen.getByLabelText("Dataset")).toBeDisabled();
  failed = false;
  await userEvent.click(retry);
  expect(await screen.findByRole("option", { name: "Tickets" })).toBeVisible();
  expect(screen.getByLabelText("Dataset")).toBeEnabled();
  expect(attempts).toBe(3);
});

it("links a matrix once and preserves its partial amounts and unstarted positions", async () => {
  const record: ExperimentListItem = {
    ...row,
    model: null,
    provider: null,
    status: "cancelled",
    dataset_rows: 50,
    cell_count: 4,
    model_count: 2,
    version_count: 2,
    models: [...row.models, { provider: "groq", model: "second" }],
    unstarted_rows: 100,
    resolved_rows: 100,
    total_rows: 200,
    open_reservations: 0,
    cost: {
      ...row.cost,
      state: "mixed",
      nominal_usd: "0.000000075001",
      estimated_usd: "0.000000000001",
      has_unavailable_cost: true,
    },
  };
  projectMocks(() => response([record]));
  renderRoutes(path, routes);
  const links = await screen.findAllByRole("link", { name: row.name });
  expect(links).toHaveLength(1);
  expect(links[0]).toHaveAttribute("href", "/orgs/" + org + "/experiments/" + experiment);
  expect(
    screen.getByText(/2 models × 2 versions .* synthetic-model, second .* 100 never started/),
  ).toBeVisible();
  expect(screen.getByText("100 / 200")).toBeVisible();
  expect(screen.getByText("$0.000000075001")).toBeVisible();
  expect(screen.getAllByText(/Measured \+ estimated .* Partial cost/).length).toBeGreaterThan(0);
});
