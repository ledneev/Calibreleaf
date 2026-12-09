import { expect, type Page, test } from "@playwright/test";

const TEST_KEY = "local-e2e-synthetic-groq-valid";
const TIMEOUT_KEY = "local-e2e-synthetic-groq-timeout";
const REJECTED_KEY = "local-e2e-synthetic-groq-rejected";
const DESKTOP = { width: 1280, height: 800 };
const PHONE = { width: 375, height: 740 };

function setting(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error("Missing browser test setting " + name);
  return value;
}

async function navigate(page: Page, name: string) {
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name }).click();
}

async function enterKey(page: Page, action: "Add Groq key" | "Replace", value: string) {
  await page.getByRole("button", { name: action, exact: true }).click();
  const field = page.getByLabel("Groq API key");
  await expect(field).toBeFocused();
  await expect(field).toHaveAttribute("type", "text");
  await expect(field).toHaveAttribute("autocomplete", "off");
  await expect(field).toHaveCSS("-webkit-text-security", "disc");
  await field.fill(value);
  await page.getByRole("button", { name: "Save key" }).click();
}

test("Groq keys through the real API and PostgreSQL", async ({ browser }, testInfo) => {
  test.setTimeout(120_000);
  const owner = await (await browser.newContext({ viewport: DESKTOP })).newPage();
  const pageErrors: string[] = [];
  owner.on("pageerror", (error) => pageErrors.push(error.message));
  const email = setting("E2E_OWNER_EMAIL");
  const password = setting("E2E_OWNER_PASSWORD");
  const memberEmail = "byok-member-" + setting("E2E_RUN") + "@example.com";

  await owner.goto("/sign-in");
  await owner.getByLabel("E-mail").fill(email);
  await owner.getByLabel("Password").fill(password);
  await owner.getByRole("button", { name: "Sign in" }).click();
  await expect(owner.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();

  await test.step("add and verify the key without leaving its value on the page", async () => {
    await navigate(owner, "Provider keys");
    await expect(owner.getByText("No provider keys have been added.")).toBeVisible();
    await enterKey(owner, "Add Groq key", TEST_KEY);
    await expect(owner.getByText("Groq API key saved.")).toBeVisible();
    const heading = owner.getByRole("heading", { name: "Provider keys", level: 1 });
    await expect(heading).toBeFocused();
    await expect(heading).toHaveCSS("outline-style", "solid");
    await expect(owner.getByText("Valid", { exact: true }).filter({ visible: true })).toBeVisible();
    await expect(owner.getByText(TEST_KEY, { exact: false })).toHaveCount(0);
    await owner.screenshot({ path: testInfo.outputPath("provider-keys-light-desktop.png") });
    await owner.emulateMedia({ colorScheme: "dark" });
    await owner.screenshot({ path: testInfo.outputPath("provider-keys-dark-desktop.png") });
    await owner.emulateMedia({ colorScheme: "light" });
    await owner.setViewportSize(PHONE);
    await owner.screenshot({ path: testInfo.outputPath("provider-keys-light-phone.png") });
    await owner.setViewportSize(DESKTOP);
  });

  await test.step("replace with a timed-out check and reject a bad replacement", async () => {
    await enterKey(owner, "Replace", TIMEOUT_KEY);
    await expect(
      owner.getByText("Unverified", { exact: true }).filter({ visible: true }),
    ).toBeVisible();
    await enterKey(owner, "Replace", REJECTED_KEY);
    await expect(
      owner.getByText("Groq rejected this API key. Check it and try again."),
    ).toBeVisible();
    await expect(owner.getByLabel("Groq API key")).toHaveValue("");
    await owner.keyboard.press("Escape");
    await expect(owner.getByRole("button", { name: "Replace", exact: true })).toBeFocused();
    await owner.reload();
    await expect(
      owner.getByText("Unverified", { exact: true }).filter({ visible: true }),
    ).toBeVisible();
  });

  await test.step("show member metadata and protect manager controls", async () => {
    await navigate(owner, "Members");
    await owner.getByRole("button", { name: "Invite…" }).click();
    const invitation = owner.getByRole("dialog", { name: "Invite to the organization" });
    await invitation.getByLabel("E-mail").fill(memberEmail);
    await invitation.getByRole("button", { name: "Create invitation" }).click();
    const link = invitation.getByLabel("Invitation link");
    await expect(link).toHaveValue(/#token=/);

    const member = await (
      await browser.newContext({ viewport: PHONE, colorScheme: "dark" })
    ).newPage();
    await member.goto(await link.inputValue());
    await member.getByRole("radio", { name: "Set a password" }).click();
    await member.getByLabel("E-mail").fill(memberEmail);
    await member.getByLabel("Password").fill("member-" + password);
    await member.getByRole("button", { name: "Create account and join" }).click();
    await expect(member.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
    await member.getByRole("button", { name: "Open navigation" }).click();
    await navigate(member, "Provider keys");
    await expect(
      member.getByText("Unverified", { exact: true }).filter({ visible: true }),
    ).toBeVisible();
    await expect(member.getByRole("button", { name: "Replace", exact: true })).toHaveCount(0);
    await expect(member.getByRole("button", { name: "Remove", exact: true })).toHaveCount(0);
    await expect(member.getByText(/••••/)).toHaveCount(0);
    const fits = await member.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    expect(fits).toBe(true);
    await member.screenshot({ path: testInfo.outputPath("provider-keys-dark-phone-member.png") });
    await member.context().close();
    await invitation.getByRole("button", { name: "Done" }).click();
  });

  await test.step("remove the key after confirmation", async () => {
    await navigate(owner, "Provider keys");
    await owner.setViewportSize(PHONE);
    await owner.emulateMedia({ colorScheme: "dark" });
    await expect(
      owner.getByText("Unverified", { exact: true }).filter({ visible: true }),
    ).toBeVisible();
    expect(await owner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await owner.screenshot({ path: testInfo.outputPath("provider-keys-dark-phone-manager.png") });
    await owner.getByRole("button", { name: "Remove", exact: true }).click();
    const dialog = owner.getByRole("alertdialog", { name: "Remove Groq key?" });
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await dialog.getByRole("button", { name: "Remove key" }).click();
    await expect(owner.getByText("No provider keys have been added.")).toBeVisible();
    await expect(owner.getByText("Groq API key removed.")).toBeVisible();
    const heading = owner.getByRole("heading", { name: "Provider keys", level: 1 });
    await expect(heading).toBeFocused();
    await expect(heading).toHaveCSS("outline-style", "solid");
  });
  expect(pageErrors).toEqual([]);
  await owner.context().close();
});
