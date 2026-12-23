import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Browser, type Page, type TestInfo } from "@playwright/test";
import createFixtureOwner from "./global-setup";
import { RULES, units, verifyEvaluation, verifyJobs, verifyTrade } from "./evaluation-oracle";
import type {
  EstimateOut,
  PromptOut,
  ExperimentOut,
  CreatedInvitationOut,
  CreateExperimentBody,
  PoolSet,
  PoolUpdated,
  ResultsPage,
  SessionOut,
  Summary,
} from "api-client";

function env(name: string) {
  const value = process.env[name];
  if (!value) throw new Error("Missing browser fixture setting " + name);
  return value;
}

function control(name: string, value = "") {
  const file = join(env("FINANCE_E2E_DIR"), name);
  writeFileSync(file + ".next", value);
  renameSync(file + ".next", file);
}

function calls(caseName: string) {
  const path = join(env("FINANCE_E2E_DIR"), "completion-events.txt");
  return existsSync(path)
    ? readFileSync(path, "utf8")
        .split(/\r?\n/)
        .filter((line) => line === caseName).length
    : 0;
}

async function session(page: Page): Promise<SessionOut> {
  const result = await page.request.get("/api/auth/session");
  expect(result.ok()).toBe(true);
  return (await result.json()) as SessionOut;
}

async function unsafe(page: Page, path: string, method: "POST" | "PUT" | "PATCH", data: unknown) {
  const current = await session(page);
  const options = {
    data,
    headers: {
      origin: new URL(page.url()).origin,
      "x-csrf-token": current.csrf_token,
    },
  };
  if (method === "PUT") return page.request.put(path, options);
  if (method === "PATCH") return page.request.patch(path, options);
  return page.request.post(path, options);
}

async function budget(page: Page, org: string): Promise<Summary> {
  const result = await page.request.get("/api/orgs/" + org + "/budget");
  expect(result.ok()).toBe(true);
  return (await result.json()) as Summary;
}

async function signIn(page: Page, email: string, password: string) {
  await page.goto("/sign-in");
  await page.getByLabel("E-mail").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
}

