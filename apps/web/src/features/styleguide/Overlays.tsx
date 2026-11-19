import { useState } from "react";
import { Alert, AlertTitle } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
  AlertDialogTrigger,
} from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogTrigger,
} from "@/shared/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Sheet, SheetContent, SheetTrigger } from "@/shared/ui/sheet";
import { Example, Section } from "./Section";

const STATES = [
  { value: "default", label: "Default" },
  { value: "busy", label: "Busy" },
  { value: "error", label: "Error" },
] as const;
type State = (typeof STATES)[number]["value"];

function StatePicker({ value, onChange }: { value: State; onChange: (s: State) => void }) {
  return (
    <SegmentedControl
      label="Dialog state"
      options={STATES}
      value={value}
      onValueChange={onChange}
    />
  );
}

export function Menus() {
  const [choice, setChoice] = useState("system");
  return (
    <Section title="Menu">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="secondary" className="self-start">
            Actions ▾
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuItem>Duplicate run</DropdownMenuItem>
          <DropdownMenuItem>Export CSV</DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem destructive>Delete project…</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="secondary" className="self-start">
            With a choice ▾
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuItem>Account</DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>Theme</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={choice} onValueChange={setChoice}>
            <DropdownMenuRadioItem value="system">System</DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="light">Light</DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="dark">Dark</DropdownMenuRadioItem>
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </Section>
  );
}

export function Dialogs() {
  const [reauth, setReauth] = useState<State>("default");
  const [destroy, setDestroy] = useState<State>("default");
  const [confirm, setConfirm] = useState("");
  const slug = "example-project";
  return (
    <Section
      title="Dialogs"
      note="Pick a state, then open the dialog. Re-authentication is opened by the fetch wrapper, not by screens."
    >
      <Example label="Re-authentication">
        <StatePicker value={reauth} onChange={setReauth} />
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="secondary">Open re-authentication</Button>
          </DialogTrigger>
          <DialogContent
            title="Confirm your password"
            description="This action needs your password again. Enter it to continue."
          >
            <p className="text-label text-muted-foreground">
              Signed in as <span className="text-foreground">sam.example@example.com</span>
            </p>
            <Field
              label="Password"
              error={reauth === "error" ? "Incorrect password. Try again." : undefined}
            >
              {(c) => (
                <Input
                  type="password"
                  autoComplete="current-password"
                  disabled={reauth === "busy"}
                  {...c}
                />
              )}
            </Field>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="secondary">Cancel</Button>
              </DialogClose>
              <Button busy={reauth === "busy"}>
                {reauth === "busy" ? "Confirming…" : "Confirm"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </Example>
      <Example label="Destructive confirmation">
        <StatePicker value={destroy} onChange={setDestroy} />
        <AlertDialog
          onOpenChange={(open) => {
            if (!open) setConfirm("");
          }}
        >
          <AlertDialogTrigger asChild>
            <Button variant="destructive">Delete project</Button>
          </AlertDialogTrigger>
          <AlertDialogContent
            title="Delete “Example project”?"
            description="This permanently deletes the project, its dataset, its runs and all results. Members lose access immediately. This can’t be undone."
          >
            {destroy === "error" && (
              <Alert variant="destructive">
                <span>
                  <AlertTitle>Couldn’t delete the project.</AlertTitle> A run is still in progress.
                  Cancel it, then try again.
                </span>
              </Alert>
            )}
            <Field
              label={
                <>
                  Type <code className="font-data">{slug}</code> to confirm
                </>
              }
            >
              {(c) => (
                <Input
                  autoComplete="off"
                  spellCheck={false}
                  value={confirm}
                  disabled={destroy === "busy"}
                  onChange={(e) => {
                    setConfirm(e.target.value);
                  }}
                  {...c}
                />
              )}
            </Field>
            <AlertDialogFooter>
              <AlertDialogCancel />
              <AlertDialogDestructive busy={destroy === "busy"} disabled={confirm !== slug}>
                {destroy === "busy" ? "Deleting…" : "Delete project"}
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </Example>
    </Section>
  );
}

export function Sheets() {
  return (
    <Section
      title="Sheet"
      note="The navigation below lg opens in a sheet from the left. Escape, × or a tap beside it closes it; focus returns to the trigger."
    >
      <Sheet>
        <SheetTrigger asChild>
          <Button variant="secondary" className="self-start">
            Open sheet
          </Button>
        </SheetTrigger>
        <SheetContent title="Example sheet">
          <p className="text-label text-muted-foreground">
            320 px wide, never wider than the screen minus 56 px.
          </p>
          <Button variant="ghost" className="justify-start">
            A control inside
          </Button>
        </SheetContent>
      </Sheet>
    </Section>
  );
}
