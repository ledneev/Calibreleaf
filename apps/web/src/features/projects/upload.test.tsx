import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  type DatasetOut,
  type LimitsOut,
  type MyOrganization,
  type ProjectOut,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { DATASET_MESSAGES, DATASET_REASON_MESSAGES, MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PROJECT: ProjectOut = {
  id: "00000000-0000-4000-8000-0000000000b1",
  name: "Alpha",
  description: "",
  created_by: USER_A.id,
  created_at: "2026-11-01T00:00:00Z",
};
const CREATED: DatasetOut = {
  id: "00000000-0000-4000-8000-0000000000d1",
  project_id: PROJECT.id,
  name: "tickets",
  row_count: 2,
  columns: ["q"],
  created_by: USER_A.id,
  created_at: "2026-11-02T00:00:00Z",
};
const LIMITS = {
  dataset: { max_bytes: 200, max_rows: 100, max_columns: 10, max_value_chars: 100 },
  names: {
    project_name: { max_chars: 200, max_bytes: 600 },
    project_description: { max_chars: 2000, max_bytes: 6000 },
    dataset_name: { max_chars: 200, max_bytes: 600 },
    column_name: { max_chars: 100, max_bytes: 300 },
  },
} as unknown as LimitsOut;

type Answer = (request: Request) => Response | Promise<Response>;

function setup({
  upload = [() => HttpResponse.json(CREATED, { status: 201 })],
  project = [() => HttpResponse.json(PROJECT)],
}: { upload?: Answer[]; project?: Answer[] } = {}) {
  const uploads: { body: string; signal: AbortSignal }[] = [];
  let listCalls = 0;
  let projectCalls = 0;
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
    http.get("/api/limits", () => HttpResponse.json(LIMITS)),
    http.get(`/api/orgs/${ORG_ID}/members`, () => HttpResponse.json([])),
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId`, ({ request }) => {
      projectCalls += 1;
      return (project[Math.min(projectCalls - 1, project.length - 1)] as Answer)(request);
    }),
    http.get(`/api/orgs/${ORG_ID}/projects/:projectId/datasets`, () => {
      listCalls += 1;
      return HttpResponse.json([]);
    }),
    http.post(`/api/orgs/${ORG_ID}/projects/:projectId/datasets`, async ({ request }) => {
      uploads.push({ body: await request.clone().text(), signal: request.signal });
      return (upload[Math.min(uploads.length - 1, upload.length - 1)] as Answer)(request);
    }),
  );
  const { router } = renderRoutes(`/orgs/${ORG_ID}/projects/${PROJECT.id}`, routes);
  return { router, uploads, listCalls: () => listCalls, projectCalls: () => projectCalls };
}

const file = (text: string, name = "tickets.jsonl") => new File([text], name);
const TICKETS = '{"q":"one"}\n{"q":"two"}\n';

async function openUpload() {
  await screen.findByText(/No datasets yet/);
  await userEvent.click(screen.getByRole("button", { name: "Upload dataset…" }));
  return screen.findByRole("dialog", { name: "Upload a dataset" });
}

async function pick(dialog: HTMLElement, chosen: File) {
  await userEvent.upload(within(dialog).getByLabelText("File"), chosen);
}

const uploadButton = (dialog: HTMLElement) =>
  within(dialog).getByRole("button", { name: "Upload" });

describe("uploading a dataset", () => {
  test("a JSONL file: a summary, the file's name, the items sent as JSON, the list reloaded", async () => {
    const { uploads, listCalls } = setup();
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    expect(await within(dialog).findByRole("status")).toHaveTextContent("2 items, fields: q");
    expect(within(dialog).getByLabelText("Name")).toHaveValue("tickets");

    await userEvent.click(uploadButton(dialog));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(uploads.map((upload) => upload.body)).toEqual([
      JSON.stringify({ name: "tickets", items: [{ q: "one" }, { q: "two" }] }),
    ]);
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("a problem in the file is shown before anything is sent", async () => {
    const { uploads } = setup();
    const dialog = await openUpload();
    await pick(dialog, file('[{"q": {"nested": 1}}]', "bad.json"));
    expect(await within(dialog).findByText(DATASET_REASON_MESSAGES.nested_value)).toBeVisible();
    expect(within(dialog).getByLabelText("File")).toHaveAttribute("aria-invalid", "true");
    await userEvent.click(uploadButton(dialog));
    await settle();
    expect(uploads).toEqual([]);
  });

  test("the body's size counts, not the file's: a small file with a big body is refused", async () => {
    const { uploads } = setup();
    const dialog = await openUpload();
    // Pretty spacing removed and Cyrillic kept: the file is under the 200-byte limit
    // in characters, but its body in UTF-8 bytes is not.
    const items = Array.from({ length: 7 }, () => ({ q: "ёжикёжикёжик" }));
    const text = items.map((item) => JSON.stringify(item)).join("\n");
    expect(text.length).toBeLessThan(200);
    expect(new TextEncoder().encode(text).length).toBeLessThan(400);
    await pick(dialog, file(text));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(await within(dialog).findByText(MESSAGES.payload_too_large)).toBeVisible();
    await settle();
    expect(uploads).toEqual([]);
  });

  test("a big file whose body fits is sent: the file's spacing does not count", async () => {
    const { uploads } = setup();
    const dialog = await openUpload();
    // 300 bytes of file (over the 200-byte body limit), a body of about 50.
    const text = `[${" ".repeat(300)}{"q":"one"},{"q":"two"}]`;
    expect(new TextEncoder().encode(text).length).toBeGreaterThan(200);
    expect(new TextEncoder().encode(text).length).toBeLessThan(400);
    await pick(dialog, file(text, "tickets.json"));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    await waitFor(() => {
      expect(uploads).toHaveLength(1);
    });
  });

  test("a file over twice the limit is refused without being read", async () => {
    setup();
    const dialog = await openUpload();
    const big = file("x".repeat(401), "big.json");
    const read = vi.spyOn(big, "text");
    await pick(dialog, big);
    expect(await within(dialog).findByText(DATASET_MESSAGES.file_too_large)).toBeVisible();
    expect(read).not.toHaveBeenCalled();
  });

  test("the server's reason is explained", async () => {
    setup({
      upload: [
        () =>
          HttpResponse.json(
            { error: { code: "invalid_dataset", reason: "invalid_unicode" } },
            { status: 422 },
          ),
      ],
    });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(await within(dialog).findByText(DATASET_REASON_MESSAGES.invalid_unicode)).toBeVisible();
  });

  test("a taken name is shown at the name field", async () => {
    setup({ upload: [status(409, "name_taken")] });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(await within(dialog).findByText(DATASET_MESSAGES.name_taken)).toBeVisible();
    expect(within(dialog).getByLabelText("Name")).toHaveAttribute("aria-invalid", "true");
  });

  test("the server is busy: a rough time to try again", async () => {
    setup({
      upload: [
        () =>
          HttpResponse.json(
            { error: { code: "uploads_busy" } },
            { status: 503, headers: { "Retry-After": "5" } },
          ),
      ],
    });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(
      await within(dialog).findByText(`${MESSAGES.uploads_busy} Try again in a few seconds.`),
    ).toBeVisible();
  });

  test("Stop upload aborts the request; the outcome is unknown, the list is asked again (Р-3-1)", async () => {
    const { uploads, listCalls } = setup({
      upload: [
        // Never answers on its own: only the abort ends it.
        (request) =>
          new Promise<Response>((_resolve, reject) => {
            request.signal.addEventListener("abort", () => {
              reject(new DOMException("aborted", "AbortError"));
            });
          }),
      ],
    });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    await waitFor(() => {
      expect(uploads).toHaveLength(1);
    });
    // Escape does nothing while it is on its way; only the explicit button stops it.
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("button", { name: "Stop upload" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(uploads[0]?.signal.aborted).toBe(true);
    expect(screen.getByText(DATASET_MESSAGES.unconfirmed)).toBeInTheDocument();
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("leaving the page while uploading stops the request (security review LOW-3)", async () => {
    const { uploads, router } = setup({
      upload: [
        (request) =>
          new Promise<Response>((_resolve, reject) => {
            request.signal.addEventListener("abort", () => {
              reject(new DOMException("aborted", "AbortError"));
            });
          }),
      ],
    });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    await waitFor(() => {
      expect(uploads).toHaveLength(1);
    });
    // The browser's back button, or any navigation the dialog does not see.
    server.use(http.get(`/api/orgs/${ORG_ID}/projects`, () => HttpResponse.json([])));
    await router.navigate(`/orgs/${ORG_ID}/projects`);
    await waitFor(() => {
      expect(uploads[0]?.signal.aborted).toBe(true);
    });
  });

  test("no answer: the same unknown outcome", async () => {
    const { listCalls } = setup({ upload: [() => HttpResponse.error()] });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(await screen.findByText(DATASET_MESSAGES.unconfirmed)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => {
      expect(listCalls()).toBe(2);
    });
  });

  test("the project was deleted meanwhile: the page asks again and shows not found", async () => {
    const { projectCalls } = setup({
      upload: [status(404, "not_found")],
      project: [() => HttpResponse.json(PROJECT), status(404, "not_found")],
    });
    const dialog = await openUpload();
    await pick(dialog, file(TICKETS));
    await within(dialog).findByRole("status");
    await userEvent.click(uploadButton(dialog));
    expect(await screen.findByText(MESSAGES.project_not_found)).toBeInTheDocument();
    expect(projectCalls()).toBe(2);
  });
});
