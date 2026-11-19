import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  type LimitsOut,
  type MyOrganization,
  type ProjectOut,
  type Role,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES, PROJECT_MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const OTHER_USER = "00000000-0000-4000-8000-0000000000c1";
const project = (
  id: string,
  name: string,
  description = "",
  createdBy = USER_A.id,
): ProjectOut => ({
  id,
  name,
  description,
  created_by: createdBy,
  created_at: "2026-11-01T00:00:00Z",
});
// Alpha is the user's own, Beta someone else's.
const ALPHA = project("00000000-0000-4000-8000-0000000000b1", "Alpha", "Support answers");
const BETA = project("00000000-0000-4000-8000-0000000000b2", "Beta", "", OTHER_USER);
const LIMITS = {
  names: {
    project_name: { max_chars: 5, max_bytes: 15 },
    project_description: { max_chars: 20, max_bytes: 60 },
  },
} as unknown as LimitsOut;

type Answer = () => Response | Promise<Response>;

/** Answers from a list (the last repeats); records each request's path and body. */
function answers(list: Answer[]) {
  const calls: { path: string; body: string }[] = [];
  const next = async (request: Request) => {
    calls.push({ path: new URL(request.url).pathname, body: await request.text() });
    return (list[Math.min(calls.length - 1, list.length - 1)] as Answer)();
  };
  return { calls, next };
}

const noContent = () => new HttpResponse(null, { status: 204 });

