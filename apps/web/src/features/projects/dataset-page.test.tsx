import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  type DatasetOut,
  type ItemsPage,
  type MyOrganization,
  type ProjectOut,
  type Role,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { DATASET_DELETE_MESSAGES, MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";
import { PAGE_SIZE } from "./DatasetPage";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT_ID = "00000000-0000-4000-8000-0000000000b1";
const OTHER_PROJECT = "00000000-0000-4000-8000-0000000000b2";
const DATASET_ID = "00000000-0000-4000-8000-0000000000d1";
const OTHER_USER = "00000000-0000-4000-8000-0000000000c1";
const PATH = `/orgs/${ORG_ID}/projects/${PROJECT_ID}/datasets/${DATASET_ID}`;

const dataset = (overrides: Partial<DatasetOut> = {}): DatasetOut => ({
  id: DATASET_ID,
  project_id: PROJECT_ID,
  name: "Tickets",
  row_count: 120,
  columns: ["question", "score", "flag", "note"],
  created_by: USER_A.id,
  created_at: "2026-11-02T00:00:00Z",
  ...overrides,
});

/** Rows numbered from `offset`: the question names its row. */
const rows = (offset: number, count: number) =>
  Array.from({ length: count }, (_, index) => ({
    question: `q${String(offset + index + 1)}`,
    score: 0.5,
    flag: true,
    note: null,
  }));

type Answer = (offset: number) => Response;

function setup({
  role = "member",
  meta = dataset(),
  items = (offset) =>
    HttpResponse.json<ItemsPage>({
      dataset: meta,
      offset,
      items: rows(offset, Math.max(0, Math.min(PAGE_SIZE, meta.row_count - offset))),
    }),
  remove = [() => new HttpResponse(null, { status: 204 })],
}: {
  role?: Role;
  meta?: DatasetOut;
  items?: Answer;
  remove?: (() => Response)[];
} = {}) {
  const requests: string[] = [];
  const removals: string[] = [];
  let orgCalls = 0;
  let listCalls = 0;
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
    http.get(`/api/orgs/${ORG_ID}/datasets/:datasetId/items`, ({ request }) => {
      const url = new URL(request.url);
      requests.push(url.search);
      return items(Number(url.searchParams.get("offset")));
    }),
    http.delete(`/api/orgs/${ORG_ID}/datasets/:datasetId`, ({ request }) => {
      removals.push(new URL(request.url).pathname);
      return (remove[Math.min(removals.length - 1, remove.length - 1)] as () => Response)();
    }),
    // The project page, where a deleted dataset leads.
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId`, () =>
      HttpResponse.json<ProjectOut>({
        id: PROJECT_ID,
        name: "Alpha",
        description: "",
        created_by: USER_A.id,
        created_at: "2026-11-01T00:00:00Z",
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId/datasets`, () => {
      listCalls += 1;
      return HttpResponse.json([]);
    }),
    http.get(`/api/orgs/${ORG_ID}/members`, () => HttpResponse.json([])),
    http.get("/api/limits", () => HttpResponse.json({ dataset: {}, names: {} })),
    // The run form the router puts on this page (features/experiments); no models here.
    http.get("/api/models", () => HttpResponse.json([])),
  );
  const rendered = renderRoutes(PATH, routes);
  return {
    ...rendered,
    requests,
    removals,
    orgCalls: () => orgCalls,
    listCalls: () => listCalls,
  };
}

const table = () => screen.findByRole("table", { name: "Tickets" });

