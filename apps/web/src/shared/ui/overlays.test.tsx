import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
  AlertDialogTrigger,
} from "./alert-dialog";
import { Button } from "./button";
import { Dialog, DialogContent, DialogFooter, DialogTrigger } from "./dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "./dropdown-menu";

function ReauthDialog() {
  return (
    <>
      <button type="button">Outside</button>
      <Dialog>
        <DialogTrigger asChild>
          <Button>Rotate key</Button>
        </DialogTrigger>
        <DialogContent title="Confirm your password" description="Enter your password to continue.">
          <input aria-label="Password" type="password" />
          <DialogFooter>
            <Button variant="secondary">Cancel</Button>
            <Button>Confirm</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

describe("Dialog", () => {
  test("is named and described, traps focus and returns it on Escape", async () => {
    const user = userEvent.setup();
    render(<ReauthDialog />);
    const trigger = screen.getByRole("button", { name: "Rotate key" });
    await user.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Confirm your password" });
    expect(dialog).toHaveAccessibleDescription("Enter your password to continue.");
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    // Tab cycles inside: password, Cancel, Confirm, Close, then back to the start.
    for (let i = 0; i < 6; i++) {
      await user.tab();
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
    }

    // The rest of the page is hidden from assistive tech, and focus moved outside
    // programmatically is pulled back (Tab alone would also loop in a non-modal dialog).
    expect(screen.queryByRole("button", { name: "Outside" })).toBeNull();
    screen.getByText("Outside").focus();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  test("the × button closes it", async () => {
    const user = userEvent.setup();
    render(<ReauthDialog />);
    await user.click(screen.getByRole("button", { name: "Rotate key" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

function DeleteDialog({ onDelete }: { onDelete: () => void }) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="destructive">Delete project</Button>
      </AlertDialogTrigger>
      <AlertDialogContent title="Delete “Support triage”?" description="This can’t be undone.">
        <AlertDialogFooter>
          <AlertDialogCancel />
          <AlertDialogDestructive onClick={onDelete}>Delete project</AlertDialogDestructive>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

describe("AlertDialog", () => {
  test("starts on Cancel, closes on Escape and returns focus", async () => {
    const user = userEvent.setup();
    render(<DeleteDialog onDelete={() => undefined} />);
    const trigger = screen.getByRole("button", { name: "Delete project" });
    await user.click(trigger);

    const dialog = screen.getByRole("alertdialog", { name: "Delete “Support triage”?" });
    expect(dialog).toHaveAccessibleDescription("This can’t be undone.");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  test("the destructive action does not close the dialog by itself", async () => {
    const user = userEvent.setup();
    const onDelete = vi.fn();
    render(<DeleteDialog onDelete={onDelete} />);
    await user.click(screen.getByRole("button", { name: "Delete project" }));
    const dialog = screen.getByRole("alertdialog");
    await user.click(
      screen.getAllByRole("button", { name: "Delete project" }).at(-1) as HTMLElement,
    );
    expect(onDelete).toHaveBeenCalledOnce();
    expect(dialog).toBeInTheDocument();
  });
});

function RunMenu() {
  const [picked, setPicked] = useState("");
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="secondary">Actions</Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem
            onSelect={() => {
              setPicked("duplicate");
            }}
          >
            Duplicate run
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={() => {
              setPicked("export");
            }}
          >
            Export CSV
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            destructive
            onSelect={() => {
              setPicked("delete");
            }}
          >
            Delete project…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <p>picked: {picked}</p>
    </>
  );
}

describe("DropdownMenu", () => {
  test("opens from the keyboard, moves with arrows and selects with Enter", async () => {
    const user = userEvent.setup();
    render(<RunMenu />);
    const trigger = screen.getByRole("button", { name: "Actions" });
    trigger.focus();
    await user.keyboard("{Enter}");

    expect(screen.getByRole("menu")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Duplicate run" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Export CSV" })).toHaveFocus();
    await user.keyboard("{Enter}");

    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByText("picked: export")).toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  test("Escape closes the menu and returns focus", async () => {
    const user = userEvent.setup();
    render(<RunMenu />);
    const trigger = screen.getByRole("button", { name: "Actions" });
    await user.click(trigger);
    expect(screen.getByRole("menuitem", { name: "Delete project…" })).toHaveClass(
      "text-destructive",
    );
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });
});
