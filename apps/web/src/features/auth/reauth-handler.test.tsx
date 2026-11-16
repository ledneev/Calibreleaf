import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReauthenticationCancelled } from "api-client";
import { createQueryClient } from "@/shared/api/query-client";
import { ReauthDialog } from "./ReauthDialog";

// The dialog's handler, called directly: the wrapper calls it again while the dialog is open
// only after it gave up the first wait, which no screen can arrange on purpose.
const handlers = vi.hoisted(() => [] as (() => Promise<void>)[]);
vi.mock("api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("api-client")>();
  return {
    ...actual,
    setReauthenticationHandler: (handler: () => Promise<void>) => {
      handlers.push(handler);
      return actual.setReauthenticationHandler(handler);
    },
  };
});

function registeredHandler(): () => Promise<void> {
  const handler = handlers.at(-1);
  if (!handler) throw new Error("the dialog registered no handler");
  return handler;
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