/** The projects page of ORG_ID for a user with `role`; every endpoint answers from its list. */
function setup({
  role = "member",
  lists = [[ALPHA, BETA]],
  create = [() => HttpResponse.json(BETA, { status: 201 })],
  patch = [() => HttpResponse.json(ALPHA)],
  remove = [noContent],
  orgAnswers,
}: {
  role?: Role;
  lists?: Answer[] | ProjectOut[][];
  create?: Answer[];
  patch?: Answer[];
  remove?: Answer[];
  orgAnswers?: Answer[];
} = {}) {
  const list = answers(
    lists.map((entry) =>
      typeof entry === "function" ? entry : () => HttpResponse.json<ProjectOut[]>(entry),
    ),
  );
  const org = answers(
    orgAnswers ?? [() => HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role })],
  );
  const creates = answers(create);
  const patches = answers(patch);
  const removals = answers(remove);
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [{ id: ORG_ID, name: "Acme", role }],
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}`, ({ request }) => org.next(request)),
    http.get("/api/limits", () => HttpResponse.json(LIMITS)),
    http.get(`/api/orgs/${ORG_ID}/projects`, ({ request }) => list.next(request)),
    http.post(`/api/orgs/${ORG_ID}/projects`, ({ request }) => creates.next(request)),
    http.patch(`/api/orgs/${ORG_ID}/projects/:projectId`, ({ request }) => patches.next(request)),
    http.delete(`/api/orgs/${ORG_ID}/projects/:projectId`, ({ request }) => removals.next(request)),
  );
  const rendered = renderRoutes(`/orgs/${ORG_ID}/projects`, routes);
  return {
    ...rendered,
    bodies: () => creates.calls.map((call) => JSON.parse(call.body) as unknown),
    patches,
    removals,
    listCalls: () => list.calls.length,
    orgCalls: () => org.calls.length,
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
    // Below md the columns hide and their values sit under the name (mobile design 3e).
    expect(
      within(rows[1] as HTMLElement).getByText("Support answers · Created Nov 1, 2026"),
    ).toBeInTheDocument();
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
    expect(bodies()).toEqual([{ name: "Gamma", description: "Evals" }]);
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
    await userEvent.type(within(dialog).getByLabelText("Description"), "a".repeat(21));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create project" }));
    expect(
      await within(dialog).findByText(PROJECT_MESSAGES.description_too_long),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(PROJECT_MESSAGES.name_too_long)).toBeNull();
    await settle();
    expect(bodies()).toEqual([]);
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

const actionsFor = (name: string) => screen.queryByRole("button", { name: `Actions for ${name}` });

async function openActions(name: string) {
  await userEvent.click(await screen.findByRole("button", { name: `Actions for ${name}` }));
  return screen.getByRole("menu");
}

async function openDelete(name: string) {
  const menu = await openActions(name);
  await userEvent.click(within(menu).getByRole("menuitem", { name: "Delete project…" }));
  return screen.findByRole("alertdialog", { name: `Delete ${name}?` });
}

describe("what each role is offered (services/projects.py can_modify)", () => {
  test("a member: only their own project", async () => {
    setup({ role: "member" });
    expect(await screen.findByRole("button", { name: "Actions for Alpha" })).toBeInTheDocument();
    expect(actionsFor("Beta")).toBeNull();
  });

  test.each<Role>(["admin", "owner"])("an %s: every project", async (role) => {
    setup({ role });
    expect(await screen.findByRole("button", { name: "Actions for Alpha" })).toBeInTheDocument();
    expect(actionsFor("Beta")).toBeInTheDocument();
  });
});

describe("editing a project", () => {
  test("the fields start from the project; saving sends both and reloads the list", async () => {
    const { patches, listCalls } = setup();
    const menu = await openActions("Alpha");
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Edit…" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Alpha" });
    const name = within(dialog).getByLabelText("Name");
    expect(name).toHaveValue("Alpha");
    expect(within(dialog).getByLabelText("Description")).toHaveValue("Support answers");
    await userEvent.clear(name);
    await userEvent.type(name, "Omega{Enter}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(patches.calls).toEqual([
      {
        path: `/api/orgs/${ORG_ID}/projects/${ALPHA.id}`,
        body: JSON.stringify({ name: "Omega", description: "Support answers" }),
      },
    ]);
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("refused (the role changed meanwhile): a text on the page, list and organization reloaded", async () => {
    const { listCalls, orgCalls } = setup({ patch: [status(403, "forbidden")] });
    const menu = await openActions("Alpha");
    await userEvent.click(within(menu).getByRole("menuitem", { name: "Edit…" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Alpha" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText(PROJECT_MESSAGES.forbidden)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => {
      expect(listCalls()).toBe(2);
      expect(orgCalls()).toBe(2);
    });
  });
});

describe("deleting a project", () => {
  test("only after its name is typed; then DELETE and the list reloaded", async () => {
    const { removals, listCalls } = setup();
    const dialog = await openDelete("Alpha");
    const confirm = within(dialog).getByRole("button", { name: "Delete project" });
    expect(confirm).toHaveAttribute("aria-disabled", "true");

    const field = within(dialog).getByLabelText("Type the project's name to confirm");
    await userEvent.type(field, "alpha{Enter}");
    await userEvent.click(confirm);
    await settle();
    expect(removals.calls).toEqual([]);

    await userEvent.clear(field);
    await userEvent.type(field, " Alpha ");
    expect(confirm).not.toHaveAttribute("aria-disabled");
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(removals.calls.map((call) => call.path)).toEqual([
      `/api/orgs/${ORG_ID}/projects/${ALPHA.id}`,
    ]);
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
    expect(screen.getByRole("heading", { name: "Projects" })).toHaveFocus();
  });

  test("someone else's dataset inside: the reason in the open dialog", async () => {
    setup({ remove: [status(409, "project_has_foreign_datasets")] });
    const dialog = await openDelete("Alpha");
    await userEvent.type(
      within(dialog).getByLabelText("Type the project's name to confirm"),
      "Alpha{Enter}",
    );
    expect(
      await within(dialog).findByText(MESSAGES.project_has_foreign_datasets),
    ).toBeInTheDocument();
  });

  test("already gone: the text, the list and the organization reloaded", async () => {
    const { listCalls, orgCalls } = setup({ remove: [status(404, "not_found")] });
    const dialog = await openDelete("Alpha");
    await userEvent.type(
      within(dialog).getByLabelText("Type the project's name to confirm"),
      "Alpha{Enter}",
    );
    expect(await within(dialog).findByText(PROJECT_MESSAGES.not_found)).toBeInTheDocument();
    await waitFor(() => {
      expect(listCalls()).toBe(2);
      expect(orgCalls()).toBe(2);
    });
  });

  test("while on its way: the dialog stays, no row menu opens", async () => {
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { removals } = setup({
      role: "admin",
      remove: [
        async () => {
          await answered;
          return noContent();
        },
      ],
    });
    const dialog = await openDelete("Alpha");
    await userEvent.type(
      within(dialog).getByLabelText("Type the project's name to confirm"),
      "Alpha{Enter}",
    );
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete project" }));
    release();
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(removals.calls).toHaveLength(1);
  });
});
