import { useState } from "react";
import { Alert, AlertTitle } from "@/shared/ui/alert";
import { Avatar } from "@/shared/ui/avatar";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";
import { Kbd } from "@/shared/ui/kbd";
import { Progress } from "@/shared/ui/progress";
import { QualityBar } from "@/shared/ui/quality-bar";
import { Skeleton } from "@/shared/ui/skeleton";
import { Spinner } from "@/shared/ui/spinner";
import {
  SortableHead,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  type SortDirection,
} from "@/shared/ui/table";
import { Example, Section } from "./Section";

export function DataElements() {
  return (
    <Section title="Data elements" note="A state always has a text label; color only supports it.">
      <Example label="Badges">
        <Badge variant="best">Best value</Badge>
        <Badge variant="pass">Pass</Badge>
        <Badge variant="below">Below threshold</Badge>
        <Badge variant="failed">Failed</Badge>
        <Badge>Queued</Badge>
      </Example>
      <Example label="Kbd, skeleton, spinner, avatar">
        <Kbd>Esc</Kbd>
        <Skeleton className="w-30" />
        <span className="inline-flex items-center gap-2 text-label">
          <Spinner />
          Validating rows…
        </span>
        <span className="inline-flex items-center gap-2 text-label">
          <Avatar email="sam.example@example.com" />
          sam.example@example.com
        </span>
      </Example>
      <Example label="Quality bar: passing and below the 85% threshold">
        <QualityBar value={88.4} threshold={85} />
        <QualityBar value={76.3} threshold={85} />
      </Example>
      <Example label="Progress">
        <Progress value={54} label="Run progress" className="w-60" />
      </Example>
    </Section>
  );
}

export function Alerts() {
  return (
    <Section title="Alerts">
      <div className="flex flex-col gap-3">
        <Alert>
          <span>
            <AlertTitle>3 rows skipped.</AlertTitle> The other rows will be used in runs.
          </span>
          <Button size="sm" variant="secondary">
            Download skipped rows
          </Button>
        </Alert>
        <Alert variant="destructive">
          <span>
            <AlertTitle>2 of 10 configurations failed.</AlertTitle> Best value and sorting exclude
            them.
          </span>
          <Button size="sm" variant="secondary">
            Retry failed
          </Button>
        </Alert>
      </div>
    </Section>
  );
}

export function Cards() {
  return (
    <Section title="Card">
      <Card className="flex max-w-120 flex-col gap-3 p-6">
        <h3 className="font-heading text-headline">Create your first project</h3>
        <p className="text-muted-foreground">
          A project holds one dataset, your quality criteria, and the runs that compare models and
          prompts against them.
        </p>
        <div>
          <Button>Create project</Button>
        </div>
      </Card>
    </Section>
  );
}

type Row = { model: string; prompt: string; q: number; cost: number; p50: number };

const ROWS: Row[] = [
  { model: "model-a", prompt: "v2", q: 94.2, cost: 5.1, p50: 2.4 },
  { model: "model-b", prompt: "v2", q: 89.6, cost: 0.92, p50: 1.6 },
  { model: "model-c", prompt: "v2", q: 88.4, cost: 0.42, p50: 1.1 },
  { model: "model-d", prompt: "v1", q: 76.3, cost: 0.18, p50: 0.8 },
];
const THRESHOLD = 85;
type Key = "model" | "q" | "cost" | "p50";

export function Tables() {
  const [sort, setSort] = useState<{ key: Key; dir: SortDirection }>({
    key: "q",
    dir: "descending",
  });
  const passing = ROWS.filter((r) => r.q >= THRESHOLD);
  const best = passing.reduce<Row | undefined>(
    (b, r) => (!b || r.cost < b.cost ? r : b),
    undefined,
  );
  const rows = [...ROWS].sort((a, b) => {
    const k = sort.key;
    const order = k === "model" ? a.model.localeCompare(b.model) : a[k] - b[k];
    return sort.dir === "ascending" ? order : -order;
  });
  const head = (key: Key, label: string) => (
    <SortableHead
      sort={sort.key === key ? sort.dir : undefined}
      onSort={() => {
        setSort((s) => ({
          key,
          dir: s.key === key && s.dir === "descending" ? "ascending" : "descending",
        }));
      }}
    >
      {label}
    </SortableHead>
  );
  return (
    <Section
      title="Table"
      note="Sortable headers set aria-sort. The best-value row is the cheapest one that passes."
    >
      <Table>
        <TableHeader>
          <TableRow>
            {head("model", "Model")}
            <TableHead>Prompt</TableHead>
            {head("q", "Quality")}
            <TableHead>Result</TableHead>
            {head("cost", "Cost / 1k rows")}
            {head("p50", "p50")}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.model} best={r === best}>
              <TableCell>
                <span className="flex items-center gap-2">
                  {r.model}
                  {r === best && <Badge variant="best">Best value</Badge>}
                </span>
              </TableCell>
              <TableCell>{r.prompt}</TableCell>
              <TableCell>
                <QualityBar value={r.q} threshold={THRESHOLD} />
              </TableCell>
              <TableCell>
                <Badge variant={r.q >= THRESHOLD ? "pass" : "below"}>
                  {r.q >= THRESHOLD ? "Pass" : "Below"}
                </Badge>
              </TableCell>
              <TableCell className="text-right font-data">${r.cost.toFixed(2)}</TableCell>
              <TableCell className="text-right font-data">{r.p50.toFixed(1)} s</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}
