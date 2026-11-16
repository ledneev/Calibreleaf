import { fireEvent, render, screen } from "@testing-library/react";
import { Button } from "./button";

test("defaults to a primary type=button", () => {
  render(<Button>Save</Button>);
  const button = screen.getByRole("button", { name: "Save" });
  expect(button).toHaveAttribute("type", "button");
  expect(button).toHaveClass("bg-primary", "text-primary-foreground");
});

test.each([
  ["secondary", "border-input"],
  ["ghost", "bg-transparent"],
  ["destructive", "bg-destructive"],
] as const)("variant %s", (variant, cls) => {
  render(<Button variant={variant}>Go</Button>);
  expect(screen.getByRole("button")).toHaveClass(cls);
});

test("busy disables the button, sets aria-busy and keeps the variant colors", () => {
  const onClick = vi.fn();
  render(
    <Button busy onClick={onClick}>
      Saving…
    </Button>,
  );
  const button = screen.getByRole("button", { name: "Saving…" });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute("aria-busy", "true");
  expect(button).toHaveClass("bg-primary");
  expect(button).not.toHaveClass("disabled:bg-muted");
  fireEvent.click(button);
  expect(onClick).not.toHaveBeenCalled();
});

test("disabled uses the inert colors and no aria-busy", () => {
  render(<Button disabled>Delete</Button>);
  const button = screen.getByRole("button");
  expect(button).toBeDisabled();
  expect(button).not.toHaveAttribute("aria-busy");
  expect(button).toHaveClass("disabled:bg-muted");
});

test("asChild renders the child element with button styles", () => {
  render(
    <Button asChild variant="secondary">
      <a href="/guide">CSV guide</a>
    </Button>,
  );
  const link = screen.getByRole("link", { name: "CSV guide" });
  expect(link).toHaveClass("border-input");
  expect(screen.queryByRole("button")).toBeNull();
});