async function invite(
  browser: Browser,
  owner: Page,
  org: string,
  password: string,
  role: "admin" | "member",
  suffix: string,
) {
  const reauth = await unsafe(owner, "/api/auth/reauthenticate", "POST", { password });
  expect(reauth.status()).toBe(204);
  const email = "finance-" + suffix + "-" + env("E2E_RUN") + "@example.com";
  const created = await unsafe(owner, "/api/orgs/" + org + "/invitations", "POST", { email });
  expect(created.status()).toBe(201);
  const invitation = (await created.json()) as CreatedInvitationOut;
  const page = await (await browser.newContext()).newPage();
  await page.goto(invitation.link);
  await page.getByRole("radio", { name: "Set a password" }).click();
  await page.getByLabel("E-mail").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account and join" }).click();
  await expect(page.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
  if (role === "admin") {
    const member = (await session(page)).user.id;
    expect((await unsafe(owner, "/api/auth/reauthenticate", "POST", { password })).status()).toBe(
      204,
    );
    const changed = await unsafe(owner, "/api/orgs/" + org + "/members/" + member, "PATCH", {
      role,
    });
    expect(changed.status()).toBe(204);
  }
  expect((await session(page)).organizations.find((entry) => entry.id === org)?.role).toBe(role);
  return page;
}

async function reauthIfNeeded(page: Page, password: string, outcome: string) {
  const confirmation = page.getByRole("dialog", { name: "Confirm your password" });
  await expect(confirmation.or(page.getByText(outcome, { exact: true }))).toBeVisible();
  if (await confirmation.isVisible()) {
    await confirmation.getByLabel("Password").fill(password);
    await confirmation.getByRole("button", { name: "Confirm", exact: true }).click();
  }
  await expect(page.getByText(outcome, { exact: true })).toBeVisible();
}

async function savePool(page: Page, amount: string, password: string) {
  await page.getByRole("button", { name: "Change budget pool" }).click();
  await page.getByLabel("Total pool in USD").fill(amount);
  await page.getByRole("button", { name: "Save budget" }).click();
  await reauthIfNeeded(page, password, "Budget pool saved.");
}

async function estimate(page: Page, dataset: string, caseName: string, template = "{{question}}") {
  await page.goto(dataset);
  await page.getByRole("checkbox", { name: "groq / synthetic-model" }).check();
  await page
    .getByLabel("Name", { exact: true })
    .first()
    .fill("Offline " + caseName);
  await page.getByLabel("Prompt", { exact: true }).fill(caseName + " " + template);
  await page.getByLabel("Max output tokens").fill("16");
  await page.getByRole("button", { name: "Get estimate" }).click();
  await expect(page.getByText("Estimated reserve", { exact: true })).toBeVisible();
}

async function launch(page: Page) {
  await page.getByRole("button", { name: "Run experiment" }).click();
  await expect(page).toHaveURL(/\/experiments\/[a-f0-9-]+$/);
}

async function screenshotMatrix(page: Page, label: string, info: TestInfo) {
  for (const width of [1440, 1920, 2560, 1024, 1023, 768, 375, 320]) {
    await page.setViewportSize({ width, height: 900 });
    for (const theme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: theme });
      const layout = await page.locator("main").evaluate((main) => ({
        right: Math.round(main.getBoundingClientRect().right),
        viewport: innerWidth,
        scroll: document.documentElement.scrollWidth,
      }));
      expect(layout.right, label + ": main reaches the viewport edge").toBe(layout.viewport);
      expect(layout.scroll, label + ": page fits without horizontal scrolling").toBeLessThanOrEqual(
        layout.viewport,
      );
      if ([1440, 1920, 2560, 375, 320].includes(width)) {
        await page.screenshot({
          path: info.outputPath(label + "-" + String(width) + "-" + theme + ".png"),
          fullPage: true,
        });
      }
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
}

test("internal budget, priced launch, settlement and reload through FastAPI and the worker", async ({
  browser,
}, info) => {
  test.setTimeout(180_000);
  const password = env("E2E_OWNER_PASSWORD");
  const owner = await (
    await browser.newContext({ viewport: { width: 1440, height: 900 } })
  ).newPage();
  await signIn(owner, env("E2E_OWNER_EMAIL"), password);
  const org = (await session(owner)).organizations[0]?.id;
  if (!org) throw new Error("No dedicated E2E organization");
  const pageRoot = "/orgs/" + org;
  const apiRoot = "/api" + pageRoot;
  const admin = await invite(browser, owner, org, password, "admin", "admin");
  const member = await invite(browser, owner, org, password, "member", "member");
  const other = await invite(browser, owner, org, password, "member", "other");
  const browserErrors: string[] = [];
  for (const page of [owner, admin, member, other])
    page.on("pageerror", (error) => browserErrors.push(error.name));

  await test.step("catalog starts off; owner registers a synthetic key", async () => {
    expect(await (await owner.request.get("/api/models")).json()).toEqual([
      expect.objectContaining({ provider: "fake" }),
    ]);
    await owner.goto(pageRoot + "/provider-keys");
    await owner.getByRole("button", { name: "Add Groq key" }).click();
    await owner.getByLabel("Groq API key").fill("offline-only-financial-browser-key");
    await owner.getByRole("button", { name: "Save key" }).click();
    await reauthIfNeeded(owner, password, "Groq API key saved.");
    const keys = (await (await owner.request.get(apiRoot + "/provider-keys")).json()) as {
      id: string;
      revision: number;
    }[];
    expect(keys).toHaveLength(1);
    const key = keys[0];
    if (!key) throw new Error("No test key registered");
    control("admission.json", JSON.stringify([org, key.id, key.revision]));
    await expect
      .poll(async () => (await (await owner.request.get("/api/models")).json()) as unknown)
      .toEqual(
        expect.arrayContaining([
          expect.objectContaining({ provider: "groq", model: "synthetic-model" }),
        ]),
      );
  });

  await test.step("reauth owner, set as admin, member can only read", async () => {
    await owner.goto(pageRoot + "/budget");
    await expect
      .poll(async () => (await session(owner)).reauthentication_remaining_seconds, {
        timeout: 12_000,
      })
      .toBe(0);
    await owner.getByRole("button", { name: "Change budget pool" }).click();
    await owner.getByLabel("Total pool in USD").fill("1");
    await owner.getByRole("button", { name: "Save budget" }).click();
    const confirm = owner.getByRole("dialog", { name: "Confirm your password" });
    await expect(confirm.getByLabel("Password")).toBeFocused();
    await confirm.getByRole("button", { name: "Cancel" }).click();
    await expect(owner.getByRole("button", { name: "Save budget" })).toBeFocused();
    expect((await budget(owner, org)).pool_revision).toBe(0);
    await owner.getByRole("button", { name: "Save budget" }).click();
    await reauthIfNeeded(owner, password, "Budget pool saved.");
    await admin.goto(pageRoot + "/budget");
    await savePool(admin, "1", password);
    await member.goto(pageRoot + "/budget");
    await expect(member.getByRole("heading", { name: "Organization budget" })).toBeVisible();
    await expect(member.getByRole("button", { name: "Change budget pool" })).toHaveCount(0);
    const denied = await unsafe(member, apiRoot + "/budget", "PUT", {
      operation_id: crypto.randomUUID(),
      amount_usd: "2",
    });
    expect(denied.status()).toBe(403);
    await screenshotMatrix(owner, "budget", info);
  });

  await test.step("a new login in a second tab cannot replay a held write under the new cookie", async () => {
    const before = await budget(owner, org);
    const newTab = await owner.context().newPage();
    let writes = 0;
    const intercept = "**" + apiRoot + "/budget";
    await owner.route(intercept, async (route) => {
      if (route.request().method() !== "PUT") return route.continue();
      writes += 1;
      if (writes !== 1) return route.continue();
      // An already-signed-in tab routes away from the sign-in page. Use its real login API.
      const login = await newTab.request.post("/api/auth/login", {
        headers: { origin: new URL(owner.url()).origin },
        data: { email: env("E2E_OWNER_EMAIL"), password },
      });
      expect(login.status()).toBe(200);
      const cookie = (await owner.context().cookies(owner.url()))
        .map(({ name, value }) => name + "=" + value)
        .join("; ");
      // eslint-disable-next-line no-restricted-syntax -- Delay delivery and keep the original CSRF header.
      const response = await route.fetch({ headers: { ...route.request().headers(), cookie } });
      expect(response.status()).toBe(403);
      expect(await response.json()).toMatchObject({ error: { code: "csrf_invalid" } });
      await route.fulfill({ response });
    });
    await owner.getByRole("button", { name: "Change budget pool" }).click();
    await owner.getByLabel("Total pool in USD").fill("3");
    await owner.getByRole("button", { name: "Save budget" }).click();
    await expect(owner.getByRole("dialog", { name: "Change budget pool" })).toHaveCount(0);
    expect(writes).toBe(1);
    expect(await budget(owner, org)).toEqual(before);
    await owner.unroute(intercept);
    await newTab.close();
    await owner.reload();
  });

  const projectResponse = await unsafe(member, apiRoot + "/projects", "POST", {
    name: "Answer quality",
  });
  expect(projectResponse.status()).toBe(201);
  const project = (await projectResponse.json()) as { id: string };
  const launchPath = apiRoot + "/projects/" + project.id + "/experiments";
  const datasetResponse = await unsafe(
    member,
    apiRoot + "/projects/" + project.id + "/datasets",
    "POST",
    {
      name: "Support questions",
      items: [{ question: "first" }, { question: "second" }],
    },
  );
  expect(datasetResponse.status()).toBe(201);
  const dataset = (await datasetResponse.json()) as { id: string };
  const datasetPath = pageRoot + "/projects/" + project.id + "/datasets/" + dataset.id;
  const consent = member.getByRole("checkbox", { name: /I intend to send double braces as text/ });

  await test.step("estimate saves one prompt and holds nothing; a later budget change yields a real 409", async () => {
    const promptPosts: string[] = [];
    member.on("request", (req) => {
      if (req.method() === "POST" && req.url().endsWith("/prompts")) promptPosts.push(req.method());
    });
    const before = await budget(member, org);
    const blockedTemplate = "{{question}} {{ q }}";
    await estimate(member, datasetPath, "BLOCKED", blockedTemplate);
    await consent.check();
    await member.getByRole("button", { name: "Refresh estimate" }).click();
    await expect(member.getByRole("button", { name: "Refresh estimate" })).not.toHaveAttribute(
      "aria-busy",
      "true",
    );
    await expect(consent).not.toBeChecked();
    await consent.check();
    expect(promptPosts).toHaveLength(1);
    expect(await budget(member, org)).toEqual(before);
    await savePool(owner, "0", password);
    const denied = member.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === launchPath && response.request().method() === "POST",
    );
    await member.getByRole("button", { name: "Run experiment" }).click();
    const response = await denied;
    expect(response.status()).toBe(409);
    expect(await response.json()).toMatchObject({ error: { code: "budget_insufficient" } });
    const rejected = response.request().postDataJSON() as CreateExperimentBody;
    expect((await member.request.get(apiRoot + "/experiments/" + rejected.id)).status()).toBe(404);
    await expect(member.getByText("Insufficient organization budget")).toBeVisible();
    await expect(member.getByLabel("Prompt", { exact: true })).toHaveValue(
      "BLOCKED " + blockedTemplate,
    );
    expect(calls("BLOCKED")).toBe(0);
    await member.setViewportSize({ width: 320, height: 900 });
    expect(await member.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      320,
    );
    await member.screenshot({
      path: info.outputPath("budget-denied-320-light.png"),
      fullPage: true,
    });
    await member.setViewportSize({ width: 1440, height: 900 });
    expect(Number((await budget(member, org)).open_reserved_usd)).toBe(0);
    await savePool(owner, "1", password);
  });

  let measuredRun = "";
  await test.step("measure live progress, then settle exact cost and reload", async () => {
    await estimate(member, datasetPath, "MEASURED");
    await screenshotMatrix(member, "configure", info);
    await launch(member);
    measuredRun = member.url();
    await expect.poll(() => calls("MEASURED")).toBe(2);
    await expect(member.getByText("1 of 2 rows resolved")).toBeVisible();
    await expect(member.getByText("Original reserve", { exact: true })).toBeVisible();
    expect(Number((await budget(member, org)).open_reserved_usd)).toBeGreaterThan(0);
    await member.reload();
    await expect(member.getByText("1 of 2 rows resolved")).toBeVisible();
    await screenshotMatrix(member, "running", info);
    control("release-MEASURED");
    await expect(member.getByText("Completed", { exact: true })).toBeVisible();
    await expect(member.getByText("$0.00000345", { exact: true })).toBeVisible();
    const detail = member.getByRole("button", { name: "Details for row 1" });
    await detail.focus();
    await member.keyboard.press("Enter");
    const dialog = member.getByRole("dialog", { name: "Row 1" });
    await expect(dialog.getByText("Cached input tokens")).toBeVisible();
    await expect(dialog.getByText("Reasoning tokens")).toBeVisible();
    await expect(dialog.getByText("$0.000001725", { exact: true })).toBeVisible();
    await member.keyboard.press("Escape");
    await expect(detail).toBeFocused();
    await member.reload();
    await expect(member.getByText("Completed", { exact: true })).toBeVisible();
    const results = (await (
      await member.request.get("/api" + new URL(measuredRun).pathname + "/results")
    ).json()) as ResultsPage;
    expect(results.items).toHaveLength(2);
    for (const row of results.items)
      expect(row).toMatchObject({
        input_tokens: 8,
        cached_input_tokens: 2,
        output_tokens: 4,
        reasoning_tokens: 3,
        cost_basis: "measured",
      });
    await member.getByRole("link", { name: "Back to experiments" }).click();
    const entry = member.getByRole("row").filter({ hasText: "Offline MEASURED" });
    await expect(entry.getByText("$0.00000345", { exact: true })).toBeVisible();
    await expect(entry.getByText("Measured", { exact: true })).toBeVisible();
    await screenshotMatrix(member, "history", info);
    await member.reload();
    await member.getByRole("link", { name: "Offline MEASURED", exact: true }).click();
    await expect(member).toHaveURL(measuredRun);
    await screenshotMatrix(member, "results", info);
    await member.getByText("Settlement details", { exact: true }).click();
    const released = member.getByText("Released to budget", { exact: true });
    const estimated = member.getByText("Estimated", { exact: true });
    await expect(released).toBeVisible();
    await expect(estimated).toBeVisible();
    expect((await released.boundingBox())?.x).toBe((await estimated.boundingBox())?.x);
    await member.screenshot({ path: info.outputPath("settlement-aligned-desktop.png") });

    await owner.reload();
    await expect(owner.getByText("$0.99999655", { exact: true })).toBeVisible();
    const settled = await budget(owner, org);
    expect(Number(settled.open_reserved_usd)).toBe(0);
    expect(settled.available_usd.replace(/0+$/, "")).toBe("0.99999655");
    expect(calls("MEASURED")).toBe(2);
    await info.attach("financial-proof", {
      contentType: "application/json",
      body: JSON.stringify(
        {
          pool: settled.pool_total_usd,
          available: settled.available_usd,
          measured: settled.measured_actual_usd,
          estimated: settled.estimated_actual_usd,
          openReserve: settled.open_reserved_usd,
          released: results.experiment.cell?.released_usd,
          resultCount: results.items.length,
          mockCompletions: calls("MEASURED"),
          usage: [8, 2, 4, 3],
        },
        null,
        2,
      ),
    });
  });

  await test.step("unknown outcome shows estimated cost and unavailable usage", async () => {
    await estimate(member, datasetPath, "UNKNOWN");
    await launch(member);
    await expect.poll(() => calls("UNKNOWN")).toBe(2);
    expect(Number((await budget(member, org)).pending_estimated_usd)).toBeGreaterThan(0);
    control("release-UNKNOWN");
    await expect(member.getByText("Completed with errors", { exact: true })).toBeVisible();
    await member.getByRole("button", { name: "Details for row 1" }).click();
    const dialog = member.getByRole("dialog", { name: "Row 1" });
    await expect(dialog.getByText("Estimated", { exact: true })).toBeVisible();
    await expect(dialog.getByText("Unavailable", { exact: true }).first()).toBeVisible();
    await member.keyboard.press("Escape");
    expect(calls("UNKNOWN")).toBe(2);
    const summary = await budget(member, org);
    expect(summary.unknown_count).toBe(2);
    expect(Number(summary.pending_estimated_usd)).toBe(0);
    expect(Number(summary.estimated_actual_usd)).toBeGreaterThan(0);
  });

  await test.step("Stop protects prior results; the author or admin may stop", async () => {
    const prepared = await unsafe(
      member,
      apiRoot + "/projects/" + project.id + "/datasets",
      "POST",
      {
        name: "Stop fixture",
        items: [{ question: "first" }, { question: "second" }, { question: "third" }],
      },
    );
    expect(prepared.status()).toBe(201);
    const stopDataset = (await prepared.json()) as { id: string };
    await estimate(
      member,
      pageRoot + "/projects/" + project.id + "/datasets/" + stopDataset.id,
      "STOP",
    );
    await launch(member);
    await expect.poll(() => calls("STOP")).toBe(2);
    const runUrl = member.url();
    await other.goto(runUrl);
    await expect(other.getByText("1 of 3 rows resolved")).toBeVisible();
    await expect(other.getByRole("button", { name: "Stop run…" })).toHaveCount(0);
    const denied = await unsafe(other, "/api" + new URL(runUrl).pathname + "/cancel", "POST", {});
    expect(denied.status()).toBe(403);
    await admin.goto(runUrl);
    await admin.getByRole("button", { name: "Stop run…" }).click();
    await admin
      .getByRole("alertdialog")
      .getByRole("button", { name: "Stop run", exact: true })
      .click();
    await expect(admin.getByText("Stopping", { exact: true })).toBeVisible();
    control("release-STOP");
    await expect(admin.getByText("Cancelled", { exact: true }).first()).toBeVisible();
    await expect(admin.getByText("Synthetic answer", { exact: true }).first()).toBeVisible();
    const stopped = (await (
      await admin.request.get("/api" + new URL(runUrl).pathname + "/results")
    ).json()) as ResultsPage;
    expect(stopped.items).toHaveLength(3);
    expect(stopped.items[2]).toMatchObject({ status: "cancelled", attempts: 0 });
    expect(calls("STOP")).toBe(2);
  });

  await test.step("a reload can open the saved run without confirming the lost request body", async () => {
    const counts = { saves: 0, estimates: 0, launches: 0 };
    member.on("request", (req) => {
      if (req.method() !== "POST") return;
      const path = new URL(req.url()).pathname;
      if (path.endsWith("/prompts")) counts.saves++;
      if (path === launchPath + "/estimate") counts.estimates++;
      if (path === launchPath) counts.launches++;
    });
    const pricing = member.waitForResponse(
      (response) => new URL(response.url()).pathname === launchPath + "/estimate",
    );
    await estimate(member, datasetPath, "RECOVERY", "{{question}} {{customer-id}}");
    const response = await pricing;
    const price = (await response.json()) as EstimateOut;
    const selection = response.request().postDataJSON() as { prompt_version_ids: string[] };
    const run = member.getByRole("button", { name: "Run experiment" });
    await expect(run).toBeEnabled();
    await member.setViewportSize({ width: 320, height: 900 });
    await run.press("Enter");
    await expect(consent).toBeFocused();
    await expect(consent).toBeInViewport({ ratio: 1 });
    expect(
      await consent.evaluate(
        (el) =>
          el.getBoundingClientRect().top >
          (document.querySelector("header")?.getBoundingClientRect().bottom ?? 0),
      ),
    ).toBe(true);
    expect(await member.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      320,
    );
    await member.screenshot({ path: info.outputPath("priced-confirm-320.png") });
    expect(counts).toEqual({ saves: 1, estimates: 1, launches: 0 });
    expect(calls("RECOVERY")).toBe(0);
    await member.keyboard.press("Space");
    await expect(consent).toBeChecked();
    await member.setViewportSize({ width: 1440, height: 900 });
    await member.emulateMedia({ colorScheme: "dark" });
    await member.screenshot({
      path: info.outputPath("priced-confirm-1440-dark.png"),
      fullPage: true,
    });
    await member.emulateMedia({ colorScheme: "light" });
    expect(counts).toEqual({ saves: 1, estimates: 1, launches: 0 });
    let committed: CreateExperimentBody | undefined;
    let pendingUrl = "";
    const intercept = "**" + launchPath;
    await member.route(
      intercept,
      async (route) => {
        if (route.request().method() !== "POST") return route.continue();
        const body = route.request().postDataJSON() as CreateExperimentBody;
        // eslint-disable-next-line no-restricted-syntax -- The browser fixture forwards to the real API before dropping a response.
        const response = await route.fetch();
        expect(response.status()).toBe(201);
        pendingUrl = member.url();
        await member.route("**" + apiRoot + "/experiments/" + body.id, (read) => read.abort());
        committed = body;
        await route.abort();
      },
      { times: 1 },
    );
    await member.getByRole("button", { name: "Run experiment" }).click();
    await expect.poll(() => committed?.id).toBeTruthy();
    if (!committed) throw new Error("No launch POST captured");
    expect(committed).toMatchObject({ ...selection, estimate_fingerprint: price.fingerprint });
    // Open the bookmarked recovery URL in a fresh document, eliminating any in-memory retry data.
    expect(new URL(pendingUrl).searchParams.get("pendingRun")).toBe(committed.id);
    await expect(member.getByText(/Run not confirmed yet/)).toBeVisible();
    await member.setViewportSize({ width: 320, height: 900 });
    expect(await member.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      320,
    );
    await member.screenshot({
      path: info.outputPath("run-recovery-320-light.png"),
      fullPage: true,
    });
    await member.setViewportSize({ width: 1440, height: 900 });
    await member.unroute("**" + apiRoot + "/experiments/" + committed.id);
    await member.goto(pendingUrl);
    await expect(member.getByText(/original settings could not be verified/)).toBeVisible();
    await expect(member).toHaveURL(pendingUrl);
    await expect(member.getByRole("button", { name: "Retry original launch" })).toHaveCount(0);
    await member.screenshot({ path: info.outputPath("checks-recovery.png") });
    await member.getByRole("link", { name: "Open saved run" }).click();
    await expect(member).toHaveURL(new RegExp("/experiments/" + committed.id + "$"));
    await expect(member.getByText("Completed", { exact: true })).toBeVisible();
    expect(calls("RECOVERY")).toBe(2);
    expect(counts).toEqual({ saves: 1, estimates: 1, launches: 1 });
  });

  await test.step("lost PUT response keeps the original operation id", async () => {
    await owner.goto(pageRoot + "/budget");
    // Refresh auth so the one intercepted PUT is the write, not the reauth challenge.
    expect((await unsafe(owner, "/api/auth/reauthenticate", "POST", { password })).status()).toBe(
      204,
    );
    const before = await budget(owner, org);
    let operation: PoolSet | undefined;
    let releaseRefresh: (() => void) | undefined;
    const delayedRefresh = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    await owner.route("**" + apiRoot + "/budget", async (route) => {
      if (route.request().method() !== "PUT") {
        if (operation !== undefined) await delayedRefresh;
        return route.continue();
      }
      if (operation === undefined) {
        operation = route.request().postDataJSON() as PoolSet;
        // eslint-disable-next-line no-restricted-syntax -- The browser fixture forwards to the real API before dropping a response.
        const response = await route.fetch();
        expect(response.status()).toBe(200);
        await route.abort();
      } else {
        expect(route.request().postDataJSON()).toEqual(operation);
        // eslint-disable-next-line no-restricted-syntax -- The browser fixture forwards to the real API before dropping a response.
        const response = await route.fetch();
        const body = (await response.json()) as PoolUpdated;
        expect(body.operation_revision).toBe(before.pool_revision + 1);
        await route.fulfill({ response });
      }
    });
    await owner.getByRole("button", { name: "Change budget pool" }).click();
    await owner.getByLabel("Total pool in USD").fill("1.01");
    await owner.getByRole("button", { name: "Save budget" }).click();
    const retry = owner.getByRole("button", { name: "Retry original change" });
    await expect(owner.getByText("Checking the current pool…")).toBeVisible();
    await expect(retry).toBeDisabled();
    await expect(retry).toBeFocused();
    releaseRefresh?.();
    await expect(retry).toBeEnabled();
    await expect(retry).toBeFocused();
    await retry.click();
    await expect(owner.getByText("Budget pool saved.")).toBeVisible();
    await owner.unroute("**" + apiRoot + "/budget");
    expect((await budget(owner, org)).pool_revision).toBe(before.pool_revision + 1);
  });

  await test.step("a verified replacement still needs launch approval", async () => {
    await owner.goto(pageRoot + "/provider-keys");
    await owner.getByRole("button", { name: "Replace", exact: true }).click();
    await owner.getByLabel("Groq API key").fill("offline-only-financial-browser-key");
    await owner.getByRole("button", { name: "Save key" }).click();
    await reauthIfNeeded(owner, password, "Groq API key saved.");
    const keys = (await (await owner.request.get(apiRoot + "/provider-keys")).json()) as {
      id: string;
      revision: number;
    }[];
    const key = keys[0];
    if (!key) throw new Error("Missing replacement key");
    expect(key.revision).toBe(2);
    await estimate(member, datasetPath, "BLOCKED");
    await expect(member.getByText("Key verified", { exact: true })).toBeVisible();
    await member.getByRole("button", { name: "Run experiment" }).click();
    await expect(
      member.getByText("Groq key unavailable for this run", { exact: true }),
    ).toBeVisible();
    await expect(member.getByLabel("Prompt", { exact: true })).toHaveValue("BLOCKED {{question}}");
    expect(calls("BLOCKED")).toBe(0);
    await member.setViewportSize({ width: 320, height: 900 });
    expect(await member.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      320,
    );
    await member.emulateMedia({ colorScheme: "dark" });
    await member.screenshot({ path: info.outputPath("key-denied-320-dark.png"), fullPage: true });
    await member.setViewportSize({ width: 1440, height: 900 });
    await member.emulateMedia({ colorScheme: "light" });
    control("admission.json", JSON.stringify([org, key.id, key.revision]));
  });

  await test.step("overrun creates an internal deficit; a partial increase leaves it negative", async () => {
    await estimate(member, datasetPath, "OVERRUN");
    await launch(member);
    await expect(member.getByText("The result exceeded the reserved estimate.")).toBeVisible();
    await owner.goto(pageRoot + "/budget");
    await expect(owner.getByRole("heading", { name: "Budget deficit" })).toBeVisible();
    expect((await budget(owner, org)).available_usd).toMatch(/^-/);
    await savePool(owner, "1.1", password);
    expect((await budget(owner, org)).available_usd).toMatch(/^-/);
    expect(calls("OVERRUN")).toBe(1);
    await owner.screenshot({ path: info.outputPath("budget-deficit-1440-light.png") });
  });

  await test.step("Groq can be disabled again while existing experiments and fake still work", async () => {
    await estimate(member, datasetPath, "BLOCKED");
    control("disabled");
    await expect
      .poll(async () => (await (await owner.request.get("/api/models")).json()) as unknown)
      .toEqual([expect.objectContaining({ provider: "fake" })]);
    await member.getByRole("button", { name: "Refresh estimate" }).click();
    await expect(member.getByRole("button", { name: "Run experiment" })).toHaveCount(0);
    await expect(member.getByLabel("Prompt", { exact: true })).toHaveValue("BLOCKED {{question}}");
    await member.goto(datasetPath);
    await member.getByLabel("Prompt", { exact: true }).fill("{{question}}");
    await member.getByRole("button", { name: "Run", exact: true }).click();
    await expect(member.getByText("Completed", { exact: true })).toBeVisible();
    await expect(member.getByRole("heading", { name: "Nominal cost", exact: true })).toHaveCount(0);
    await member.goto(measuredRun);
    await expect(member.getByText("$0.00000345", { exact: true })).toBeVisible();
  });
  expect(browserErrors).toEqual([]);
});

