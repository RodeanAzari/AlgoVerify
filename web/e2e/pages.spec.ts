// Every page, at desktop and phone widths (docs/05): it renders, never scrolls sideways,
// carries the disclaimer, and passes an automated accessibility check.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { progressUrl } from "../lib/run-progress";

const DISCLAIMER = "All results are hypothetical and do not predict future performance.";

async function check(page: Page, path: string) {
  const response = await page.goto(path);
  expect(response?.status(), path).toBe(200);
  await expect(page.getByText(DISCLAIMER)).toBeVisible();
  const sideways = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(sideways, `${path} scrolls sideways`).toBeLessThanOrEqual(0);
  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  const serious = axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(
    serious.map((v) => `${v.id}: ${v.nodes[0]?.target.join(" ")}`),
    path,
  ).toEqual([]);
}

/** Paths to every page, found by following the app's own links from the lists. */
async function paths(page: Page): Promise<string[]> {
  await page.goto("/app/strategies");
  const hrefs = async (selector: string) =>
    page.locator(selector).evaluateAll((as) => as.map((a) => a.getAttribute("href") ?? ""));
  const ledger = (await hrefs('a[href^="/app/ledger?strategy="]'))[0];
  const report = (await hrefs('a[href*="/trials/"]'))[0];
  await page.goto("/app/research");
  const research = (await hrefs('a[href^="/app/research/"]'))[0];
  await page.goto("/app/optimiser");
  const sweep = (await hrefs('a[href^="/app/optimiser/"]'))[0];
  const found = [ledger, report, research, sweep].filter((p): p is string => !!p);
  return [
    "/app",
    "/app/strategies",
    "/app/research",
    "/app/optimiser",
    "/app/ledger",
    "/app/portfolio",
    ...found,
  ];
}

test("every page renders, fits and passes the accessibility check", async ({ page }) => {
  const all = await paths(page);
  expect(all.length, "the sample database should have a ledger, report, run and sweep").toBe(10);
  for (const path of all) await check(page, path);
});

test("an unknown id is a 404 page, not an error", async ({ page }) => {
  for (const path of [
    "/app/optimiser/no-such-sweep",
    "/app/strategies/nope/trials/1",
    "/app/research/a%20b",
    "/app/ledger?strategy=nope",
    "/app/portfolio?member=no-such-run",
    "/app/runs/no-such-run",
  ]) {
    // prettier-ignore
    const response = await page.goto(path);
    expect(response?.status(), path).toBe(404);
  }
});

test("the phone menu opens and closes", async ({ page, isMobile }, info) => {
  test.skip(info.project.name !== "phone", "the menu button shows on phones only");
  void isMobile;
  await page.goto("/app/strategies");
  const menu = page.getByRole("button", { name: "Menu" });
  const ledger = page.getByRole("link", { name: /Research ledger/ });
  await expect(ledger).toBeHidden();
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await expect(ledger).toBeVisible();
  await menu.click();
  await expect(ledger).toBeHidden();
});

test("the viewer sends no-store and no framing", async ({ request }) => {
  const response = await request.get("/app/strategies");
  expect(response.headers()["cache-control"]).toContain("no-store");
  expect(response.headers()["x-frame-options"]).toBe("DENY");
  expect(response.headers()["x-powered-by"]).toBeUndefined();
});

test("a portfolio that can't be built says why, on a page that still fits", async ({ page }) => {
  await check(page, "/app/portfolio?member=a&weight=0&weight=1");
  await expect(page.getByText("one weight per member, or none")).toBeVisible();
});

test("the portfolio shows its members and the sidebar links to it", async ({ page }) => {
  await page.goto("/app/strategies");
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) await menu.click(); // phones: the sidebar is a drawer
  await page.getByRole("link", { name: "Portfolio" }).first().click();
  await expect(page).toHaveURL(/\/app\/portfolio$/);
  await expect(page.getByRole("heading", { name: "Portfolio", level: 1 })).toBeVisible();
  await expect(
    page.getByRole("img", { name: /Combined equity at the stated weights/ }),
  ).toBeVisible();
  await expect(page.getByText("Reported for your decision.")).toBeVisible();
});

// The paper-trading page reads its own server in live/ (decision 0058), which the e2e
// stack does not start: the page must still render, fit and pass, and say how to start it.
// With the server running it shows the deployments instead; either way it is reachable
// from the sidebar.
test("the paper-trading page renders whether or not its server runs", async ({ page }) => {
  await page.goto("/app/strategies");
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) await menu.click(); // the phone's drawer
  await expect(page.getByRole("link", { name: "Paper trading" })).toHaveAttribute(
    "href",
    "/app/paper",
  );
  await check(page, "/app/paper");
  await expect(page.getByRole("heading", { level: 1, name: /Paper trading/ })).toBeVisible();
  await expect(
    page
      .getByText("AlgoVerify never trades real money.", { exact: false })
      .or(page.getByText("make live-viewer"))
      .first(),
  ).toBeVisible();
});

test("a trial's live page renders, and the route it refreshes from answers", async ({
  page,
  request,
}) => {
  // The page asks progressUrl every few seconds while a run goes on (decision 0068).
  const api = "http://127.0.0.1:8000";
  const strategies = (await (await request.get(`${api}/api/strategies`)).json()) as {
    latest_gated: { run_id: string } | null;
  }[];
  const runId = strategies.find((s) => s.latest_gated)?.latest_gated?.run_id;
  expect(runId, "the sample database should have a gated trial").toBeTruthy();
  await check(page, `/app/runs/${runId}`);
  const response = await request.get(progressUrl(runId ?? ""));
  expect(response.status()).toBe(200);
  expect(((await response.json()) as { run_id: string }).run_id).toBe(runId);
  expect((await request.get(progressUrl("no-such-run"))).status()).toBe(404);
});
