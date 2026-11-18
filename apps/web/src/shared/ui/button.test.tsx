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

test("busy: aria-busy and aria-disabled, the variant colors, no click, focus kept", () => {
  const onClick = vi.fn();
  const { rerender } = render(<Button onClick={onClick}>Save</Button>);
  const button = screen.getByRole("button", { name: "Save" });
  button.focus();
  rerender(
    <Button busy onClick={onClick}>
      Save
    </Button>,
  );
  // Not the disabled attribute: a disabled button drops focus (fact check 2 of PR-2b-2, 2c).
  expect(button).not.toBeDisabled();
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute("aria-busy", "true");
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).toHaveClass("bg-primary");
  expect(button).not.toHaveClass("disabled:bg-muted");
  fireEvent.click(button);
  expect(onClick).not.toHaveBeenCalled();
});

test("a busy submit button does not submit its form", () => {
  const onSubmit = vi.fn((event: React.SyntheticEvent) => {
    event.preventDefault();
  });
  render(
    <form onSubmit={onSubmit}>
      <Button type="submit" busy>
        Save
      </Button>
    </form>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(onSubmit).not.toHaveBeenCalled();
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

test("the types forbid busy on asChild, which would ignore it", () => {
  render(
    // @ts-expect-error busy has no effect on asChild: the child renders, nothing is swallowed.
    <Button asChild busy>
      <a href="/x">Go</a>
    </Button>,
  );
  expect(screen.getByRole("link", { name: "Go" })).toBeInTheDocument();
});