function positions(phase: string) {
  const path = join(env("FINANCE_E2E_DIR"), phase + "-positions.txt");
  return existsSync(path) ? readFileSync(path, "ascii").trim().split(/\r?\n/).sort() : [];
}

async function matrixScreenshot(page: Page, info: TestInfo, step: string) {
  for (const [width, theme] of [
    [1440, "light"],
    [375, "dark"],
    [320, "light"],
    [1440, "dark"],
  ] as const) {
    const overview = step === "complete" || step === "stop";
    await page.setViewportSize({ width, height: overview && width < 768 ? 2250 : 1080 });
    await page.emulateMedia({ colorScheme: theme });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    const path = info.outputPath("matrix-" + step + "-" + String(width) + "-" + theme + ".png");
    if (step === "estimate") {
      await page
        .locator('[data-slot="card"]')
        .filter({ has: page.locator("#run-heading") })
        .screenshot({ path });
    } else {
      await page.evaluate(() => {
        window.scrollTo(0, 0);
      });
      await page.screenshot({ path });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1080 });
  await page.emulateMedia({ colorScheme: "light" });
}

test("matrix launch, per-cell results, history and Stop on fifty rows", async ({
  browser,
}, info) => {
  test.setTimeout(180_000);
  // The existing smoke spends and then deliberately overruns its pool. Start a fresh org.
  createFixtureOwner();
  const password = env("E2E_OWNER_PASSWORD");
  const owner = await (await browser.newContext()).newPage();
  await signIn(owner, env("E2E_OWNER_EMAIL"), password);
  const org = (await session(owner)).organizations[0]?.id;
  if (!org) throw new Error("Missing test organization");
  const member = await invite(browser, owner, org, password, "member", "matrix");
  const problems: string[] = [];
  let conflicts = 0;
  let phase = "setup";
  member.on("console", (message) => {
    if (message.type() !== "error" && message.type() !== "warning") return;
    // Keep diagnostic categories only. URLs, console text and form contents may contain secrets.
    const text = message.text();
    const resource = text.startsWith("Failed to load resource");
    const code = resource ? /\b(?:[45]\d\d|net::ERR_[A-Z_]+)\b/.exec(text)?.[0] : undefined;
    const source = message.location().url;
    if (
      phase === "reprice" &&
      code === "409" &&
      source.endsWith("/experiments") &&
      conflicts === 0
    ) {
      conflicts++;
      return;
    }
    const area =
      [
        "/api/auth/",
        "/results",
        "/experiments",
        "/prompts",
        "/api/",
        "/assets/",
        "/favicon.ico",
      ].find((path) => source.includes(path)) ?? "other";
    const reason = code ?? (resource ? "resource" : "console");
    problems.push([phase, message.type(), area, reason, message.location().lineNumber].join(" "));
  });
  member.on("pageerror", (error) => problems.push(error.name));
  const api = "/api/orgs/" + org;
  const key = await unsafe(owner, api + "/provider-keys", "POST", {
    provider: "groq",
    api_key: "offline-only-financial-browser-key",
  });
  expect(key.status()).toBe(201);
  const saved = (await key.json()) as { id: string; revision: number };
  control("admission.json", JSON.stringify([org, saved.id, saved.revision]));
  control("matrix-ready");
  await expect
    .poll(async () => (await (await member.request.get("/api/models")).json()) as unknown)
    .toEqual(expect.arrayContaining([expect.objectContaining({ model: "offline-2" })]));
  expect(
    (
      await unsafe(owner, api + "/budget", "PUT", {
        operation_id: crypto.randomUUID(),
        amount_usd: "1",
      })
    ).status(),
  ).toBe(200);
  const project = await unsafe(member, api + "/projects", "POST", { name: "Support evaluation" });
  const projectId = ((await project.json()) as { id: string }).id;
  const base = api + "/projects/" + projectId;
  const data = await unsafe(member, base + "/datasets", "POST", {
    name: "Ticket sample",
    items: Array.from({ length: 50 }, (_, i) => ({ q: String(i).padStart(2, "0") })),
  });
  expect(data.status()).toBe(201);
  const datasetId = ((await data.json()) as { id: string }).id;
  const path = base.slice(4) + "/datasets/" + datasetId;
  const launchPath = base + "/experiments";
  const name = member.getByLabel("Name", { exact: true }).first();
  const template = member.getByLabel("Prompt", { exact: true });
  const model = (i: number) =>
    member.getByRole("checkbox", { name: "groq / offline-" + String(i) });
  const title = "Ticket triage";
  const versions: PromptOut[] = [];
  const estimateButton = member.getByRole("button", { name: "Get estimate" });
  const runButton = member.getByRole("button", { name: "Run experiment" });
  async function save(text: string, label: string, suffix: string) {
    await template.fill(text);
    const answer = member.waitForResponse(
      (r) => r.request().method() === "POST" && new URL(r.url()).pathname === base + suffix,
    );
    await member.getByRole("button", { name: label, exact: true }).click();
    const response = await answer;
    expect(response.status()).toBe(201);
    const record = (await response.json()) as PromptOut;
    versions.push(record);
    await expect(
      member.getByRole("checkbox", {
        name: new RegExp(title + " · v" + String(record.version.version)),
      }),
    ).toBeChecked();
    return record;
  }
  async function quote() {
    const answer = member.waitForResponse(
      (r) => new URL(r.url()).pathname === launchPath + "/estimate",
    );
    await estimateButton.click();
    const response = await answer;
    expect(response.status()).toBe(200);
    await expect(runButton).toBeEnabled();
    return (await response.json()) as EstimateOut;
  }
  async function start(estimate: EstimateOut) {
    const answer = member.waitForResponse(
      (r) => new URL(r.url()).pathname === launchPath && r.request().method() === "POST",
    );
    await launch(member);
    const response = await answer;
    const body = response.request().postDataJSON() as CreateExperimentBody;
    expect(response.status()).toBe(201);
    expect(body).toMatchObject({
      estimate_fingerprint: estimate.fingerprint,
      models: expect.any(Array),
      prompt_version_ids: expect.any(Array),
    });
    const run = (await response.json()) as ExperimentOut;
    expect(run).toMatchObject({
      total: 200,
      dataset_rows: 50,
      cell_count: 4,
      cell: null,
      open_reservations: 4,
      resolved_rows: 0,
      status: "queued",
    });
    return run.id;
  }
  async function read(id: string, cell?: string) {
    const response = await member.request.get(
      api + "/experiments/" + id + "/results" + (cell ? "?cell_id=" + cell : ""),
    );
    expect(response.status()).toBe(200);
    return (await response.json()) as ResultsPage;
  }
  await test.step("save immutable v1, reject a stale 1x1 price, then save v2", async () => {
    phase = "versions";
    await member.goto(path);
    await name.fill(title);
    await model(1).check();
    await member.getByLabel("Max output tokens").fill("16");
    const v1 = await save("MATRIX {{q}}", "Save prompt", "/prompts");
    const first = await quote();
    expect(first.cell_count).toBe(1);
    phase = "reprice";
    control("repriced");
    const rejection = member.waitForResponse((r) => new URL(r.url()).pathname === launchPath);
    await runButton.click();
    const denied = await rejection;
    expect(denied.status()).toBe(409);
    expect(denied.request().postDataJSON()).toMatchObject({
      estimate_fingerprint: first.fingerprint,
      models: [{ model: "offline-1" }],
    });
    await expect(runButton).toHaveCount(0);
    await expect(member.getByText(/The estimate or run details changed/)).toBeVisible();
    await member
      .getByRole("form", { name: "Run a prompt" })
      .screenshot({ path: info.outputPath("matrix-price-change.png") });
    expect((await budget(member, org)).open_reserved_usd).toMatch(/^0(\.0+)?$/);
    const changed = await quote();
    expect(changed.fingerprint).not.toBe(first.fingerprint);
    expect(changed.nominal_reserve_usd).not.toBe(first.nominal_reserve_usd);
    phase = "append";
    control("restored");
    const v2 = await save("MATRIX B {{q}}", "Save v2", "/prompts/" + v1.id + "/versions");
    expect(v2.id).toBe(v1.id);
    expect(v2.version.version).toBe(2);
    expect(v2.version.id).not.toBe(v1.version.id);
    await expect(runButton).toHaveCount(0);
    await member.getByRole("button", { name: /Open Ticket triage · v1/ }).click();
    await expect(template).toHaveValue("MATRIX {{q}}");
    await member.getByRole("button", { name: /Open Ticket triage · v2/ }).click();
    await expect(template).toHaveValue("MATRIX B {{q}}");
    await member
      .getByRole("form", { name: "Run a prompt" })
      .screenshot({ path: info.outputPath("matrix-versions.png") });
  });
  const price = await test.step("estimate four cells and 200 base calls", async () => {
    phase = "estimate";
    await model(1).focus();
    await member.keyboard.press("Tab");
    await expect(model(2)).toBeFocused();
    await member.keyboard.press("Space");
    await expect(model(2)).toBeChecked();
    await member.keyboard.press("Tab");
    const newest = member.getByRole("checkbox", { name: /Ticket triage · v2/ });
    await expect(newest).toBeFocused();
    await member.keyboard.press("Space");
    await expect(newest).not.toBeChecked();
    await member.keyboard.press("Space");
    await expect(newest).toBeChecked();
    await member
      .getByRole("form", { name: "Run a prompt" })
      .screenshot({ path: info.outputPath("matrix-focus.png") });
    const result = await quote();
    expect(result).toMatchObject({
      cell_count: 4,
      rows: 50,
      base_calls: 200,
      row_authorization_cap: 9,
      max_calls: 1800,
      max_tokens: 968400,
    });
    expect(result.nominal_reserve_usd.replace(/0+$/, "")).toBe("0.1662");
    expect(result.cells.map((c) => c.nominal_reserve_usd.replace(/0+$/, "")).sort()).toEqual([
      "0.02765",
      "0.02775",
      "0.0553",
      "0.0555",
    ]);
    expect(result.cells.every((c) => c.max_calls === 450)).toBe(true);
    await expect(member.getByText("$0.1662", { exact: true })).toBeVisible();
    await expect(member.getByText(/4 cells · 200 base calls/).first()).toBeVisible();
    await member.locator("#run-heading").evaluate((el) => {
      el.scrollIntoView();
    });
    await matrixScreenshot(member, info, "estimate");
    return result;
  });
  phase = "run";
  const id = await start(price);
  await test.step("observe live committed calls and continue all four jobs", async () => {
    await expect.poll(() => positions("MATRIX").length).toBe(4);
    await expect(member.getByText(/2 of 200 rows resolved/)).toBeVisible();
    const partial = (await read(id)).experiment;
    expect(partial.counts).toMatchObject({ succeeded: 2, running: 2 });
    expect(partial.cells.filter((c) => c.status === "queued")).toHaveLength(2);
    expect(partial.open_reservations).toBe(4);
    await member.screenshot({ path: info.outputPath("matrix-running.png") });
    control("release-MATRIX");
    await expect(member.getByText(/200 of 200 rows resolved/)).toBeVisible({ timeout: 90_000 });
    await expect(member.getByText(/All reservations closed/)).toBeVisible();
  });
  const end = (await read(id)).experiment;
  const settled = await budget(member, org);
  expect(end.status).toBe("completed");
  expect(end.cost.nominal_usd?.replace(/0+$/, "")).toBe("0.0048");
  expect(end.released_usd?.replace(/0+$/, "")).toBe("0.1614");
  expect(settled.available_usd.replace(/0+$/, "")).toBe("0.9952");
  expect(end.open_reservations).toBe(0);
  const expected = [1, 2]
    .flatMap((m) =>
      [1, 2].flatMap((v) => Array.from({ length: 50 }, (_, i) => [m, v, i].join(" "))),
    )
    .sort();
  expect(positions("MATRIX")).toEqual(expected);
  await test.step("inspect each configuration and return from project history", async () => {
    phase = "results";
    await member.reload();
    for (const cell of end.cells) {
      await member
        .getByRole("button", {
          name:
            "View rows for " +
            cell.provider +
            " / " +
            cell.model +
            " · " +
            cell.prompt_name +
            " v" +
            String(cell.version) +
            " · " +
            cell.prompt_version_id.slice(0, 8),
        })
        .click();
      const label =
        "Model " + cell.model.slice(-1) + " · version " + String(cell.version) + " · row ";
      await expect(member.getByText(label + "1", { exact: true })).toBeVisible();
      const page = await read(id, cell.id);
      expect(page.selected_cell_id).toBe(cell.id);
      expect(page.items.map((row) => row.item_idx)).toEqual(
        Array.from({ length: 50 }, (_, i) => i),
      );
      expect(
        page.items.every(
          (r, i) =>
            r.status === "succeeded" &&
            r.attempts === 1 &&
            r.output_text === label + String(i + 1) &&
            r.input_tokens === 8 &&
            r.output_tokens === 4 &&
            r.latency_ms !== null &&
            r.cost_basis === "measured",
        ),
      ).toBe(true);
      await member.getByRole("heading", { name: "Nominal cost", exact: true }).evaluate((el) => {
        el.scrollIntoView();
        window.scrollBy(0, -180);
      });
      await member.screenshot({
        path: info.outputPath("matrix-cell-" + cell.model + "-v" + String(cell.version) + ".png"),
      });
    }
    await member.evaluate(() => {
      window.scrollTo(0, 0);
    });
    await matrixScreenshot(member, info, "complete");
    await member.getByRole("link", { name: "Back to experiments" }).click();
    const entry = member.getByRole("row").filter({ hasText: title });
    await expect(entry).toHaveCount(1);
    await expect(entry.getByText(/2 models × 2 versions/)).toBeVisible();
    await expect(entry.getByText("$0.0048", { exact: true })).toBeVisible();
    phase = "history";
    await matrixScreenshot(member, info, "history");
    await member.getByRole("link", { name: title, exact: true }).click();
    await expect(member).toHaveURL(new RegExp("/experiments/" + id + "$"));
    await expect(member.getByText(/200 of 200 rows resolved/)).toBeVisible();
  });

  await test.step("stop two authorized and two uninitialized configurations", async () => {
    phase = "stop";
    control("matrix-stop");
    await member.goto(path);
    await name.fill("Early stop");
    for (const i of [1, 2]) {
      await model(i).check();
      await member.getByRole("checkbox", { name: new RegExp(title + " · v" + String(i)) }).check();
    }
    await member.getByLabel("Max output tokens").fill("16");
    const stopId = await start(await quote());
    await expect.poll(() => positions("MATRIX-STOP").length).toBe(4);
    await expect(member.getByText(/2 of 200 rows resolved/)).toBeVisible();
    const stopButton = member.getByRole("button", { name: "Stop run…" });
    await stopButton.focus();
    await member.keyboard.press("Enter");
    const dialog = member.getByRole("alertdialog");
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await member.keyboard.press("Tab");
    await expect(dialog.getByRole("button", { name: "Stop run", exact: true })).toBeFocused();
    await member.keyboard.press("Tab");
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await member.screenshot({ path: info.outputPath("matrix-stop-confirm.png") });
    await member.keyboard.press("Escape");
    await expect(stopButton).toBeFocused();
    await member.keyboard.press("Enter");
    await member
      .getByRole("alertdialog")
      .getByRole("button", { name: "Stop run", exact: true })
      .click();
    await expect(member.getByText("Stopping", { exact: true })).toBeVisible();
    control("release-MATRIX-STOP");
    await expect(member.getByText(/100 of 200 rows resolved/)).toBeVisible({ timeout: 10_000 });
    await expect(member.getByText(/100 never started/)).toBeVisible();
    const stopped = (await read(stopId)).experiment;
    expect(stopped).toMatchObject({
      status: "cancelled",
      open_reservations: 0,
      resolved_rows: 100,
      unstarted_rows: 100,
      counts: { cancelled: 96, succeeded: 4 },
    });
    expect(positions("MATRIX-STOP")).toHaveLength(4);
    expect(stopped.cells.filter((c) => c.unstarted_rows === 50)).toHaveLength(2);
    expect(stopped.cells.every((c) => c.released_usd !== null)).toBe(true);
    await member.evaluate(() => {
      window.scrollTo(0, 0);
    });
    await matrixScreenshot(member, info, "stop");
    await member.getByRole("link", { name: "Back to experiments" }).click();
    await expect(member.getByRole("link", { name: "Early stop" })).toHaveCount(1);
    await expect(member.getByText(/100 never started/)).toBeVisible();
    await member.screenshot({ path: info.outputPath("matrix-history-both.png") });
    writeFileSync(
      info.outputPath("matrix-evidence.json"),
      JSON.stringify(
        {
          expectedPriceConflicts: conflicts,
          unexpectedBrowserMessages: problems.length,
          versions: versions.map((p) => p.version.version),
          baseCalls: price.base_calls,
          maxCalls: price.max_calls,
          maxTokens: price.max_tokens,
          reserved: price.nominal_reserve_usd,
          distinctPositions: new Set(positions("MATRIX")).size,
          resolved: end.resolved_rows,
          measured: end.cost.measured_usd,
          release: end.released_usd,
          available: settled.available_usd,
          cells: end.cells.map((c) => ({
            model: c.model,
            version: c.version,
            status: c.status,
            succeeded: c.counts.succeeded,
            held: c.reserved_usd,
            measured: c.measured_usd,
            released: c.released_usd,
          })),
          stop: {
            status: stopped.status,
            counts: stopped.counts,
            resolved: stopped.resolved_rows,
            unstarted: stopped.unstarted_rows,
            calls: positions("MATRIX-STOP").length,
            open: stopped.open_reservations,
          },
        },
        null,
        2,
      ),
    );
  });
  expect(problems).toEqual([]);
});

