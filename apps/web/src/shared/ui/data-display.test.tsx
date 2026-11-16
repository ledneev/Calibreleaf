import { render, screen } from "@testing-library/react";
import { Alert } from "./alert";
import { Avatar } from "./avatar";
import { Badge } from "./badge";
import { Progress } from "./progress";
import { QualityBar } from "./quality-bar";
import { Skeleton } from "./skeleton";
import { Spinner } from "./spinner";

test.each([
  ["best", "bg-highlight"],
  ["pass", "border-border"],
  ["below", "border-dashed"],
  ["failed", "bg-destructive-subtle"],
] as const)("badge %s keeps its text label", (variant, cls) => {
  render(<Badge variant={variant}>{variant}</Badge>);
  expect(screen.getByText(variant)).toHaveClass(cls);
});

test("progress exposes its value and name and clamps out-of-range values", () => {
  const { rerender } = render(<Progress value={53.6} label="Parsing" />);
  const bar = screen.getByRole("progressbar", { name: "Parsing" });
  expect(bar).toHaveAttribute("aria-valuenow", "54");
  rerender(<Progress value={140} label="Parsing" />);
  expect(bar).toHaveAttribute("aria-valuenow", "100");
});

test("quality bar states the result in text, not only in color", () => {
  const { rerender } = render(<QualityBar value={88.4} threshold={85} />);
  expect(
    screen.getByRole("img", { name: "Quality 88.4%, threshold 85.0%, passes" }),
  ).toBeInTheDocument();
  expect(screen.getByText("88.4%")).toBeInTheDocument();
  rerender(<QualityBar value={76.3} threshold={85} />);
  expect(
    screen.getByRole("img", { name: "Quality 76.3%, threshold 85.0%, below threshold" }),
  ).toBeInTheDocument();
});

test("decorative pieces are hidden from assistive tech", () => {
  const { container } = render(
    <>
      <Skeleton />
      <Spinner />
      <Avatar email="maya.chen@example.com" />
    </>,
  );
  const hidden = container.querySelectorAll('[aria-hidden="true"]');
  expect(hidden).toHaveLength(3);
  expect(screen.getByText("MC")).toHaveAttribute("aria-hidden", "true");
});

test("a destructive alert interrupts, an info alert waits", () => {
  render(
    <>
      <Alert variant="destructive">Couldn’t delete the project.</Alert>
      <Alert>3 rows skipped.</Alert>
    </>,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("Couldn’t delete the project.");
  expect(screen.getByRole("status")).toHaveTextContent("3 rows skipped.");
});
