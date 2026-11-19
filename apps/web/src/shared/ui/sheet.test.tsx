import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Button } from "./button";
import { Sheet, SheetContent, SheetTrigger } from "./sheet";

function Example() {
  return (
    <>
      <button type="button">Outside</button>
      <Sheet>
        <SheetTrigger asChild>
          <Button>Open navigation</Button>
        </SheetTrigger>
        <SheetContent title="Navigation">
          <a href="#projects">Projects</a>
        </SheetContent>
      </Sheet>
    </>
  );
}

describe("Sheet", () => {
  test("a dialog named by its title, without a description", async () => {
    render(<Example />);
    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const sheet = await screen.findByRole("dialog", { name: "Navigation" });
    expect(sheet).not.toHaveAttribute("aria-describedby");
  });

  test("focus stays inside; Escape closes and focus returns to the trigger", async () => {
    render(<Example />);
    const trigger = screen.getByRole("button", { name: "Open navigation" });
    await userEvent.click(trigger);
    await screen.findByRole("dialog", { name: "Navigation" });
    for (let i = 0; i < 4; i += 1) {
      await userEvent.tab();
      expect(screen.getByRole("button", { name: "Outside", hidden: true })).not.toHaveFocus();
    }
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(trigger).toHaveFocus();
  });

  test("the × button closes it", async () => {
    render(<Example />);
    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    await userEvent.click(await screen.findByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});