function keyGets() {
  const path = join(env("FINANCE_E2E_DIR"), "key-checks.txt");
  return existsSync(path) ? readFileSync(path, "ascii").trim().split(/\r?\n/).length : 0;
}

async function checkedScreens(page: Page, info: TestInfo, step: string) {
  const form = page.getByRole("form", { name: "Run a prompt" });
  for (const [width, theme] of [
    [1440, "light"],
    [1440, "dark"],
    [390, "dark"],
    [360, "light"],
    [320, "dark"],
    [768, "light"],
  ] as const) {
    const mobile = width < 768;
    const dialog = step === "details";
    const top = step === "complete" || step === "ties" || step === "cancelled";
    await page.setViewportSize({
      width,
      height: mobile ? (dialog ? 844 : top ? 2320 : 1220) : 1120,
    });
    await page.emulateMedia({ colorScheme: theme });
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    const path = info.outputPath("checks-" + step + "-" + String(width) + "-" + theme + ".png");
    if (top)
      await page.evaluate(() => {
        window.scrollTo(0, 0);
      });
    if (step === "quality")
      await page.getByRole("region", { name: "Quality summary" }).evaluate((el) => {
        el.scrollIntoView();
        window.scrollBy(0, -95);
      });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    if (step === "estimate") {
      // Keep the sticky mobile navigation outside the captured run form.
      await page.setViewportSize({
        width,
        height: (await form.evaluate((el) => Math.ceil(el.getBoundingClientRect().height))) + 130,
      });
      await form.evaluate((el) => {
        el.scrollIntoView();
        window.scrollBy(0, -90);
      });
      await form.screenshot({ path, animations: "disabled" });
    } else {
      await page.screenshot({ path, animations: "disabled" });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1120 });
  await page.emulateMedia({ colorScheme: "light" });
}

