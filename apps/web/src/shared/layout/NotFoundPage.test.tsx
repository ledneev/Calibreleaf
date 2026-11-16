import { render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { MESSAGES } from "@/shared/api/errors";
import { NotFoundPage } from "./NotFoundPage";

function renderAt(element: React.ReactNode) {
  const router = createMemoryRouter([{ path: "*", element }], { initialEntries: ["/x"] });
  render(<RouterProvider router={router} />);
}

test.each([
  [undefined, MESSAGES.page_not_found],
  ["organization" as const, MESSAGES.organization_not_found],
])("kind %j: heading, the text from the error module and a way back", (kind, text) => {
  renderAt(<NotFoundPage kind={kind} />);
  expect(screen.getByRole("heading", { level: 1, name: "Not found" })).toBeInTheDocument();
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go to your organizations" })).toHaveAttribute(
    "href",
    "/",
  );
  // The shell owns <main>.
  expect(screen.queryByRole("main")).toBeNull();
});
