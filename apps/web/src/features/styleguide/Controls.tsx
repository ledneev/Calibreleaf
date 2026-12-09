import { useState } from "react";
import { Button } from "@/shared/ui/button";
import { Checkbox } from "@/shared/ui/checkbox";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Textarea } from "@/shared/ui/textarea";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Select } from "@/shared/ui/select";
import { Slider } from "@/shared/ui/slider";
import { Example, Section } from "./Section";

export function Buttons() {
  return (
    <Section title="Buttons" note="Olive for the primary action, rust only for destructive ones.">
      <Example label="Variants">
        <Button>Primary</Button>
        <Button variant="secondary">Secondary</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="destructive">Delete</Button>
      </Example>
      <Example label="States">
        <Button disabled>Disabled</Button>
        <Button busy>Saving…</Button>
        <Button variant="destructive" busy>
          Deleting…
        </Button>
        <Button variant="secondary" disabled>
          Disabled secondary
        </Button>
      </Example>
      <Example label="Small and as a link">
        <Button size="sm" variant="secondary">
          Download skipped rows
        </Button>
        <Button asChild variant="secondary">
          <a href="#buttons">Link styled as a button</a>
        </Button>
      </Example>
    </Section>
  );
}

// Built with a code, not an escape typed in the source (a newline in a JSX attribute).
const SAMPLE_PROMPT = ["Answer briefly.", "Q: {{question}}"].join(String.fromCharCode(10));

export function Inputs() {
  return (
    <Section
      title="Inputs"
      note="Field wires the label, hint and error to the control. Errors say what to do."
    >
      <div className="grid grid-cols-3 gap-3">
        <Field label="Default" hint="Use your work e-mail.">
          {(c) => <Input type="email" placeholder="name@company.com" {...c} />}
        </Field>
        <Field label="Error" error="Enter a full e-mail address">
          {(c) => <Input type="email" defaultValue="name@" {...c} />}
        </Field>
        <Field label="Disabled">{(c) => <Input disabled defaultValue="Read only" {...c} />}</Field>
        <Field
          label="Password"
          labelAside={
            <a href="#inputs" className="text-label text-primary-text hover:underline">
              Forgot password?
            </a>
          }
        >
          {(c) => <Input type="password" autoComplete="current-password" {...c} />}
        </Field>
        <Field label="Textarea" hint="Multi-line text, for example a prompt.">
          {(c) => <Textarea defaultValue={SAMPLE_PROMPT} {...c} />}
        </Field>
        <Field label="Textarea error" error="Enter the prompt">
          {(c) => <Textarea {...c} />}
        </Field>
        <Field label="Textarea disabled">
          {(c) => <Textarea disabled defaultValue="Read only" {...c} />}
        </Field>
      </div>
    </Section>
  );
}

const PROMPTS = [
  { value: "all", label: "All" },
  { value: "v1", label: "v1" },
  { value: "v2", label: "v2" },
] as const;

export function FormControls() {
  const [prompt, setPrompt] = useState<(typeof PROMPTS)[number]["value"]>("all");
  const [threshold, setThreshold] = useState(85);
  const [hide, setHide] = useState(false);
  return (
    <Section title="Selection controls">
      <Field label="Model" className="max-w-80">
        {(props) => (
          <Select {...props} defaultValue="fake">
            <option value="fake">Fake</option>
            <option value="groq">Groq</option>
          </Select>
        )}
      </Field>
      <div className="flex flex-wrap items-center gap-6">
        <SegmentedControl
          label="Prompt"
          options={PROMPTS}
          value={prompt}
          onValueChange={setPrompt}
        />
        <Slider
          label="Quality threshold"
          value={threshold}
          onValueChange={setThreshold}
          min={50}
          max={100}
          format={(v) => `${String(v)}%`}
        />
        <SegmentedControl
          stretch
          label="Prompt, stretched"
          options={PROMPTS}
          value={prompt}
          onValueChange={setPrompt}
          className="max-w-80"
        />
        <Checkbox
          label="Hide below threshold"
          checked={hide}
          onChange={(e) => {
            setHide(e.target.checked);
          }}
        />
      </div>
    </Section>
  );
}