test("deterministic checks on real 2x2x50 launches, cancellation and unchecked control", async ({
  browser,
}, info) => {
  test.setTimeout(180_000);
  createFixtureOwner();
  const password = env("E2E_OWNER_PASSWORD");
  const owner = await (await browser.newContext()).newPage();
  await signIn(owner, env("E2E_OWNER_EMAIL"), password);
  const org = (await session(owner)).organizations[0]?.id;
  if (!org) throw new Error("Missing test organization");
  const member = await invite(browser, owner, org, password, "member", "checks");
  const problems: string[] = [];
  member.on("pageerror", (error) => problems.push(error.name));
  member.on("console", (message) => {
    if (["warning", "error"].includes(message.type()))
      problems.push(message.type() + " at " + String(message.location().lineNumber));
  });
  const api = "/api/orgs/" + org;
  const before = keyGets();
  const key = await unsafe(owner, api + "/provider-keys", "POST", {
    provider: "groq",
    api_key: "offline-only-financial-browser-key",
  });
  expect(key.status()).toBe(201);
  const saved = (await key.json()) as { id: string; revision: number };
  control("admission.json", JSON.stringify([org, saved.id, saved.revision]));
  control("matrix-ready");
  await expect
    .poll(async () => (await (await member.request.get("/api/models")).json()) as unknown)
    .toEqual(expect.arrayContaining([expect.objectContaining({ model: "offline-2" })]));
  expect(
    (
      await unsafe(owner, api + "/budget", "PUT", {
        operation_id: crypto.randomUUID(),
        amount_usd: "1",
      })
    ).status(),
  ).toBe(200);
  expect(keyGets() - before).toBe(1);
  const project = await unsafe(member, api + "/projects", "POST", { name: "Answer quality" });
  expect(project.status()).toBe(201);
  const base = api + "/projects/" + ((await project.json()) as { id: string }).id;
  const launchPath = base + "/experiments";
  const name = member.getByLabel("Name", { exact: true }).first();
  const template = member.getByLabel("Prompt", { exact: true });
  const summary = member.getByRole("region", { name: "Quality summary" });
  const form = member.getByRole("form", { name: "Run a prompt" });
  const title = "Structured answers";
  const versions: PromptOut[] = [];
  const path =
    await test.step("upload a JSONL file with text references through the dataset dialog", async () => {
      await member.goto(base.slice(4));
      await member.getByRole("button", { name: "Upload dataset…" }).click();
      const upload = member.getByRole("dialog", { name: "Upload a dataset" });
      await upload.getByLabel("File").setInputFiles({
        name: "answers.jsonl",
        mimeType: "application/x-ndjson",
        buffer: Buffer.from(
          Array.from({ length: 50 }, (_, i) =>
            JSON.stringify({
              q: String(i).padStart(2, "0"),
              expected: '{"a":"YES"}',
              needle: "YES",
              private: "withheld-" + String(i),
            }),
          ).join("\n"),
        ),
      });
      await upload.getByLabel("Name").fill("Fifty examples");
      await upload.getByRole("button", { name: "Upload" }).click();
      await expect(upload).toBeHidden();
      await member.getByRole("link", { name: "Open Fifty examples", exact: true }).click();
      await expect(form).toBeVisible();
      return member.url();
    });
  const model = (n: number) =>
    member.getByRole("checkbox", { name: "groq / offline-" + String(n) });
  const version = (n: number) =>
    member.getByRole("checkbox", { name: new RegExp(title + " · v" + String(n)) });
  await test.step("create and select two immutable versions", async () => {
    await member.setViewportSize({ width: 1440, height: 1120 });
    await name.fill(title);
    for (const n of [1, 2]) {
      await model(n).check();
      await template.fill(n === 1 ? "CHECKS {{q}}" : "CHECKS B {{q}}");
      const saved = member.waitForResponse(
        (r) =>
          r.request().method() === "POST" &&
          new URL(r.url()).pathname ===
            base + (n === 1 ? "/prompts" : "/prompts/" + String(versions[0]?.id) + "/versions"),
      );
      await member
        .getByRole("button", { name: n === 1 ? "Save prompt" : "Save v2", exact: true })
        .click();
      const response = await saved;
      expect(response.status()).toBe(201);
      const record = (await response.json()) as PromptOut;
      expect(record.version.version).toBe(n);
      expect(record.version.variables).toEqual(["q"]);
      versions.push(record);
      await expect(version(n)).toBeChecked();
    }
    await member.getByLabel("Max output tokens").fill("16");
    expect(versions[0]?.id).toBe(versions[1]?.id);
    expect(versions[0]?.version.id).not.toBe(versions[1]?.version.id);
    await form.screenshot({ path: info.outputPath("checks-versions.png") });
  });

  async function rules() {
    const add = form.getByRole("button", { name: "Add check" });
    for (const [i, spec] of RULES.entries()) {
      await add.focus();
      await member.keyboard.press("Enter");
      const n = String(i + 1);
      const kind = form.getByRole("combobox", { name: "Check " + n, exact: true });
      await expect(kind).toBeFocused();
      if (i === 1) await form.screenshot({ path: info.outputPath("checks-keyboard.png") });
      await kind.selectOption(spec.kind);
      if ("expected_column" in spec)
        await form
          .getByRole("combobox", { name: "Expected column for check " + n })
          .selectOption(spec.expected_column);
      if ("schema_text" in spec)
        await form.getByRole("textbox", { name: "Schema for check " + n }).fill(spec.schema_text);
    }
    await expect(add).toBeDisabled();
  }
  async function quote(checked = true) {
    const answer = member.waitForResponse(
      (r) => new URL(r.url()).pathname === launchPath + "/estimate",
    );
    await member.getByRole("button", { name: "Get estimate" }).click();
    const response = await answer;
    expect(response.status()).toBe(200);
    const selection = response.request().postDataJSON() as { checks?: unknown[] };
    expect(selection.checks ?? []).toEqual(checked ? RULES : []);
    const estimate = (await response.json()) as EstimateOut;
    expect(estimate).toMatchObject({
      cell_count: 4,
      rows: 50,
      base_calls: 200,
      row_authorization_cap: 9,
      max_calls: 1800,
      max_tokens: 968400,
    });
    expect(units(estimate.nominal_reserve_usd)).toBe(units("0.16620"));
    for (const c of estimate.cells) {
      const version = versions.find((v) => v.version.id === c.prompt_version_id)?.version.version;
      expect([1, 2]).toContain(version);
      expect(c.max_calls).toBe(450);
      expect(c.max_tokens).toBe(version === 1 ? 241650 : 242550);
    }
    await expect(member.getByRole("button", { name: "Run experiment" })).toBeEnabled();
    return estimate;
  }
  async function start(price: EstimateOut, checked = true) {
    const answer = member.waitForResponse(
      (r) => new URL(r.url()).pathname === launchPath && r.request().method() === "POST",
    );
    await launch(member);
    const response = await answer;
    expect(response.status()).toBe(201);
    const body = response.request().postDataJSON() as {
      checks?: unknown[];
      estimate_fingerprint: string;
    };
    expect(body.checks ?? []).toEqual(checked ? RULES : []);
    expect(body.estimate_fingerprint).toBe(price.fingerprint);
    const run = (await response.json()) as ExperimentOut;
    expect(run).toMatchObject({
      total: 200,
      dataset_rows: 50,
      cell_count: 4,
      open_reservations: 4,
      resolved_rows: 0,
      status: "queued",
    });
    return run.id;
  }
  async function read(id: string, cell?: string) {
    const response = await member.request.get(
      api + "/experiments/" + id + "/results" + (cell ? "?cell_id=" + cell : ""),
    );
    expect(response.status()).toBe(200);
    return (await response.json()) as ResultsPage;
  }
  async function again(nameText: string, checked = true) {
    await member.goto(path);
    await name.fill(nameText);
    for (const i of [1, 2]) {
      await model(i).check();
      await version(i).check();
    }
    await member.getByLabel("Max output tokens").fill("16");
    if (checked) await rules();
    return quote(checked);
  }
  const estimate = await test.step("review four checks, the quote and shared limits", async () => {
    await rules();
    const price = await quote();
    await expect(
      member.getByRole("list", { name: "Quality checks" }).getByRole("listitem"),
    ).toHaveCount(4);
    await checkedScreens(member, info, "estimate");
    return price;
  });
  const id = await start(estimate);
  const observedJobs =
    await test.step("observe two committed rows and two in flight, then finish the matrix", async () => {
      await expect.poll(() => positions("CHECKS").length).toBe(4);
      await expect(member.getByText(/2 of 200 rows resolved/)).toBeVisible();
      const partial = (await read(id)).experiment;
      expect(partial.counts).toMatchObject({ succeeded: 2, running: 2 });
      expect(partial.cells.map((c) => c.quality?.evaluated).sort()).toEqual([0, 0, 1, 1]);
      expect(partial.open_reservations).toBe(4);
      await expect(summary.getByText(/Provisional/)).toBeVisible();
      await expect(member.getByText("Best value", { exact: true })).toHaveCount(0);
      await member.screenshot({ path: info.outputPath("checks-progress.png") });
      const jobs = verifyJobs(org, id);
      control("release-CHECKS");
      await expect(member.getByText(/200 of 200 rows resolved/)).toBeVisible({ timeout: 90_000 });
      await expect(member.getByText(/All reservations closed/)).toBeVisible();
      return jobs;
    });
  const end = (await read(id)).experiment;
  const completed = await verifyEvaluation(
    org,
    end,
    "CHECKS",
    observedJobs,
    positions("CHECKS"),
    read,
  );
  expect(calls("CHECKS")).toBe(200);
  const settled = await budget(member, org);
  expect(units(settled.available_usd)).toBe(units("0.99520"));
  await test.step("review every configuration and failed checks after reloading", async () => {
    await member.reload();
    await expect(summary).toBeVisible();
    const table = member.getByRole("table", { name: "Configurations" });
    const best = table.getByText("Best value", { exact: true });
    const minimum = member.getByRole("spinbutton", { name: "Minimum quality percent" });
    await expect(minimum).toHaveValue("85");
    await expect(table.getByRole("button", { name: /View rows for/ })).toHaveCount(4);
    await expect(best).toHaveCount(0);
    for (const cell of completed.cells) {
      const metric = cell.latency;
      if (!metric || metric.p50_ms === null) throw Error("Missing observation");
      const row = table
        .getByRole("row")
        .filter({ hasText: cell.model })
        .filter({ hasText: "· v" + String(cell.version) + " ·" });
      await expect(row).toHaveCount(1);
      await expect(row.getByText(String(metric.p50_ms) + " ms", { exact: true })).toBeVisible();
      await expect(row.getByText("50/50 observed")).toBeVisible();
    }
    const setMinimum = async (t: number) => {
      await minimum.fill(String(t));
      await minimum.press("Enter");
      await expect(member.getByRole("slider", { name: "Minimum quality" })).toHaveValue(String(t));
    };
    const requests: string[] = [];
    const watch = (request: import("@playwright/test").Request) => {
      if (new URL(request.url()).pathname.endsWith("/results")) requests.push(request.url());
    };
    member.on("request", watch);
    await setMinimum(55);
    await expect(best).toHaveCount(1);
    const winner = table
      .getByRole("row")
      .filter({ has: member.getByText("Best value", { exact: true }) });
    await expect(winner).toContainText("offline-1");
    await expect(winner).toContainText("v1");
    await checkedScreens(member, info, "complete");
    const version2 = end.cells.find((cell) => cell.version === 2);
    if (!version2) throw Error("Missing version");
    const filter = member.getByRole("combobox", { name: "Prompt version" });
    await filter.selectOption(version2.prompt_version_id);
    await expect(best).toHaveCount(0);
    await expect(member.getByText(/1 best value hidden/)).toBeVisible();
    await member.getByRole("button", { name: "Show all" }).click();
    await expect(best).toHaveCount(1);
    await setMinimum(50);
    await expect(best).toHaveCount(2);
    await expect(winner.filter({ hasText: "offline-1" })).toHaveCount(2);
    await table.getByRole("button", { name: /Nominal cost/ }).press("Enter");
    await expect(table.getByRole("columnheader", { name: /Nominal cost/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    await checkedScreens(member, info, "ties");
    await filter.selectOption(version2.prompt_version_id);
    await expect(best).toHaveCount(1);
    await expect(member.getByText(/1 best value hidden/)).toBeVisible();
    await member.getByRole("button", { name: "Show all" }).click();
    await expect(filter).toHaveValue("");
    await expect(best).toHaveCount(2);
    await setMinimum(65);
    await expect(best).toHaveCount(0);
    await expect(member.getByText(/0 meet the 65% minimum/)).toBeVisible();
    await setMinimum(55);
    await expect(best).toHaveCount(1);
    expect(new URL(member.url()).searchParams.get("promptVersion")).toBeNull();
    member.off("request", watch);
    expect(requests).toEqual([]);
    await member.reload();
    await expect(minimum).toHaveValue("55");
    await expect(filter).toHaveValue("");
    await member.screenshot({ path: info.outputPath("comparison-reload.png") });
    await expect(best).toHaveCount(1);
    await expect(table.getByRole("columnheader", { name: /Nominal cost/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    for (const cell of end.cells) {
      const button = member.getByRole("button", {
        name:
          "View rows for " +
          cell.provider +
          " / " +
          cell.model +
          " · " +
          cell.prompt_name +
          " v" +
          String(cell.version) +
          " · " +
          cell.prompt_version_id.slice(0, 8),
      });
      await button.click();
      await expect(button).toHaveAttribute("aria-pressed", "true");
      const p = cell.quality?.passed;
      if (p === undefined) throw new Error("Missing quality");
      await expect(summary.getByText(String(p * 2) + "%", { exact: true })).toHaveCount(2);
      await expect(summary.getByText("100%", { exact: true })).toBeVisible();
      const rows = member.getByRole("table", { name: "Rows" });
      await expect(rows.getByRole("button", { name: /Details for row/ })).toHaveCount(50);
      await expect(
        rows.getByText("Checks passed", { exact: true }).filter({ visible: true }),
      ).toHaveCount(p);
      await expect(
        rows.getByText("Checks failed", { exact: true }).filter({ visible: true }),
      ).toHaveCount(50 - p);
      await summary.screenshot({
        path: info.outputPath("checks-" + cell.model + "-v" + String(cell.version) + ".png"),
      });
    }
    await checkedScreens(member, info, "quality");
    const detail = member.getByRole("dialog");
    for (const [index, text] of [
      [1, "Checks passed"],
      [35, "normalized answer differs"],
      [36, "does not match the saved schema"],
      [41, "single valid JSON"],
      [50, "without returning text"],
    ] as const) {
      const button = member.getByRole("button", {
        name: "Details for row " + String(index),
        exact: true,
      });
      await button.click();
      await expect(detail).toContainText(text);
      await expect(detail.getByRole("listitem")).toHaveCount(4);
      if (index === 36) await checkedScreens(member, info, "details");
      if (index === 50) await detail.screenshot({ path: info.outputPath("checks-empty.png") });
      await member.keyboard.press("Escape");
      await expect(button).toBeFocused();
    }
    await member.getByRole("button", { name: "Back to comparison" }).click();
    await expect(table.getByRole("button", { pressed: true })).toBeFocused();
    const previous = member.url();
    expect(new URL(previous).searchParams.get("cell")).toBe(end.cells.at(-1)?.id);
    await member.getByRole("link", { name: "Back to experiments" }).click();
    await expect(member.getByRole("link", { name: title, exact: true })).toBeVisible();
    await member.goBack();
    await expect(member).toHaveURL(previous);
    await expect(minimum).toHaveValue("55");
    await expect(table.getByRole("button", { pressed: true })).toHaveCount(1);
    await member.goForward();
    await member.getByRole("link", { name: title, exact: true }).click();
    await expect(member).toHaveURL(new RegExp("/experiments/" + id + "$"));
    await expect(summary).toContainText("100%");
    expect((await read(id)).experiment).toEqual(end);
  });
  const cancelled =
    await test.step("stop two active jobs before two siblings initialize", async () => {
      control("checks-stop");
      const stopPrice = await again("Stopped evaluation");
      expect(stopPrice.fingerprint).toBe(estimate.fingerprint);
      const stopped = await start(stopPrice);
      await expect.poll(() => positions("CHECKS-STOP").length).toBe(4);
      await expect(member.getByText(/2 of 200 rows resolved/)).toBeVisible();
      await member.getByRole("button", { name: "Stop run…" }).click();
      await member
        .getByRole("alertdialog")
        .getByRole("button", { name: "Stop run", exact: true })
        .click();
      await expect(member.getByText("Stopping", { exact: true })).toBeVisible();
      const jobs = verifyJobs(org, stopped);
      control("release-CHECKS-STOP");
      await expect(member.getByText(/100 of 200 rows resolved/)).toBeVisible();
      await expect(member.getByText(/All reservations closed/)).toBeVisible();
      const run = (await read(stopped)).experiment;
      const evidence = await verifyEvaluation(
        org,
        run,
        "CHECKS-STOP",
        jobs,
        positions("CHECKS-STOP"),
        read,
      );
      expect(calls("CHECKS-STOP")).toBe(4);
      await expect(member.getByText("Best value", { exact: true })).toHaveCount(0);
      await checkedScreens(member, info, "cancelled");
      for (const cell of run.cells) {
        await member
          .getByRole("button", {
            name:
              "View rows for " +
              cell.provider +
              " / " +
              cell.model +
              " · " +
              cell.prompt_name +
              " v" +
              String(cell.version) +
              " · " +
              cell.prompt_version_id.slice(0, 8),
          })
          .click();
        await expect(summary).toContainText(cell.unstarted_rows ? "N/A" : "100%");
        await expect(
          summary.getByText(cell.unstarted_rows ? "0%" : "4%", { exact: true }),
        ).toHaveCount(2);
      }
      await member.getByRole("link", { name: "Back to experiments" }).click();
      await expect(member.getByRole("link", { name: "Stopped evaluation" })).toBeVisible();
      await expect(member.getByText(/100 never started/)).toBeVisible();
      await member.screenshot({ path: info.outputPath("checks-history.png") });
      return evidence;
    });
  const baseline =
    await test.step("repeat identical cells and answers with no checks", async () => {
      control("checks-control");
      const controlPrice = await again("Unchecked control", false);
      expect(controlPrice.fingerprint).not.toBe(estimate.fingerprint);
      expect({ ...controlPrice, fingerprint: estimate.fingerprint }).toEqual(estimate);
      const unchecked = await start(controlPrice, false);
      await expect.poll(() => positions("CHECKS-BASE").length).toBe(4);
      const jobs = verifyJobs(org, unchecked);
      control("release-CHECKS-BASE");
      await expect(member.getByText(/200 of 200 rows resolved/)).toBeVisible({ timeout: 90_000 });
      await expect(member.getByText(/coverage and pass rate are N\/A/)).toBeVisible();
      const evidence = await verifyEvaluation(
        org,
        (await read(unchecked)).experiment,
        "CHECKS-BASE",
        jobs,
        positions("CHECKS-BASE"),
        read,
      );
      expect(calls("CHECKS-BASE")).toBe(200);
      await member.screenshot({ path: info.outputPath("checks-unchecked.png") });
      return evidence;
    });
  expect(problems).toEqual([]);
  expect(keyGets() - before).toBe(1);
  writeFileSync(
    info.outputPath("checks-evidence.json"),
    JSON.stringify(
      {
        versions: versions.map((v) => v.version.version),
        baseCalls: estimate.base_calls,
        maxCalls: estimate.max_calls,
        maxTokens: estimate.max_tokens,
        keyGets: keyGets() - before,
        unexpectedBrowserMessages: problems.length,
        afterMainAvailable: settled.available_usd,
        completed,
        cancelled,
        baseline,
      },
      null,
      2,
    ),
  );
});

test("trade-off changes the recommended model at the inclusive quality boundary", async ({
  browser,
}, info) => {
  createFixtureOwner();
  const member = await (await browser.newContext()).newPage();
  const password = env("E2E_OWNER_PASSWORD");
  await signIn(member, env("E2E_OWNER_EMAIL"), password);
  const org = (await session(member)).organizations[0]?.id;
  if (!org) throw Error("Missing fixture organization");
  const api = "/api/orgs/" + org;
  control("matrix-ready");
  control("trade-ready");
  const key = await unsafe(member, api + "/provider-keys", "POST", {
    provider: "groq",
    api_key: "offline-only-financial-browser-key",
  });
  expect(key.status()).toBe(201);
  const saved = (await key.json()) as { id: string; revision: number };
  control("admission.json", JSON.stringify([org, saved.id, saved.revision]));
  expect(
    (
      await unsafe(member, api + "/budget", "PUT", {
        operation_id: crypto.randomUUID(),
        amount_usd: "1",
      })
    ).status(),
  ).toBe(200);
  const project = await unsafe(member, api + "/projects", "POST", { name: "Quality trade-off" });
  expect(project.status()).toBe(201);
  const base = api + "/projects/" + ((await project.json()) as { id: string }).id;
  const data = await unsafe(member, base + "/datasets", "POST", {
    name: "Ten questions",
    items: Array.from({ length: 10 }, (_, i) => ({
      q: "0" + String(i),
      expected: '{"a":"YES"}',
      needle: "YES",
    })),
  });
  expect(data.status()).toBe(201);
  const prompt = await unsafe(member, base + "/prompts", "POST", {
    name: "Answer",
    user_template: "TRADE {{q}}",
  });
  expect(prompt.status()).toBe(201);
  const version = ((await prompt.json()) as PromptOut).version;
  const selection = {
    dataset_id: ((await data.json()) as { id: string }).id,
    models: ["offline-1", "offline-2"].map((model) => ({ provider: "groq", model })),
    max_output_tokens: 16,
    prompt_version_ids: [version.id],
    checks: RULES,
  };
  const quote = await unsafe(member, base + "/experiments/estimate", "POST", selection);
  expect(quote.status()).toBe(200);
  const estimate = (await quote.json()) as EstimateOut;
  expect(estimate.base_calls).toBe(20);
  const id = crypto.randomUUID();
  const launch = await unsafe(member, base + "/experiments", "POST", {
    ...selection,
    id,
    name: "Quality trade-off",
    estimate_fingerprint: estimate.fingerprint,
  });
  expect(launch.status()).toBe(201);
  await member.goto(api.slice(4) + "/experiments/" + id);
  await expect(member.getByText(/20 of 20 rows resolved/)).toBeVisible({ timeout: 30000 });
  const result = await member.request.get(api + "/experiments/" + id + "/results");
  expect(result.ok()).toBe(true);
  const page = (await result.json()) as ResultsPage;
  const evidence = verifyTrade(org, page);
  expect(positions("TRADE")).toEqual(
    [1, 2].flatMap((model) =>
      Array.from({ length: 10 }, (_, i) => String(model) + " 1 " + String(i)),
    ),
  );
  const table = member.getByRole("table", { name: "Configurations" });
  const minimum = member.getByRole("spinbutton", { name: "Minimum quality percent" });
  await expect(minimum).toHaveValue("85");
  const decisions = [];
  for (const [threshold, model] of [
    [85, "offline-2"],
    [60, "offline-1"],
    [61, "offline-2"],
    [90, "offline-2"],
    [91, null],
  ] as const) {
    if (threshold !== 85) {
      await minimum.fill(String(threshold));
      await minimum.press("Enter");
    }
    await expect(member.getByRole("slider", { name: "Minimum quality" })).toHaveValue(
      String(threshold),
    );
    const winner = table
      .getByRole("row")
      .filter({ has: member.getByText("Best value", { exact: true }) });
    await expect(winner).toHaveCount(model ? 1 : 0);
    if (model) await expect(winner).toContainText(model);
    else await expect(member.getByText(/0 meet the 91% minimum/)).toBeVisible();
    decisions.push({ threshold, model });
    await member.screenshot({ path: info.outputPath("trade-" + String(threshold) + ".png") });
  }
  expect(calls("TRADE")).toBe(20);
  writeFileSync(
    info.outputPath("trade-evidence.json"),
    JSON.stringify({ ...evidence, decisions, calls: calls("TRADE") }, null, 2),
  );
});

test("twelve configurations fit the viewport and navigate a single page at a time", async ({
  browser,
}, info) => {
  createFixtureOwner();
  const member = await (await browser.newContext()).newPage();
  await signIn(member, env("E2E_OWNER_EMAIL"), env("E2E_OWNER_PASSWORD"));
  const org = (await session(member)).organizations[0]?.id;
  if (!org) throw Error("Missing test organization");
  const api = "/api/orgs/" + org;
  async function create(path: string, body: unknown) {
    const reply = await unsafe(member, path, "POST", body);
    expect(reply.status()).toBe(201);
    return (await reply.json()) as { id: string; version?: { id: string } };
  }
  const project = await create(api + "/projects", { name: "Many configurations" });
  const base = api + "/projects/" + project.id;
  const dataset = await create(base + "/datasets", {
    name: "One question",
    items: [{ q: "question" }],
  });
  const prompts = [];
  for (let i = 0; i < 12; i++) {
    const prompt = await create(base + "/prompts", {
      name: "Translation-" + String(i).padStart(2, "0") + "-" + "long".repeat(19),
      user_template: "Version " + String(i) + " {{q}}",
    });
    if (!prompt.version) throw Error("Missing version");
    prompts.push(prompt.version.id);
  }
  const run = await create(base + "/experiments", {
    name: "Twelve configurations",
    id: crypto.randomUUID(),
    dataset_id: dataset.id,
    models: [{ provider: "fake", model: "fake" }],
    prompt_version_ids: prompts,
    max_output_tokens: 16,
    checks: [{ kind: "json_valid" }],
  });
  const url = api + "/experiments/" + run.id + "/results";
  await expect
    .poll(
      async () => ((await (await member.request.get(url)).json()) as ResultsPage).experiment.status,
      { timeout: 30000 },
    )
    .toBe("completed");
  const requests: string[] = [];
  member.on("request", (request) => {
    const target = new URL(request.url());
    if (target.pathname === url) requests.push(target.search);
  });
  await member.goto(api.slice(4) + "/experiments/" + run.id);
  const table = member.getByRole("table", { name: "Configurations" });
  await expect(table.getByRole("button", { name: /View rows for/ })).toHaveCount(12);
  await expect(table.getByText("Local simulation", { exact: false })).toHaveCount(12);
  await expect(table.getByText("Best value", { exact: true })).toHaveCount(0);
  for (const [width, theme] of [
    [1440, "light"],
    [1024, "dark"],
    [768, "light"],
    [320, "dark"],
  ] as const) {
    await member.setViewportSize({ width, height: 1080 });
    await member.emulateMedia({ colorScheme: theme });
    await expect(table).toBeVisible();
    expect(await member.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    await member.screenshot({ path: info.outputPath("wide-" + String(width) + ".png") });
  }
  expect(requests).toHaveLength(1);
  expect(new URLSearchParams(requests[0]).get("limit")).toBe("50");
  const mobileSort = member.getByRole("combobox", { name: "Sort configurations" });
  await mobileSort.selectOption("latency-asc");
  await expect(mobileSort).toHaveValue("latency-asc");
  const action = table.getByRole("button", { pressed: false }).first();
  const label = await action.getAttribute("aria-label");
  if (!label) throw Error("Missing row label");
  await action.focus();
  await action.press("Enter");
  await expect(member.getByRole("heading", { name: /fake \/ fake/ })).toBeFocused();
  await member.getByRole("button", { name: "Back to comparison" }).press("Enter");
  await expect(table.getByRole("button", { name: label })).toBeFocused();
  expect(requests).toHaveLength(2);
});
