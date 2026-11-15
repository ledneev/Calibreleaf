import { cn } from "./cn";

test("a font size and a text color are both kept", () => {
  expect(cn("text-label", "text-foreground")).toBe("text-label text-foreground");
});

test("a later font size or color overrides an earlier one", () => {
  expect(cn("text-label", "text-body")).toBe("text-body");
  expect(cn("text-foreground", "text-muted-foreground")).toBe("text-muted-foreground");
  expect(cn("rounded-sm", "rounded-md")).toBe("rounded-md");
});

test.each([false, undefined, null, ""])("a falsy value (%s) is skipped", (value) => {
  expect(cn("a", value)).toBe("a");
});
