import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { getReauthenticateUrl, ReauthenticationCancelled } from "api-client";
import { http, HttpResponse } from "msw/http";
import { createQueryClient } from "@/shared/api/query-client";
import { server } from "@/test/msw-server";
import { ReauthDialog } from "./ReauthDialog";

// The dialog's handler, called directly: the wrapper calls it again while the dialog is open
// only after it gave up the first wait, which no screen can arrange on purpose.
const handlers = vi.hoisted(() => [] as ((signal: AbortSignal) => Promise<void>)[]);
vi.mock("api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("api-client")>();
  return {
    ...actual,
    setReauthenticationHandler: (handler: (signal: AbortSignal) => Promise<void>) => {
      handlers.push(handler);
      return actual.setReauthenticationHandler(handler);
    },
  };
});

/** The dialog's handler, called the way the wrapper calls it: with a signal nobody aborts. */
function registeredHandler(): () => Promise<void> {
  const handler = handlers.at(-1);
  if (!handler) throw new Error("the dialog registered no handler");
  return () => handler(new AbortController().signal);
}

/** "resolved", "rejected: <name>" or "pending" once pending work has had time to run. */
async function stateOf(promise: Promise<void>): Promise<string> {
  const settled = promise.then(
    () => "resolved",
    (error: unknown) => `rejected: ${error instanceof Error ? error.name : "?"}`,
  );
  const pending = new Promise<string>((resolve) =>
    setTimeout(() => {
      resolve("pending");
    }, 50),
  );
  return Promise.race([settled, pending]);
}

function renderDialog() {
  handlers.length = 0;
  render(
    <QueryClientProvider client={createQueryClient()}>
      <button type="button">Before</button>
      <ReauthDialog />
    </QueryClientProvider>,
  );
}

test("a second call while open ends the first wait; none is left pending", async () => {
  renderDialog();
  const handler = registeredHandler();
  let first: Promise<void> = Promise.resolve();
  let second: Promise<void> = Promise.resolve();
  act(() => {
    first = handler();
  });
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  act(() => {
    second = handler();
  });

  expect(await stateOf(first)).toBe(`rejected: ${new ReauthenticationCancelled().name}`);
  expect(await stateOf(second)).toBe("pending");
  expect(screen.getByRole("dialog")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(await stateOf(second)).toBe(`rejected: ${new ReauthenticationCancelled().name}`);
});

test("after a second call, focus still returns to what was focused before the first", async () => {
  renderDialog();
  const before = screen.getByRole("button", { name: "Before" });
  before.focus();
  const handler = registeredHandler();
  act(() => {
    void handler().catch(() => undefined);
  });
  await screen.findByRole("dialog");
  // Focus is inside the dialog now; a second call must not remember that.
  act(() => {
    void handler().catch(() => undefined);
  });
  await userEvent.keyboard("{Escape}");
  await waitFor(() => {
    expect(before).toHaveFocus();
  });
});

test("a late confirm for a wait the wrapper gave up does not confirm the next one (F4)", async () => {
  // The password is sent for wait 1; while that request runs the wrapper gives wait 1 up (its
  // signal aborts) and opens wait 2. The late success belongs to wait 1 only.
  let release: () => void = () => undefined;
  const answered = new Promise<void>((resolve) => {
    release = resolve;
  });
  server.use(
    http.post(getReauthenticateUrl(), async () => {
      await answered;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  renderDialog();
  const handler = handlers.at(-1);
  if (!handler) throw new Error("the dialog registered no handler");
  const first = new AbortController();
  let wait1: Promise<void> = Promise.resolve();
  act(() => {
    wait1 = handler(first.signal);
  });
  await userEvent.type(await screen.findByLabelText("Password"), "pw");
  await userEvent.click(screen.getByRole("button", { name: "Confirm" }));

  let wait2: Promise<void> = Promise.resolve();
  act(() => {
    first.abort(new ReauthenticationCancelled());
    wait2 = handler(new AbortController().signal);
  });
  expect(await stateOf(wait1)).toBe(`rejected: ${new ReauthenticationCancelled().name}`);
  expect(await screen.findByRole("dialog")).toBeInTheDocument();

  await act(async () => {
    release();
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  expect(await stateOf(wait2)).toBe("pending");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});
