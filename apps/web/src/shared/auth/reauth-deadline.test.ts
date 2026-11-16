import { clearReauthWindow, needsReauthSoon, recordReauthWindow } from "./reauth-deadline";

test("nothing known: ask", () => {
  expect(needsReauthSoon(0)).toBe(true);
});

test("the deadline is 30 seconds before the server's window closes", () => {
  recordReauthWindow(600, 1_000);
  expect(needsReauthSoon(1_000 + 569_999)).toBe(false);
  expect(needsReauthSoon(1_000 + 570_000)).toBe(true);
});

test("a window shorter than the margin, or closed, needs the password now", () => {
  recordReauthWindow(10, 1_000);
  expect(needsReauthSoon(1_000)).toBe(true);
  recordReauthWindow(0, 1_000);
  expect(needsReauthSoon(1_000)).toBe(true);
});

test("uses performance.now(), not the wall clock", () => {
  const now = vi.spyOn(performance, "now").mockReturnValue(5_000);
  vi.spyOn(Date, "now").mockReturnValue(0);
  recordReauthWindow(600);
  expect(needsReauthSoon()).toBe(false);
  now.mockReturnValue(5_000 + 570_000);
  expect(needsReauthSoon()).toBe(true);
  vi.restoreAllMocks();
});

test("clear forgets the window", () => {
  recordReauthWindow(600, 0);
  clearReauthWindow();
  expect(needsReauthSoon(0)).toBe(true);
});
