import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { routes } from "@/router";
import { THEME_STORAGE_KEY } from "@/shared/theme/theme";
import { COVERED_UI } from "./coverage";
import { StyleguidePage } from "./StyleguidePage";

const uiFiles = Object.keys(import.meta.glob("/src/shared/ui/*.tsx"))
  .filter((path) => !path.endsWith(".test.tsx"))
  .map((path) => path.replace("/src/shared/ui/", "").replace(".tsx", ""))
  .sort();

test("every shared/ui component has a styleguide entry", () => {
  expect([...COVERED_UI].sort()).toEqual(uiFiles);
});

test("the route renders the styleguide in development", async () => {
  const router = createMemoryRouter(routes, { initialEntries: ["/dev/styleguide"] });
  render(<RouterProvider router={router} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Styleguide" })).toBeInTheDocument();
});

test("it shows every section and every contrast pair passes", () => {
  render(<StyleguidePage />);
  for (const name of [
    "Color tokens",
    "Contrast",
    "Type scale",
    "Buttons",
    "Inputs",
    "Table",
    "Dialogs",
  ]) {
    expect(screen.getByRole("heading", { level: 2, name })).toBeInTheDocument();
  }
  const contrast = screen.getByRole("region", { name: "Contrast" });
  expect(within(contrast).queryByText("Fail")).toBeNull();
  expect(within(contrast).getAllByText("Pass").length).toBeGreaterThan(60);
});

test("the theme switch sets data-theme, stores the choice and keeps it after leaving", async () => {
  const user = userEvent.setup();
  const { unmount } = render(<StyleguidePage />);
  const themes = screen.getByRole("radiogroup", { name: "Theme" });
  await user.click(within(themes).getByRole("radio", { name: "Dark" }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  await user.click(within(themes).getByRole("radio", { name: "System" }));
  expect(document.documentElement.dataset.theme).toBeUndefined();
  await user.click(within(themes).getByRole("radio", { name: "Light" }));
  unmount();
  // Same choice as the account menu: leaving the page must not drop it (plan review L8).
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
});

test("the delete button stays disabled until the slug is typed", async () => {
  const user = userEvent.setup();
  render(<StyleguidePage />);
  await user.click(screen.getByRole("button", { name: "Delete project" }));
  const dialog = screen.getByRole("alertdialog");
  const remove = within(dialog).getByRole("button", { name: "Delete project" });
  expect(remove).toBeDisabled();
  await user.type(within(dialog).getByLabelText(/to confirm/), "example-project");
  expect(remove).toBeEnabled();
});