describe("the dataset page", () => {
  test("columns from the dataset, values as text; null and a missing field differ", async () => {
    setup({
      meta: dataset({ row_count: 2 }),
      items: () =>
        HttpResponse.json<ItemsPage>({
          dataset: dataset({ row_count: 2 }),
          offset: 0,
          items: [
            { question: "<img src=x onerror=alert(1)>", score: 1, flag: false, note: null },
            { question: "second" },
          ],
        }),
    });
    const rendered = await table();
    const headers = within(rendered)
      .getAllByRole("columnheader")
      .map((cell) => cell.textContent);
    expect(headers).toEqual(["#", "question", "score", "flag", "note"]);
    expect(within(rendered).getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(rendered.querySelector("img")).toBeNull();
    const [, first, second] = within(rendered).getAllByRole("row");
    expect(within(first as HTMLElement).getByText("false")).toBeInTheDocument();
    expect(within(first as HTMLElement).getByText("null")).toBeInTheDocument();
    expect(within(second as HTMLElement).getAllByText("—")).toHaveLength(3);
  });

  test("a column named like an Object.prototype property, missing in a row, is empty (security review LOW-2)", async () => {
    const meta = dataset({ row_count: 1, columns: ["constructor", "toString", "__proto__"] });
    setup({
      meta,
      items: () => HttpResponse.json<ItemsPage>({ dataset: meta, offset: 0, items: [{}] }),
    });
    const rendered = await table();
    const [, row] = within(rendered).getAllByRole("row");
    expect(within(row as HTMLElement).getAllByText("—")).toHaveLength(3);
    expect(rendered.textContent).not.toMatch(/native code|object Object/);
  });

  test("pages of fifty: next and previous, the edges inert", async () => {
    const { requests } = setup();
    await table();
    expect(screen.getByText("Rows 1–50 of 120")).toBeInTheDocument();
    const previous = screen.getByRole("button", { name: "Previous" });
    const next = screen.getByRole("button", { name: "Next" });
    expect(previous).toHaveAttribute("aria-disabled", "true");

    await userEvent.click(next);
    expect(await screen.findByText("q51")).toBeInTheDocument();
    await userEvent.click(next);
    expect(await screen.findByText("Rows 101–120 of 120")).toBeInTheDocument();
    expect(next).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(next);
    await userEvent.click(previous);
    expect(await screen.findByText("Rows 51–100 of 120")).toBeInTheDocument();
    expect(requests).toEqual([
      `?offset=0&limit=${String(PAGE_SIZE)}`,
      `?offset=50&limit=${String(PAGE_SIZE)}`,
      `?offset=100&limit=${String(PAGE_SIZE)}`,
    ]);
  });

  test("an id the API would not write: not found, nothing asked", async () => {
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
    renderRoutes(`/orgs/${ORG_ID}/projects/${PROJECT_ID}/datasets/not-a-uuid`, routes);
    expect(await screen.findByText(MESSAGES.dataset_not_found)).toBeInTheDocument();
    await settle();
  });

  test("a deleted dataset (404): not found", async () => {
    setup({ items: () => status(404, "not_found")() });
    expect(await screen.findByText(MESSAGES.dataset_not_found)).toBeInTheDocument();
  });

  test("a dataset of another project is never shown under this project's address", async () => {
    setup({ meta: dataset({ project_id: OTHER_PROJECT }) });
    expect(await screen.findByText(MESSAGES.dataset_not_found)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("deleting a dataset", () => {
  test("offered to its author and to admins, not to other members", async () => {
    setup({ meta: dataset({ created_by: OTHER_USER }) });
    await table();
    expect(screen.queryByRole("button", { name: "Delete dataset…" })).toBeNull();
  });

  test.each<Role>(["admin", "owner"])("an %s may delete anyone's", async (role) => {
    setup({ role, meta: dataset({ created_by: OTHER_USER }) });
    await table();
    expect(screen.getByRole("button", { name: "Delete dataset…" })).toBeInTheDocument();
  });

  test("confirmed: DELETE, back to the project, its list asked again", async () => {
    const { removals, address, listCalls } = setup();
    await table();
    await userEvent.click(screen.getByRole("button", { name: "Delete dataset…" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete Tickets?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete dataset" }));

    expect(await screen.findByRole("heading", { name: "Alpha", level: 1 })).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ORG_ID}/projects/${PROJECT_ID}`);
    expect(removals).toEqual([`/api/orgs/${ORG_ID}/datasets/${DATASET_ID}`]);
    await waitFor(() => {
      expect(listCalls()).toBeGreaterThanOrEqual(1);
    });
  });

  test("refused (the role changed meanwhile): the text in the dialog, the organization asked again", async () => {
    const { orgCalls } = setup({ remove: [status(403, "forbidden")] });
    await table();
    await userEvent.click(screen.getByRole("button", { name: "Delete dataset…" }));
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete dataset" }));
    expect(await within(dialog).findByText(DATASET_DELETE_MESSAGES.forbidden)).toBeVisible();
    await waitFor(() => {
      expect(orgCalls()).toBe(2);
    });
  });
});
