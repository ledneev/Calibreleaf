import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type LimitsOut, type MyOrganization, type ProjectOut, type SessionOut } from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES, PROJECT_MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const project = (id: string, name: string, description = ""): ProjectOut => ({
  id,
  name,
  description,
  created_by: USER_A.id,
  created_at: "2026-11-01T00:00:00Z",
});
const ALPHA = project("00000000-0000-4000-8000-0000000000b1", "Alpha", "Support answers");
const BETA = project("00000000-0000-4000-8000-0000000000b2", "Beta");
const LIMITS = {
  names: {
    project_name: { max_chars: 5, max_bytes: 15 },
    project_description: { max_chars: 10, max_bytes: 30 },
  },
} as unknown as LimitsOut;

type Answer = () => Response | Promise<Response>;

/** The projects page of ORG_ID; the list and create answer from their lists (the last repeats). */
function setup({
  lists = [[ALPHA, BETA]],
  create = [() => HttpResponse.json(BETA, { status: 201 })],
  orgAnswers = [
    () => HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role: "member" }),
  ],
}: { lists?: Answer[] | ProjectOut[][]; create?: Answer[]; orgAnswers?: Answer[] } = {}) {
  const listAnswers: Answer[] = lists.map((entry) =>
    typeof entry === "function" ? entry : () => HttpResponse.json<ProjectOut[]>(entry),
  );
  let listCalls = 0;
  let orgCalls = 0;
  const bodies: unknown[] = [];
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [{ id: ORG_ID, name: "Acme", role: "member" }],
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}`, () => {
      orgCalls += 1;
      return (orgAnswers[Math.min(orgCalls - 1, orgAnswers.length - 1)] as Answer)();
    }),
    http.get("/api/limits", () => HttpResponse.json(LIMITS)),
    http.get(`/api/orgs/${ORG_ID}/projects`, () => {
      listCalls += 1;
      return (listAnswers[Math.min(listCalls - 1, listAnswers.length - 1)] as Answer)();
    }),
    http.post(`/api/orgs/${ORG_ID}/projects`, async ({ request }) => {
      bodies.push(await request.json());
      return (create[Math.min(bodies.length - 1, create.length - 1)] as Answer)();
    }),
  );
  const rendered = renderRoutes(`/orgs/${ORG_ID}/projects`, routes);
  return {
    ...rendered,
    bodies,
    listCalls: () => listCalls,
    orgCalls: () => orgCalls,
  };
}

async function openCreate() {
  await userEvent.click(await screen.findByRole("button", { name: "New project…" }));
  return screen.findByRole("dialog", { name: "New project" });
}

describe("the projects list", () => {
  test("name, description and creation date of each project", async () => {
    setup();
    const table = await screen.findByRole("table", { name: "Projects" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[1] as HTMLElement).getByText("Alpha")).toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).getByText("Support answers")).toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).getByText("Nov 1, 2026")).toBeInTheDocument();
  });

  test("empty", async () => {
    setup({ lists: [[]] });
    expect(await screen.findByText(/No projects yet/)).toBeInTheDocument();
  });

  // A 4xx: the query client retries 5xx and network errors on its own first.
  test("an error, then a retry that loads the list", async () => {
    setup({ lists: [status(400, "unknown"), () => HttpResponse.json([ALPHA])] });
    const retry = await screen.findByRole("button", { name: "Try again" });
    await userEvent.click(retry);
    expect(await screen.findByText("Alpha")).toBeInTheDocument();
  });

  test("a project name is text, never markup", async () => {
    setup({ lists: [[project(ALPHA.id, "<b>bold</b>")]] });
    expect(await screen.findByText("<b>bold</b>")).toBeInTheDocument();
  });
});

describe("creating a project", () => {
  test("from the keyboard: sends the fields, closes and asks the list again", async () => {
    const { bodies, listCalls } = setup();
    await screen.findByText("Alpha");
    await userEvent.tab();
    while (document.activeElement?.textContent !== "New project…") await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog", { name: "New project" });
    // Radix focuses the first control (the close button); the name field comes next.
    await userEvent.tab();
    expect(within(dialog).getByLabelText("Name")).toHaveFocus();
    await userEvent.keyboard("Gamma");
    await userEvent.tab();
    await userEvent.keyboard("Evals{Enter}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(bodies).toEqual([{ name: "Gamma", description: "Evals" }]);
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("lengths are checked before sending, in code points after trimming", async () => {
    const { bodies } = setup();
    const dialog = await openCreate();
    const name = within(dialog).getByLabelText("Name");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(await within(dialog).findByText(PROJECT_MESSAGES.name_required)).toBeInTheDocument();

    await userEvent.type(name, "abcdef");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(await within(dialog).findByText(PROJECT_MESSAGES.name_too_long)).toBeInTheDocument();
    expect(name).toHaveAttribute("aria-invalid", "true");

    await userEvent.clear(name);
    // Five emoji: ten UTF-16 units, five code points, but twenty bytes (limit 15).
    await userEvent.type(name, "😀😀😀😀😀");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(await within(dialog).findByText(PROJECT_MESSAGES.name_too_long)).toBeInTheDocument();

    await userEvent.clear(name);
    await userEvent.type(name, "  абв  ");
    await userEvent.type(within(dialog).getByLabelText("Description"), "a".repeat(11));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(
      await within(dialog).findByText(PROJECT_MESSAGES.description_too_long),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(PROJECT_MESSAGES.name_too_long)).toBeNull();
    await settle();
    expect(bodies).toEqual([]);
  });

  test("a taken name is shown at the field, the dialog stays open", async () => {
    setup({ create: [status(409, "name_taken")] });
    const dialog = await openCreate();
    await userEvent.type(within(dialog).getByLabelText("Name"), "Alpha");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(await within(dialog).findByText(PROJECT_MESSAGES.name_taken)).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Name")).toHaveAttribute("aria-invalid", "true");
  });

  test("no answer: the outcome is unknown, the list is asked again", async () => {
    const { listCalls } = setup({ create: [() => HttpResponse.error()] });
    await screen.findByText("Alpha");
    const dialog = await openCreate();
    await userEvent.type(within(dialog).getByLabelText("Name"), "Gamma");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(
      await within(dialog).findByText(PROJECT_MESSAGES.create_unconfirmed),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("the organization is gone: its guard asks again", async () => {
    const { orgCalls } = setup({ create: [status(404, "not_found")] });
    const dialog = await openCreate();
    await userEvent.type(within(dialog).getByLabelText("Name"), "Gamma");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(await screen.findByText(MESSAGES.not_found)).toBeInTheDocument();
    await waitFor(() => {
      expect(orgCalls()).toBe(2);
    });
  });

  test("while on its way the dialog cannot be closed", async () => {
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup({
      create: [
        async () => {
          await answered;
          return HttpResponse.json(BETA, { status: 201 });
        },
      ],
    });
    const dialog = await openCreate();
    await userEvent.type(within(dialog).getByLabelText("Name"), "Gamma");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    await userEvent.keyboard("{Escape}");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("dialog", { name: "New project" })).toBeInTheDocument();
    release();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});
