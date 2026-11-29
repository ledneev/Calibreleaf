import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fireEvent } from "@testing-library/react";
import { useState } from "react";
import { Checkbox } from "./checkbox";
import { Field } from "./field";
import { SegmentedControl } from "./segmented-control";
import { Slider } from "./slider";
import { Textarea } from "./textarea";

const PROMPTS = [
  { value: "all", label: "All" },
  { value: "v1", label: "v1" },
  { value: "v2", label: "v2" },
] as const;

function PromptFilter({ onChange }: { onChange: (v: string) => void }) {
  const [value, setValue] = useState<(typeof PROMPTS)[number]["value"]>("all");
  return (
    <SegmentedControl
      label="Prompt"
      options={PROMPTS}
      value={value}
      onValueChange={(v) => {
        setValue(v);
        onChange(v);
      }}
    />
  );
}

describe("SegmentedControl", () => {
  test("is a named radio group; clicking selects, clicking the selected option keeps it", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<PromptFilter onChange={onChange} />);
    expect(screen.getByRole("radiogroup", { name: "Prompt" })).toBeInTheDocument();

    const v2 = screen.getByRole("radio", { name: "v2" });
    await user.click(v2);
    expect(v2).toBeChecked();
    expect(onChange).toHaveBeenLastCalledWith("v2");

    onChange.mockClear();
    await user.click(v2);
    expect(v2).toBeChecked();
    expect(onChange).not.toHaveBeenCalled();
  });

  test("stretch: the group fills its container, the options share it", () => {
    render(
      <SegmentedControl
        stretch
        label="How to join"
        options={PROMPTS}
        value="all"
        onValueChange={() => undefined}
      />,
    );
    expect(screen.getByRole("radiogroup", { name: "How to join" })).toHaveClass("flex", "w-full");
    for (const radio of screen.getAllByRole("radio")) expect(radio).toHaveClass("flex-1");
  });

  test("arrow keys move between options", async () => {
    const user = userEvent.setup();
    render(<PromptFilter onChange={() => undefined} />);
    await user.tab();
    expect(screen.getByRole("radio", { name: "All" })).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: "v1" })).toHaveFocus();
  });
});

test("Slider has a label, a value text and reports numbers", () => {
  const onValueChange = vi.fn();
  render(
    <Slider
      label="Quality threshold"
      value={85}
      onValueChange={onValueChange}
      min={50}
      max={100}
      format={(v) => `${String(v)}%`}
    />,
  );
  const slider = screen.getByRole("slider", { name: "Quality threshold" });
  expect(slider).toHaveAttribute("aria-valuetext", "85%");
  expect(screen.getByRole("status")).toHaveTextContent("85%");
  fireEvent.change(slider, { target: { value: "90" } });
  expect(onValueChange).toHaveBeenCalledWith(90);
});

test("Checkbox toggles from its label", async () => {
  const user = userEvent.setup();
  render(<Checkbox label="Hide below threshold" />);
  const box = screen.getByRole("checkbox", { name: "Hide below threshold" });
  await user.click(screen.getByText("Hide below threshold"));
  expect(box).toBeChecked();
});

test("Textarea is labelled by its Field, keeps typed lines and shows an error", async () => {
  const newline = String.fromCharCode(10);
  render(
    <Field label="Prompt" error="Enter the prompt">
      {(c) => <Textarea {...c} />}
    </Field>,
  );
  const box = screen.getByRole("textbox", { name: "Prompt" });

  await userEvent.type(box, "a{Enter}b");

  expect(box).toHaveValue(`a${newline}b`);
  expect(box).toHaveAttribute("aria-invalid", "true");
  expect(box).toHaveAccessibleDescription("Enter the prompt");
});
