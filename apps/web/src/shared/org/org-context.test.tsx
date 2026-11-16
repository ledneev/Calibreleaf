import { render, screen } from "@testing-library/react";
import { OrgContext, useOrg } from "./org-context";

function Role() {
  const org = useOrg();
  return (
    <p>
      {org.name}: {org.role}
    </p>
  );
}

test("useOrg reads the organization the guard provides", () => {
  render(
    <OrgContext value={{ id: "0b9e4a6c-1d2f-4e3a-9b8c-7d6e5f4a3b2c", name: "Acme", role: "admin" }}>
      <Role />
    </OrgContext>,
  );
  expect(screen.getByText("Acme: admin")).toBeInTheDocument();
});

test("useOrg outside the guard is a programming error, not a guess", () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  expect(() => render(<Role />)).toThrow("useOrg() outside the organization guard");
  vi.restoreAllMocks();
});
