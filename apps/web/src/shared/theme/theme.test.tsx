import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/shared/ui/dropdown-menu";
// `?raw` gives the files as text. It has returned "" before (CSS, see vite.config.ts), so the
// first test checks that the script is not empty before the others rely on it.
import indexHtml from "../../../index.html?raw";
import initScript from "../../../public/theme-init.js?raw";
import { THEME_STORAGE_KEY, THEMES, readTheme, setTheme } from "./theme";
import { ThemeMenuItems } from "./ThemeSwitch";

/** Runs public/theme-init.js the way the browser does: a classic script in this document. */
function runInitScript(): void {
  const script = document.createElement("script");
  script.textContent = initScript;
  document.head.append(script);
  script.remove();
}

describe("public/theme-init.js", () => {
  test("is not empty and uses the same key and values as theme.ts", () => {
    expect(initScript.length).toBeGreaterThan(100);
    expect(initScript).toContain(`"${THEME_STORAGE_KEY}"`);
    for (const value of THEMES.filter((theme) => theme !== "system")) {
      expect(initScript).toContain(`"${value}"`);
    }
  });

  test.each(["light", "dark"])("applies a stored %s before React mounts", (theme) => {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
    runInitScript();
    expect(document.documentElement.dataset.theme).toBe(theme);
  });

  test.each([null, "system", "purple", ""])("stored %j sets no attribute", (stored) => {
    if (stored !== null) localStorage.setItem(THEME_STORAGE_KEY, stored);
    runInitScript();
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  test("blocked storage sets no attribute and throws nothing", () => {
    const getItem = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    try {
      runInitScript();
      expect(document.documentElement.dataset.theme).toBeUndefined();
    } finally {
      getItem.mockRestore();
    }
  });
});

describe("index.html loads it before the first paint", () => {
  const doc = new DOMParser().parseFromString(indexHtml, "text/html");
  const tags = [...doc.querySelectorAll('script[src="/theme-init.js"]')];

  test("once, in <head>, as a classic blocking script", () => {
    expect(tags).toHaveLength(1);
    const [tag] = tags;
    expect(tag?.parentElement?.tagName).toBe("HEAD");
    for (const attribute of ["async", "defer", "type", "nomodule"]) {
      expect(tag?.hasAttribute(attribute)).toBe(false);
    }
  });

  test("no stylesheet comes before it in the source", () => {
    // CSS is imported from main.tsx; `vite build` adds its <link> later, and
    // scripts/check-dist-head.mjs checks the order in dist/index.html.
    const head = [...doc.head.children];
    const index = head.findIndex((element) => element.getAttribute("src") === "/theme-init.js");
    const before = head.slice(0, index);
    expect(before.some((element) => element.matches('link[rel="stylesheet"], style'))).toBe(false);
  });
});

describe("theme.ts", () => {
  test("readTheme: stored values, anything else is system", () => {
    expect(readTheme()).toBe("system");
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    expect(readTheme()).toBe("dark");
    localStorage.setItem(THEME_STORAGE_KEY, "constructor");
    expect(readTheme()).toBe("system");
  });

  test("setTheme sets or removes the attribute and the stored value", () => {
    setTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    // System is CSS alone: no attribute, so color-scheme and light-dark() follow the OS.
    setTheme("system");
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
  });

  test("setTheme still applies the theme when storage is blocked", () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "QuotaExceededError");
    });
    try {
      setTheme("light");
      expect(document.documentElement.dataset.theme).toBe("light");
    } finally {
      setItem.mockRestore();
    }
  });
});

describe("ThemeMenuItems", () => {
  function Menu() {
    return (
      <DropdownMenu>
        <DropdownMenuTrigger>Account</DropdownMenuTrigger>
        <DropdownMenuContent>
          <ThemeMenuItems />
        </DropdownMenuContent>
      </DropdownMenu>
    );
  }

  test("shows the theme set before React mounted and switches it", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    runInitScript();
    const user = userEvent.setup();
    render(<Menu />);

    await user.click(screen.getByRole("button", { name: "Account" }));
    expect(screen.getByRole("menuitemradio", { name: "Dark" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await user.click(screen.getByRole("menuitemradio", { name: "Light" }));

    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    await user.click(screen.getByRole("button", { name: "Account" }));
    expect(screen.getByRole("menuitemradio", { name: "Light" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await user.click(screen.getByRole("menuitemradio", { name: "System" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });
});
