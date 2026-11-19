import { expect, type Page, test } from "@playwright/test";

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

test("stage 1: invitation, project and dataset; nothing scrolls sideways on a phone", async ({
  browser,
}) => {
  const run = env("E2E_RUN");
  const ownerEmail = env("E2E_OWNER_EMAIL");
  const ownerPassword = env("E2E_OWNER_PASSWORD");
  const guestEmail = `guest-${run}@example.com`;
  const guestPassword = `guest-${run}-${ownerPassword.slice(0, 8)}`;
  const projectName = `Support answers ${run}`;
  const datasetName = `Tickets ${run}`;

  const owner = await (await browser.newContext({ viewport: DESKTOP })).newPage();
  let link = "";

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
    await owner.getByRole("link", { name: projectName }).click();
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
    await row.getByRole("link", { name: datasetName }).click();
    await expect(owner.getByRole("heading", { name: datasetName, level: 1 })).toBeVisible();
    for (const { question } of ROWS) {
      await expect(owner.getByRole("cell", { name: question, exact: true })).toBeVisible();
    }
  });

  await test.step("on a 375 px phone no screen scrolls sideways", async () => {
    const datasetUrl = owner.url();
    const projectUrl = datasetUrl.replace(/\/datasets\/[^/]+$/, "");
    const orgUrl = projectUrl.replace(/\/projects\/[^/]+$/, "");
    await owner.setViewportSize(PHONE);

    // Each page is measured once its own content is there, not while it still says Loading.
    const pages: [string, string, () => Promise<void>][] = [
      [
        `${orgUrl}/projects`,
        "Projects",
        () => expect(owner.getByRole("link", { name: projectName })).toBeVisible(),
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
        () => expect(owner.getByRole("link", { name: datasetName })).toBeVisible(),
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

  await owner.context().close();
});
