import { expect, test } from "@playwright/test";
import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";

const createArchive = `
from io import BytesIO
from sys import stdin, stdout
from zipfile import ZipFile

buffer = BytesIO()
with ZipFile(buffer, "w") as archive:
    archive.writestr("shipping.py", stdin.read())
stdout.buffer.write(buffer.getvalue())
`;

test("indexes the sample, answers with a source link, and displays the architecture", async ({ page }) => {
  await page.goto("/");
  const sample = page.locator("article").filter({ hasText: "Meridian Commerce" });
  await expect(sample.getByText("Indexed", { exact: true })).toBeVisible({ timeout: 35_000 });
  await sample.getByRole("link", { name: /Meridian Commerce/ }).click();
  await expect(page.getByRole("complementary", { name: "Repository explorer" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Source viewer" })).toBeVisible();

  const answerResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/api/chat"),
  );
  const prompt = page.getByRole("textbox", { name: /ask|question/i });
  await prompt.fill("How does create_order reserve stock?");
  await prompt.press("Enter");
  expect((await answerResponse).ok()).toBeTruthy();
  const citation = page.getByRole("button", { name: /open source|citation/i }).first();
  await expect(citation).toBeVisible({ timeout: 20_000 });
  await citation.click();
  await expect(page.locator(".monaco-editor").first()).toBeVisible();
  await expect(page.locator(".workspace-code-highlight").first()).toBeVisible();

  await page.getByRole("button", { name: /^Architecture$/i }).click();
  const node = page.locator(".react-flow__node").first();
  await expect(node).toBeVisible();
  await node.click();
  await page.getByRole("button", { name: "Open source", exact: true }).click();
  await expect(page.getByRole("region", { name: "Source viewer" })).toBeVisible();
});

test("registers, imports a ZIP, and signs back in with the indexed repository", async ({ page }) => {
  const email = `developer-${randomUUID()}@example.com`;
  const password = "Local-e2e-fixture-2026!";
  const name = "Shipping calculator";
  const archive = spawnSync("../backend/.venv/bin/python", ["-c", createArchive], {
    input: "def shipping_cost(weight):\n    return max(5, weight * 2)\n",
  });
  expect(archive.status).toBe(0);

  await page.goto("/register");
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/$/);

  await page.getByRole("button", { name: "Import repository", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "Import repository" });
  await dialog.getByRole("button", { name: "ZIP upload" }).click();
  await dialog.locator('input[type="file"]').setInputFiles({
    name: "shipping.zip",
    mimeType: "application/zip",
    buffer: archive.stdout,
  });
  await dialog.getByRole("textbox", { name: /Display name/ }).fill(name);
  await dialog.getByRole("button", { name: "Import and index" }).click();
  await expect(dialog).toBeHidden();

  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.locator(".workspace-index-badge")).toHaveText("Indexed", { timeout: 30_000 });
  await expect(page.getByRole("button", { name: "shipping.py", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Back to dashboard" }).click();
  const repository = page.locator("article").filter({ hasText: name });
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to CodeAtlas" })).toBeVisible();
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(repository.getByRole("link", { name: new RegExp(name) })).toBeVisible();
});
