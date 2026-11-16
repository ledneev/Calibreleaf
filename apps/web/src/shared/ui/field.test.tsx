import { render, screen } from "@testing-library/react";
import { Field } from "./field";
import { Input } from "./input";

test("the label names the control and the hint describes it", () => {
  render(
    <Field label="Password" hint="At least 12 characters">
      {(c) => <Input type="password" {...c} />}
    </Field>,
  );
  const input = screen.getByLabelText("Password");
  expect(input).toHaveAccessibleDescription("At least 12 characters");
  expect(input).not.toHaveAttribute("aria-invalid");
});

test("an error replaces the hint, marks the control invalid and is announced", () => {
  render(
    <Field label="E-mail" hint="Work e-mail" error="Enter a full e-mail address">
      {(c) => <Input type="email" {...c} />}
    </Field>,
  );
  const input = screen.getByLabelText("E-mail");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveAccessibleDescription("Enter a full e-mail address");
  expect(screen.getByRole("alert")).toHaveTextContent("Enter a full e-mail address");
  expect(screen.queryByText("Work e-mail")).toBeNull();
});

test("without hint or error there is no description", () => {
  render(<Field label="Name">{(c) => <Input {...c} />}</Field>);
  expect(screen.getByLabelText("Name")).not.toHaveAttribute("aria-describedby");
});

test("labelAside sits next to the label without becoming part of its name", () => {
  render(
    <Field label="Password" labelAside={<a href="/reset">Forgot password?</a>}>
      {(c) => <Input type="password" {...c} />}
    </Field>,
  );
  expect(screen.getByLabelText("Password")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Forgot password?" })).toBeInTheDocument();
});
