import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";
import type { ExperimentOut, PromptVersionPage, SessionOut } from "api-client";

/**
 * Stage 1 from end to end (step е8, decision Р12): the owner signs in and invites a guest, the
 * guest accepts with a new account, the owner creates a project and uploads a dataset. Then no
 * screen scrolls sideways on a 375 px phone (mobile design 3a). Locators by role and label only.
 */

function env(name: string): string {
  const value = process.env[name];
  if (value === undefined) throw new Error(`${name} is set by e2e/global-setup.ts`);
  return value;
}

const PHONE = { width: 375, height: 740 };
const DESKTOP = { width: 1280, height: 800 };
const REPO_ROOT = fileURLToPath(new URL("../../..", import.meta.url));
const ROWS = [
  { question: "How do I reset my password?", answer: "Use the link on the sign-in page." },
  { question: "Can I export my data?", answer: "Yes, from the account page." },
  { question: "Is there a free plan?", answer: "No." },
];

async function signIn(page: Page, email: string, password: string) {
  await page.goto("/sign-in");
  await page.getByLabel("E-mail").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

async function startWorker(delay: number) {
  const child = spawn(
    "uv",
    ["run", "--locked", "--package", "benchpress-worker", "benchpress-worker"],
    {
      cwd: REPO_ROOT,
      detached: process.platform !== "win32",
      stdio: "ignore",
      env: {
        ...process.env,
        BENCHPRESS_ENVIRONMENT: "dev",
        BENCHPRESS_RUN_FAKE_DELAY_SECONDS: String(delay),
        BENCHPRESS_RUN_JOB_LEASE_SECONDS: "6",
        BENCHPRESS_RUN_JOB_HEARTBEAT_SECONDS: "2",
      },
    },
  );
  await once(child, "spawn");
  const exited = once(child, "exit");
  const pid = child.pid;
  if (pid === undefined) throw new Error("Worker did not start");
  return async () => {
    if (child.exitCode === null && child.signalCode === null) {
      if (process.platform === "win32") {
        const result = spawnSync("taskkill.exe", ["/PID", String(pid), "/T", "/F"], {
          stdio: "ignore",
        });
        if (result.status !== 0) throw new Error("Could not stop the worker process tree");
      } else {
        process.kill(-pid, "SIGKILL");
      }
    }
    await exited;
  };
}

async function launchRun(page: Page, datasetUrl: string, name: string) {
  await page.goto(datasetUrl);
  const form = page.getByRole("form", { name: "Run a prompt" });
  await form.getByLabel("Name").fill(name);
  await form.getByLabel("Prompt", { exact: true }).fill("{{question}}");
  await form.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function stopRun(page: Page) {
  await page.getByRole("button", { name: "Stop run…" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Stop run" }).click();
}

/** The page's own width fits the screen: `clientWidth` leaves out a vertical scrollbar. */
async function expectNoSidewaysScroll(page: Page, what: string) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollWidth, `${what} scrolls sideways at ${String(clientWidth)} px`).toBeLessThanOrEqual(
    clientWidth,
  );
}

test("prompt inputs: two rows, saved literals and long headers", async ({ page }, info) => {
  test.setTimeout(120_000);
  const project = "Input checks " + env("E2E_RUN");
  await signIn(page, env("E2E_OWNER_EMAIL"), env("E2E_OWNER_PASSWORD"));
  await page.getByRole("button", { name: "New project…" }).click();
  const create = page.getByRole("dialog", { name: "New project" });
  await create.getByLabel("Name").fill(project);
  await create.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("link", { name: "Open " + project, exact: true }).click();

  const screenshot = async (name: string) => {
    await page.screenshot({ path: info.outputPath(name + ".png"), fullPage: true });
  };
  const upload = page.getByRole("dialog", { name: "Upload a dataset" });
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const form = page.getByRole("form", { name: "Run a prompt" });
  const prompt = form.getByLabel("Prompt", { exact: true });
  const run = button("Run");
  const buttonForVersion = (version: number) =>
    page.getByRole("button", {
      name: new RegExp("View rows for fake / fake · Colors v" + String(version) + " · "),
    });
  const source = ["Red", "Blue"];
  const valid = "a".repeat(64);
  const invalid = "b".repeat(65);
  await expect(button("Upload dataset…")).toBeVisible();
  const projectUrl = page.url();
  const widths = [320, 360, 390, 768, 1440];
  const sizes = async (target: "upload" | "draft", both: boolean) => {
    for (const width of widths) {
      await page.setViewportSize({ width, height: width < 400 ? 740 : 900 });
      for (const colorScheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme });
        await expectNoSidewaysScroll(page, target);
        if (target === "upload") {
          const fits = await upload.evaluate((el) => {
            const box = el.getBoundingClientRect();
            return el.scrollWidth <= el.clientWidth && box.left >= 0 && box.right <= innerWidth;
          });
          expect(fits, "Upload width " + String(width)).toBe(true);
        }
        if (both && (target !== "upload" || width === 320)) {
          await screenshot(target + "-" + String(width) + "-" + colorScheme);
        }
      }
    }
  };
  for (const [i, extra] of [[valid], [invalid], [valid, invalid]].entries()) {
    await button("Upload dataset…").click();
    const rows = source.map((value) => ({
      "user question": value,
      user_question: value,
      "right answer": "echo: " + value,
      ...Object.fromEntries(extra.map((key) => [key, value])),
    }));
    await upload.getByLabel("File").setInputFiles({
      name: "fields" + String(i) + ".json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(rows)),
    });
    await expect(upload.getByRole("status")).toContainText(extra.join(", "));
    const both = extra.length === 2;
    await sizes("upload", both);
    const name = both ? "Fields" : "Length " + String(i + 64);
    await upload.getByLabel("Name").fill(name);
    await upload.getByRole("button", { name: "Upload" }).click();
    await expect(upload).toBeHidden();
    await page.getByRole("link", { name: "Open " + name, exact: true }).click();
    await expect(prompt).toBeVisible();
    const hint = await prompt.evaluate(
      (el) => document.getElementById(el.getAttribute("aria-describedby") ?? "")?.textContent ?? "",
    );
    expect(hint.includes("{{user_question}}")).toBe(true);
    expect(hint.includes("{{" + valid + "}}")).toBe(extra.includes(valid));
    expect(hint.includes("{{user question}}"), "unsupported suggestion").toBe(false);
    expect(hint.includes("{{" + invalid + "}}"), "65 character suggestion").toBe(false);
    await prompt.fill("{{user question}}");
    await button("Add check").click();
    await form.getByLabel("Expected column").selectOption("right answer");
    await sizes("draft", both);
    if (!both) await page.goto(projectUrl);
  }

  const datasetUrl = page.url();
  const consent = form.getByRole("checkbox", { name: /I intend to send double braces as text/ });
  let saves = 0;
  let launches = 0;
  let opens = 0;
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && path.endsWith("/experiments")) launches++;
    if (request.method() === "POST" && path.endsWith("/prompts")) saves++;
    if (request.method() === "GET" && /\/prompt-versions\/[^/]+$/.test(path)) opens++;
  });
  await form.getByLabel("Max output tokens").press("Enter");
  await expect(consent).toBeFocused();
  await page.screenshot({ path: info.outputPath("draft-enter.png") });
  expect({ saves, launches }).toEqual({ saves: 0, launches: 0 });

  // Keep the two newest versions on page one. The ninth entry makes page two real.
  const { csrf_token } = (await (await page.request.get("/api/auth/session")).json()) as SessionOut;
  for (let i = 0; i < 7; i++) {
    const saved = await page.request.post("/api" + new URL(projectUrl).pathname + "/prompts", {
      headers: { origin: new URL(projectUrl).origin, "x-csrf-token": csrf_token },
      data: { name: "Older " + String(i), user_template: "Constant" },
    });
    expect(saved.status()).toBe(201);
  }
  const stop = await startWorker(0);
  try {
    await form.getByLabel("Name").fill("Colors");
    await prompt.fill("{{user_question}}");
    await button("Save prompt").click();
    await expect(button("Save v2")).toBeVisible();
    await run.click();
    const results = page.getByRole("table", { name: "Rows" });
    await expect(results.getByText("Checks passed", { exact: true })).toHaveCount(2);
    for (const color of source) {
      await expect(results.getByText("echo: " + color, { exact: true })).toBeVisible();
    }
    await screenshot("two-passed");
    expect(launches).toBe(1);

    await page.goto(datasetUrl);
    await page.getByRole("button", { name: /Open Colors · v1/ }).click();
    await expect(prompt).toHaveValue("{{user_question}}");
    await prompt.fill("{{user_question}} {{customer-id}}");
    const listed = page.waitForResponse((response) =>
      new URL(response.url()).pathname.endsWith("/prompt-versions"),
    );
    await button("Save v2").click();
    await expect(button("Save v3")).toBeVisible();
    await expect(consent).not.toBeChecked();
    const { items } = (await (await listed).json()) as PromptVersionPage;
    const pair = items.slice(0, 2);
    expect(pair).toMatchObject([
      { version: 2, variables: ["user_question"], has_literal_open_braces: true },
      { version: 1, variables: ["user_question"], has_literal_open_braces: false },
    ]);
    expect(pair.every((v) => !("user_template" in v) && !("system" in v))).toBe(true);
    await page.reload();
    const v1 = page.getByRole("checkbox", { name: /Colors · v1/ });
    const v2 = page.getByRole("checkbox", { name: /Colors · v2/ });
    await v2.check();
    await v1.check();
    await button("Older versions").click();
    await expect(button("Newer versions")).toBeEnabled();
    await expect(v1).toBeChecked();
    await expect(v2).toBeChecked();
    await expect(prompt).toHaveValue("");
    await expect(consent).toHaveAccessibleDescription(
      /Colors · v2 .*Uses user_question.*double braces.*Colors · v1 .*Uses user_question/,
    );
    await page.emulateMedia({ colorScheme: "light" });
    await screenshot("mixed-desktop");
    await page.setViewportSize({ width: 320, height: 740 });
    await page.emulateMedia({ colorScheme: "dark" });
    await screenshot("mixed");
    await run.press("Enter");
    await expect(consent).toBeFocused();
    await expect(consent).toBeInViewport({ ratio: 1 });
    const edges = await consent.evaluate((el) => ({
      top: el.getBoundingClientRect().top,
      header: document.querySelector("header")?.getBoundingClientRect().bottom ?? 0,
    }));
    expect(edges.top).toBeGreaterThan(edges.header);
    await page.screenshot({ path: info.outputPath("mixed-focus.png") });
    expect(opens).toBe(1);
    expect(launches).toBe(1);
    await page.keyboard.press("Space");
    await page.keyboard.press("Tab");
    await expect(run).toBeFocused();
    const started = page.waitForRequest(
      (req) => req.method() === "POST" && req.url().endsWith("/experiments"),
    );
    await page.keyboard.press("Enter");
    const submitted = (await started).postDataJSON() as { prompt_version_ids: string[] };
    expect(submitted.prompt_version_ids).toEqual(pair.map((v) => v.id));
    // The initially displayed configuration is independent of request order.
    await buttonForVersion(1).click();
    for (const color of source) {
      await expect(results.getByText("echo: " + color, { exact: true })).toBeVisible();
    }
    await buttonForVersion(2).click();
    await expect(results.getByText("Succeeded", { exact: true })).toHaveCount(2);
    await expect(results.getByText(/\{\{customer-id\}\}/)).toHaveCount(2);
    expect(launches).toBe(2);
    await screenshot("intentional");

    // Simulate an older server for list responses only. Explicit Open still reads real text.
    const listing = "**/prompt-versions?*";
    await page.route(listing, async (route) => {
      // eslint-disable-next-line no-restricted-syntax -- Forward the real request and omit one metadata field.
      const response = await route.fetch();
      const pageData = (await response.json()) as {
        items: { has_literal_open_braces?: boolean }[];
      };
      for (const row of pageData.items) delete row.has_literal_open_braces;
      await route.fulfill({ response, json: pageData });
    });
    await page.goto(datasetUrl);
    await v2.check();
    await expect(run).toBeDisabled();
    await expect(consent).toHaveCount(0);
    await form.getByLabel("Name").press("Enter");
    await expect(form.getByText(/Use Open in Saved versions/)).toBeVisible();
    await screenshot("unverified");
    expect({ opens, launches }).toEqual({ opens: 1, launches: 2 });
    await page.getByRole("button", { name: /Open Colors · v2/ }).click();
    await expect(consent).toBeVisible();
    await expect(consent).not.toBeChecked();
    expect({ opens, launches }).toEqual({ opens: 2, launches: 2 });
    await page.unroute(listing);

    // Drop the reply after a successful quick save and launch. The lookup finds the same run.
    await page.goto(datasetUrl);
    await prompt.fill("Constant");
    await form.getByLabel(/System message/).fill("{{static text}}");
    await expect(consent).toHaveCount(0);
    let committed = "";
    await page.route(
      "**/experiments",
      async (route) => {
        if (route.request().method() !== "POST") return route.continue();
        // eslint-disable-next-line no-restricted-syntax -- Commit the launch, then lose the acknowledgement.
        const response = await route.fetch();
        expect(response.status()).toBe(201);
        committed = ((await response.json()) as ExperimentOut).id;
        await route.abort();
      },
      { times: 1 },
    );
    await run.click();
    await expect(results.getByText("Succeeded", { exact: true })).toHaveCount(2);
    expect(committed).not.toBe("");
    expect(new URL(page.url()).pathname.endsWith("/experiments/" + committed)).toBe(true);
    expect({ saves, launches }).toEqual({ saves: 2, launches: 3 });
    await screenshot("constant-recovered");
  } finally {
    await stop();
  }
});

