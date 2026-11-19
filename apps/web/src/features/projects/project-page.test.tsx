import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  type DatasetOut,
  type MemberOut,
  type MyOrganization,
  type ProjectOut,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT: ProjectOut = {
  id: "00000000-0000-4000-8000-0000000000b1",
  name: "Alpha",
  description: "Support answers",
  created_by: USER_A.id,
  created_at: "2026-11-01T00:00:00Z",
};
const dataset = (id: string, name: string, createdBy: string | null): DatasetOut => ({
  id,
  project_id: PROJECT.id,
  name,
  row_count: 120,
  columns: ["question", "answer"],
  created_by: createdBy,
  created_at: "2026-11-02T00:00:00Z",
});
const MINE = dataset("00000000-0000-4000-8000-0000000000d1", "Tickets", USER_A.id);
const GONE = dataset("00000000-0000-4000-8000-0000000000d2", "Old tickets", null);
const ME: MemberOut = {
  user_id: USER_A.id,
  email: USER_A.email,
  role: "member",
  joined_at: "2026-11-01T00:00:00Z",
};

type Answer = () => Response;

function setup({
  path = `/orgs/${ORG_ID}/projects/${PROJECT.id}`,
  project = () => HttpResponse.json(PROJECT),
  datasets = [MINE, GONE],
}: { path?: string; project?: Answer; datasets?: DatasetOut[] } = {}) {
  const projectCalls: string[] = [];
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
    http.get("/api/limits", () =>
      HttpResponse.json({
        dataset: { max_bytes: 1000, max_rows: 10, max_columns: 10, max_value_chars: 100 },
        names: {
          project_name: { max_chars: 200, max_bytes: 600 },
          project_description: { max_chars: 2000, max_bytes: 6000 },
          dataset_name: { max_chars: 200, max_bytes: 600 },
          column_name: { max_chars: 100, max_bytes: 300 },
        },
        password: { min_length: 12, max_length: 128 },
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}/projects`, () => HttpResponse.json([PROJECT])),
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId`, ({ params }) => {
      projectCalls.push(String(params.projectId));
      return project();
    }),
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId/datasets`, () => HttpResponse.json(datasets)),
    http.get(`/api/orgs/${ORG_ID}/members`, () => HttpResponse.json([ME])),
  );
  return { ...renderRoutes(path, routes), projectCalls };
}

describe("the project page", () => {
  test("opened from the projects list: name, description and its datasets", async () => {
    const { address } = setup({ path: `/orgs/${ORG_ID}/projects` });
    await userEvent.click(await screen.findByRole("link", { name: "Alpha" }));

    expect(await screen.findByRole("heading", { name: "Alpha", level: 1 })).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ORG_ID}/projects/${PROJECT.id}`);
    expect(screen.getByText("Support answers")).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Datasets" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    const mine = within(rows[1] as HTMLElement);
    expect(mine.getByText("Tickets")).toBeInTheDocument();
    expect(mine.getByText("120")).toBeInTheDocument();
    expect(mine.getByText("2")).toBeInTheDocument();
    expect(await mine.findByText(USER_A.email)).toBeInTheDocument();
    // Below md the columns hide and their values sit under the name (mobile design 3e).
    expect(
      mine.getByText((text) =>
        text.startsWith(`120 rows · 2 columns · Added by ${USER_A.email} · Created `),
      ),
    ).toBeInTheDocument();
    // An author who left (or whose account is gone) is not shown as an id.
    expect(within(rows[2] as HTMLElement).getByText("Former member")).toBeInTheDocument();
  });

  test("no datasets", async () => {
    setup({ datasets: [] });
    expect(await screen.findByText(/No datasets yet/)).toBeInTheDocument();
  });

  test("the way back to the list", async () => {
    const { address } = setup();
    await userEvent.click(await screen.findByRole("link", { name: "All projects" }));
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ORG_ID}/projects`);
  });

  test("an id the API would not write: not found, nothing asked", async () => {
    const { projectCalls } = setup({
      path: `/orgs/${ORG_ID}/projects/${PROJECT.id.toUpperCase()}`,
    });
    expect(await screen.findByText(MESSAGES.project_not_found)).toBeInTheDocument();
    await settle();
    expect(projectCalls).toEqual([]);
  });

  test("a deleted project (404): not found", async () => {
    setup({ project: status(404, "not_found") });
    expect(await screen.findByText(MESSAGES.project_not_found)).toBeInTheDocument();
  });

  test("an answer for another id is never shown under this address", async () => {
    setup({ project: () => HttpResponse.json({ ...PROJECT, id: GONE.id, name: "Other" }) });
    expect(await screen.findByText(MESSAGES.project_not_found)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Other" })).toBeNull();
  });
});
