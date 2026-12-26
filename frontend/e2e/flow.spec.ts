import { expect, test, Page } from "@playwright/test";
import path from "path";

const FX = path.resolve(__dirname, "../../fixtures/files");
const f = (n: string) => path.join(FX, n);
const FILES = ["acme_inv0042_a.pdf", "acme_inv0042_excel_mismatch.xlsx", "corrupt.pdf", "fake_image.png"].map(f);

async function login(page: Page, user: string, pw: string) {
  await page.goto("/login");
  await page.getByLabel("Username").fill(user);
  await page.getByLabel("Password").fill(pw);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Upload documents" })).toBeVisible();
}

test.describe.serial("document intelligence workflow", () => {
  let page: Page;
  let pdfUrl = "";
  test.beforeAll(async ({ browser }) => { page = await (await browser.newContext({ recordVideo: { dir: "test-results/video", size: { width: 1280, height: 800 } } })).newPage(); });
  test.afterAll(async () => { await page.context().close(); });

  test("unauthenticated users are sent to sign in; bad password rejected", async () => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/login/);
    await page.getByLabel("Username").fill("demo"); await page.getByLabel("Password").fill("wrong");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.locator(".alert.err")).toContainText(/invalid/i);
  });

  test("upload a mixed batch: per-file results and progress", async () => {
    await login(page, "demo", process.env.DEMO_PASSWORD || "demo12345");
    await page.locator("#file").setInputFiles(FILES);
    await expect(page.getByText("Last upload: 3 accepted, 1 rejected")).toBeVisible();
    await expect(page.locator(".card", { hasText: "Last upload" }).getByRole("row", { name: /fake_image\.png/ })).toContainText(/unsupported|unrecognized/i);
    const batch = page.locator(".card", { hasText: "Batch progress" });
    await expect(batch.getByRole("row", { name: /acme_inv0042_a\.pdf/ })).toBeVisible();
    // processing finishes: PDF completes, corrupt file fails with a readable reason, valid siblings unaffected
    await expect(batch.getByRole("row", { name: /acme_inv0042_a\.pdf/ }).locator(".badge").first()).toHaveText("completed", { timeout: 180_000 });
    await expect(batch.getByRole("row", { name: /acme_inv0042_excel_mismatch\.xlsx/ }).locator(".badge").first()).toHaveText("completed", { timeout: 120_000 });
    await expect(batch.getByRole("row", { name: /corrupt\.pdf/ })).toContainText(/corrupt or unreadable/i, { timeout: 60_000 });
  });

  test("inspect extraction, see validation, correct values", async () => {
    await page.locator(".card", { hasText: "Batch progress" }).getByRole("link", { name: "acme_inv0042_a.pdf" }).click();
    await expect(page.getByLabel("Invoice number")).toHaveValue("INV-0042");
    await expect(page.getByLabel("Total", { exact: true })).toHaveValue("110.00");
    await expect(page.getByAltText(/Page 1 of acme_inv0042_a\.pdf/)).toBeVisible();
    pdfUrl = page.url();
    // invalid value is rejected near the field
    await page.getByLabel("Total", { exact: true }).fill("abc");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.locator("#m-total")).toContainText(/not a valid number/i);
    // wrong total -> validation error appears; restoring clears it; audit history records both edits
    await page.getByLabel("Total", { exact: true }).fill("111.00");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
    await expect(page.locator("#m-total")).toContainText(/subtotal 100\.00 \+ tax 10\.00/i);
    await page.getByLabel("Total", { exact: true }).fill("110.00");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "Audit history" })).toContainText("111.00");
    await expect(page.locator(".card", { hasText: "Audit history" })).toContainText("demo");
    // clicking a source reference reveals the page
    await page.getByRole("button", { name: /source p1/ }).first().click();
    await expect(page.getByAltText(/Page 1/)).toBeVisible();
  });

  test("search: keyword and semantic", async () => {
    await page.getByRole("link", { name: "Search" }).click();
    await page.getByLabel("Query").fill("INV-0042");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(page.getByRole("link", { name: /acme_inv0042/ }).first()).toBeVisible();
    await page.getByLabel("Mode").selectOption("semantic");
    await page.getByLabel("Query").fill("Acme steel bracket invoice");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(page.getByRole("link", { name: /acme_inv0042|sheet|multi/ }).first()).toBeVisible();
    await page.getByLabel("Query").fill("zzzz-no-such-thing-qqqq");
    await page.getByLabel("Mode").selectOption("keyword");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(page.getByText("No matching documents.")).toBeVisible();
  });

  test("compare PDF with Excel: discrepancy with both source locations", async () => {
    await page.getByRole("link", { name: "Compare", exact: true }).click();
    const pick = async (label: string, re: RegExp) => {
      const sel = page.getByLabel(label);
      const val = await sel.locator("option", { hasText: re }).first().getAttribute("value");
      await sel.selectOption(val!);
    };
    await pick("Left source", /acme_inv0042_a\.pdf/);
    await pick("Right source", /acme_inv0042_excel_mismatch\.xlsx/);
    await page.getByRole("button", { name: "Start comparison" }).click();
    await expect(page.locator(".badge", { hasText: "mismatched" }).first()).toBeVisible({ timeout: 60_000 });
    const row = page.getByRole("row", { name: /^total/ });
    await expect(row).toContainText("110.00"); await expect(row).toContainText("115.00");
    await expect(row).toContainText("5.00 USD"); await expect(row).toContainText(/p1/); await expect(row).toContainText(/Invoices!K2/);
  });

  test("compare PDF with an unrelated supplier: not silently matched", async () => {
    // upload the unrelated PDF, then compare
    await page.getByRole("link", { name: "Upload" }).click();
    await page.locator("#file").setInputFiles(f("unrelated_inv0042.pdf"));
    await expect(page.locator(".card", { hasText: "Batch progress" }).getByRole("row", { name: /unrelated/ }).locator(".badge").first()).toHaveText("completed", { timeout: 180_000 });
    await page.getByRole("link", { name: "Compare", exact: true }).click();
    const pick = async (label: string, re: RegExp) => { const s = page.getByLabel(label); await s.selectOption((await s.locator("option", { hasText: re }).first().getAttribute("value"))!); };
    await pick("Left source", /acme_inv0042_a\.pdf/); await pick("Right source", /unrelated_inv0042\.pdf/);
    await page.getByRole("button", { name: "Start comparison" }).click();
    await expect(page.getByText(/different supplier; not matched/i)).toBeVisible({ timeout: 60_000 });
    await expect(page.locator(".badge", { hasText: /^matched$/ })).toHaveCount(0);
  });

  test("retry a failed job", async () => {
    await page.getByRole("link", { name: "Upload" }).click();
    await page.getByLabel("File name").fill("corrupt.pdf");
    await page.getByRole("button", { name: "Apply" }).click();
    await page.getByRole("link", { name: "corrupt.pdf" }).first().click();
    await expect(page.getByText(/corrupt or unreadable/i).first()).toBeVisible();
    const retry = page.waitForResponse((r) => r.url().includes("/retry") && r.request().method() === "POST");
    await page.getByRole("button", { name: "Retry processing" }).click();
    expect((await retry).status()).toBe(202);
    await expect(page.getByText(/corrupt or unreadable/i).first()).toBeVisible({ timeout: 30_000 });
  });

  test("review queue lists records needing attention", async () => {
    await page.getByRole("link", { name: "Review queue" }).click();
    await expect(page.getByRole("heading", { name: "Review queue" })).toBeVisible();
    await expect(page.getByRole("table").or(page.getByText("Nothing waiting for review."))).toBeVisible();
  });

  test("another user cannot see or open the first user's documents", async () => {
    await page.getByRole("button", { name: "Sign out" }).click();
    await login(page, "other", process.env.OTHER_PASSWORD || "other12345");
    await expect(page.getByText("No documents match. Upload files above.")).toBeVisible();
    await page.goto(new URL(pdfUrl).pathname);
    await expect(page.locator(".alert.err")).toContainText(/not found/i);
  });
});

test.describe("sign up", () => {
  test("a new user can create an account, is signed in, and bad input is explained", async ({ page }) => {
    const name = `e2e_${Date.now() % 1_000_000_000}`;
    await page.goto("/signup");
    await page.getByLabel("Username").fill(name);
    await page.getByLabel("Password", { exact: true }).fill("short");
    await page.getByLabel("Confirm password").fill("short");
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.locator(".field-err")).toContainText(/too short|at least 10/i);
    await page.getByLabel("Password", { exact: true }).fill("e2e-passphrase-2026");
    await page.getByLabel("Confirm password").fill("e2e-passphrase-2026");
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("heading", { name: "Upload documents" })).toBeVisible();
    await expect(page.getByText(name)).toBeVisible();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.getByLabel("Username").fill(name);
    await page.getByLabel("Password").fill("e2e-passphrase-2026");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { name: "Upload documents" })).toBeVisible();
  });
});
