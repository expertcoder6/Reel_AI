import { expect, test } from "@playwright/test";

// Requires the running stack in mock mode: docker compose up --build
test("prompt to downloadable MP4", async ({ page }) => {
  await page.goto("/projects/new");
  await page.getByLabel("Project title").fill("E2E coffee");
  await page.getByLabel("Prompt", { exact: true }).fill("A short coffee advert");
  await page.getByLabel(/Duration/).fill("8");
  await page.getByRole("button", { name: "Generate storyboard" }).click();
  await page.getByRole("button", { name: "Approve storyboard" }).click({ timeout: 60_000 });
  await expect(page.getByTestId("final-video")).toBeVisible({ timeout: 180_000 });
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download MP4" }).click();
  expect((await download).suggestedFilename()).toContain(".mp4");
});