test("stage 1: invitation, project and dataset; nothing scrolls sideways on a phone", async ({
  browser,
}) => {
  test.setTimeout(120_000);
  const run = env("E2E_RUN");
  const ownerEmail = env("E2E_OWNER_EMAIL");
  const ownerPassword = env("E2E_OWNER_PASSWORD");
  const guestEmail = `guest-${run}@example.com`;
  const guestPassword = `guest-${run}-${ownerPassword.slice(0, 8)}`;
  const projectName = `Support answers ${run}`;
  const datasetName = `Tickets ${run}`;

  const owner = await (await browser.newContext({ viewport: DESKTOP })).newPage();
  let link = "";
  let completedRun: ExperimentOut | undefined;

  await test.step("the owner signs in and lands in the organization", async () => {
    await signIn(owner, ownerEmail, ownerPassword);
    await expect(owner.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
  });

  await test.step("the owner invites a guest and gets the link once", async () => {
    await owner
      .getByRole("navigation", { name: "Main" })
      .getByRole("link", { name: "Members" })
      .click();
    await owner.getByRole("button", { name: "Invite…" }).click();
    const dialog = owner.getByRole("dialog", { name: "Invite to the organization" });
    await dialog.getByLabel("E-mail").fill(guestEmail);
    await dialog.getByRole("button", { name: "Create invitation" }).click();
    const field = dialog.getByLabel("Invitation link");
    await expect(field).toHaveValue(/#token=/);
    link = await field.inputValue();
    // The API builds the link from its allowed origin: it must be this app's.
    expect(new URL(link).origin).toBe(new URL(owner.url()).origin);
    await dialog.getByRole("button", { name: "Done" }).click();
    await expect(
      owner.getByRole("button", { name: `Revoke the invitation for ${guestEmail}` }),
    ).toBeVisible();
  });

  await test.step("the guest accepts with a new account and sees the organization", async () => {
    const guest = await (await browser.newContext({ viewport: DESKTOP })).newPage();
    await guest.goto(link);
    await expect(guest.getByRole("heading", { name: /^Join / })).toBeVisible();
    await guest.getByRole("radio", { name: "Set a password" }).click();
    await guest.getByLabel("E-mail").fill(guestEmail);
    await guest.getByLabel("Password").fill(guestPassword);
    await guest.getByRole("button", { name: "Create account and join" }).click();
    await expect(guest.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
    await guest.context().close();
  });

  await test.step("the owner creates a project and uploads a dataset", async () => {
    await owner
      .getByRole("navigation", { name: "Main" })
      .getByRole("link", { name: "Projects" })
      .click();
    await owner.getByRole("button", { name: "New project…" }).click();
    const create = owner.getByRole("dialog", { name: "New project" });
    await create.getByLabel("Name").fill(projectName);
    await create.getByRole("button", { name: "Create project" }).click();
    await owner.getByRole("link", { name: "Open " + projectName, exact: true }).click();
    await expect(owner.getByRole("heading", { name: projectName, level: 1 })).toBeVisible();

    await owner.getByRole("button", { name: "Upload dataset…" }).click();
    const upload = owner.getByRole("dialog", { name: "Upload a dataset" });
    // `.jsonl`: one JSON object per line (a `.json` name is parsed as one JSON value).
    await upload.getByLabel("File").setInputFiles({
      name: "rows.jsonl",
      mimeType: "application/x-ndjson",
      buffer: Buffer.from(ROWS.map((row) => JSON.stringify(row)).join("\n")),
    });
    await upload.getByLabel("Name").fill(datasetName);
    await upload.getByRole("button", { name: "Upload" }).click();
    await expect(upload).toBeHidden();

    const row = owner.getByRole("row").filter({ hasText: datasetName });
    await expect(row.getByRole("cell", { name: "3", exact: true }).first()).toBeVisible();
    await row.getByRole("link", { name: "Open " + datasetName, exact: true }).click();
    await expect(owner.getByRole("heading", { name: datasetName, level: 1 })).toBeVisible();
    for (const { question } of ROWS) {
      await expect(owner.getByRole("cell", { name: question, exact: true })).toBeVisible();
    }
  });

  const datasetUrl = owner.url();

  await test.step("on a 375 px phone no screen scrolls sideways", async () => {
    const projectUrl = datasetUrl.replace(/\/datasets\/[^/]+$/, "");
    const orgUrl = projectUrl.replace(/\/projects\/[^/]+$/, "");
    await owner.setViewportSize(PHONE);

    // Each page is measured once its own content is there, not while it still says Loading.
    const pages: [string, string, () => Promise<void>][] = [
      [
        `${orgUrl}/projects`,
        "Projects",
        () => expect(owner.getByRole("link", { name: projectName, exact: true })).toBeVisible(),
      ],
      [
        `${orgUrl}/members`,
        "Members",
        () =>
          expect(owner.getByRole("button", { name: `Actions for ${guestEmail}` })).toBeVisible(),
      ],
      [
        projectUrl,
        "the project",
        () => expect(owner.getByRole("link", { name: datasetName, exact: true })).toBeVisible(),
      ],
      [
        datasetUrl,
        "the dataset",
        () =>
          expect(
            owner.getByRole("cell", { name: ROWS[0]?.question ?? "", exact: true }),
          ).toBeVisible(),
      ],
      [
        "/account",
        "Account",
        () => expect(owner.getByRole("heading", { name: "Sessions" })).toBeVisible(),
      ],
    ];
    for (const [url, what, loaded] of pages) {
      await owner.goto(url);
      await loaded();
      await expectNoSidewaysScroll(owner, what);
    }

    // Below lg the navigation is in a sheet behind the menu button.
    await owner.goto(`${orgUrl}/projects`);
    await owner.getByRole("button", { name: "Open navigation" }).click();
    const sheet = owner.getByRole("dialog", { name: "Navigation" });
    await sheet.getByRole("link", { name: "Members" }).click();
    await expect(sheet).toBeHidden();
    await expect(owner.getByRole("heading", { name: "Members", level: 1 })).toBeVisible();

    const visitor = await (await browser.newContext({ viewport: PHONE })).newPage();
    await visitor.goto("/sign-in");
    await expect(visitor.getByRole("button", { name: "Sign in" })).toBeVisible();
    await expectNoSidewaysScroll(visitor, "Sign in");
    await visitor.context().close();
  });

  await test.step("stop a queued run before any worker starts", async () => {
    await launchRun(owner, datasetUrl, "Stop while queued");
    await expect(owner.getByText("Queued", { exact: true })).toBeVisible();
    await stopRun(owner);
    await expect(owner.getByText("Cancelled before it started: no row was run.")).toBeVisible();
  });

  await test.step("the worker completes a run and the result survives a reload", async () => {
    const kill = await startWorker(0);
    try {
      await launchRun(owner, datasetUrl, "Completed run");
      await expect(owner.getByText("Completed", { exact: true })).toBeVisible({ timeout: 20_000 });
      const answer = owner.getByText(`echo: ${ROWS[0]?.question ?? ""}`, { exact: true });
      await expect(answer).toBeVisible();
      await owner.reload();
      await expect(owner.getByText("Completed", { exact: true })).toBeVisible();
      await expect(answer).toBeVisible();
      completedRun = (await (
        await owner.request.get("/api" + new URL(owner.url()).pathname)
      ).json()) as ExperimentOut;
    } finally {
      await kill();
    }
  });

  await test.step("stop an in-flight run and recover a different run after a worker is killed", async () => {
    const rows = owner.getByRole("table", { name: "Rows" });
    const kill = await startWorker(10);
    try {
      await launchRun(owner, datasetUrl, "Stop while running");
      await expect(rows.getByText("Running", { exact: true })).toBeVisible({ timeout: 20_000 });
      await stopRun(owner);
      await expect(rows.getByText("Succeeded", { exact: true })).toHaveCount(1, {
        timeout: 15_000,
      });
      await expect(rows.getByText("Cancelled", { exact: true })).toHaveCount(2);
      await expect(owner.getByRole("status").filter({ hasText: /^Cancelled$/ })).toBeVisible();

      await launchRun(owner, datasetUrl, "Recover after crash");
      await expect(rows.getByText("Running", { exact: true })).toBeVisible();
    } finally {
      await kill();
    }
    const killReplacement = await startWorker(0);
    try {
      await expect(owner.getByText("Completed with errors", { exact: true })).toBeVisible({
        timeout: 20_000,
      });
      await expect(rows.getByText("Unknown", { exact: true })).toHaveCount(1);
      await expect(rows.getByText("Succeeded", { exact: true })).toHaveCount(2);
    } finally {
      await killReplacement();
    }
  });

  await test.step("find completed and queued experiments again through project history", async () => {
    const projectUrl = datasetUrl.split("/datasets/")[0] ?? "";
    await owner.goto(projectUrl);
    await owner
      .getByRole("navigation", { name: "Project sections" })
      .getByRole("link", { name: "Experiments" })
      .click();
    const nameSearch = owner.getByRole("searchbox", { name: "Search by name" });
    await nameSearch.fill("Completed run");
    await nameSearch.press("Enter");
    await expect(nameSearch).toBeFocused();
    const found = owner.getByRole("link", { name: "Completed run", exact: true });
    await expect(found).toBeVisible();
    await owner.reload();
    await found.focus();
    await owner.keyboard.press("Enter");
    await expect(owner.getByRole("heading", { name: "Completed run", level: 1 })).toBeVisible();
    await expect(
      owner.getByText(`echo: ${ROWS[0]?.question ?? ""}`, { exact: true }),
    ).toBeVisible();
    await owner.getByRole("link", { name: "Back to experiments" }).click();
    await expect(owner.getByRole("searchbox", { name: "Search by name" })).toHaveValue(
      "Completed run",
    );

    if (!completedRun) throw new Error("Missing smoke run fixture");
    const { csrf_token } = (await (
      await owner.request.get("/api/auth/session")
    ).json()) as SessionOut;
    for (let i = 0; i < 26; i++) {
      const queued = await owner.request.post(
        "/api" + new URL(projectUrl).pathname + "/experiments",
        {
          headers: { origin: new URL(owner.url()).origin, "x-csrf-token": csrf_token },
          data: {
            id: crypto.randomUUID(),
            name: `History queued ${String(i).padStart(2, "0")}`,
            dataset_id: completedRun.dataset_id,
            prompt_version_id: completedRun.cell?.prompt_version_id,
            provider: "fake",
            model: "fake",
            max_output_tokens: 32,
          },
        },
      );
      expect(queued.status()).toBe(201);
    }

    await owner.goto(datasetUrl);
    await owner.getByRole("link", { name: "View experiments" }).click();
    await expect(owner).toHaveURL(/\?dataset_id=/);
    await owner.getByRole("combobox", { name: "Status", exact: true }).selectOption("queued");
    const next = owner.getByRole("button", { name: "Next page" });
    await expect(next).toBeEnabled();
    await next.click();
    const older = owner.getByRole("link", { name: "History queued 00", exact: true });
    await expect(older).toBeVisible();
    const savedPage = owner.url();
    expect(savedPage).toContain("after=");
    expect(savedPage).toContain("status=queued");
    expect(savedPage).toContain("dataset_id=");
    await older.click();
    await expect(owner.getByRole("heading", { name: "History queued 00" })).toBeVisible();
    await owner.getByRole("link", { name: "Back to experiments" }).click();
    await expect(owner).toHaveURL(savedPage);
    await owner.reload();
    await expect(older).toBeVisible();
  });

  await owner.context().close();
});
