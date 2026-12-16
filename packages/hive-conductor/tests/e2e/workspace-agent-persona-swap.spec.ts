/**
 * Workspace Agent persona swap control (#2277) — behavioral UI wiring.
 *
 * Drives the shipped SPA's `WorkspaceAgentPersonaControl` over the same
 * `/v1/workspaces/{id}/agent` door the API route and the Agent tool use, so
 * UI/API parity is proven in a browser, not only by static call-site gates.
 * The workspace seam is stubbed (the workspace-agent-dock pattern): a live
 * hive has no deterministic Workspace for the session account, while the
 * control must be proven against exactly the shapes the backend serves.
 *
 * The default Workspace persona (`personal`, services/default_workspace.py)
 * is deliberately not a shipped persona template, so its
 * `persona-templates/{id}/agents` options read 404s. The control must still
 * load the Agent row and stay usable — current persona visible and truthful —
 * instead of dying on the rejected options read with a dead <select>.
 */
import { expect, test, type Page } from "@playwright/test";
import { loginAsAdmin, setupIfNeeded } from "./session";

const WS_ID = "ws-persona-e2e";
const AGENT_ID = `workspace-agent:${WS_ID}`;
const CREATED_AT = "2026-11-28T00:00:00.000Z";

const AGENT_ROW = {
  workspace_id: WS_ID,
  workspace_agent_id: AGENT_ID,
  persona_template_id: "program_manager",
  created_at: CREATED_AT,
};

type MemberRole = "owner" | "viewer";

async function loginSeeded(page: Page) {
  await page.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  await setupIfNeeded(page);
  await loginAsAdmin(page);
}

/**
 * The persona-control seam: one Workspace the session account holds `role`
 * on, whose persona template's options serve `optionsStatus`/`optionsBody`
 * (`404` is exactly what the default Workspace's `personal` persona gets).
 * `$`-anchored patterns match only the named endpoints, so sibling calls
 * (workspace list, whoami, health) still reach the real backend or the
 * catch-nothing stubs other controls rely on.
 */
async function stubPersonaSeam(
  page: Page,
  role: MemberRole,
  personaTemplateId: string,
  optionsStatus: number,
  optionsBody: unknown,
) {
  const me = (await (await page.request.get("/v1/auth/whoami")).json()) as {
    user: { id: string };
  };
  const workspace = {
    id: WS_ID,
    persona_template_id: personaTemplateId,
    name: "Persona E2E Workspace",
    theme_id: "default",
    members: [{ user_id: me.user.id, role }],
    tool_bindings: [],
    active: true,
  };
  await page.route(/\/v1\/workspaces(\?.*)?$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([workspace]) }),
  );
  await page.route(new RegExp(`/v1/workspaces/${WS_ID}/agent$`), (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(AGENT_ROW) }),
  );
  await page.route(
    new RegExp(`/v1/workspaces/persona-templates/${personaTemplateId}/agents$`),
    (route) =>
      route.fulfill({
        status: optionsStatus,
        contentType: "application/json",
        body: JSON.stringify(optionsBody),
      }),
  );
}

test.describe("Workspace Agent persona swap (#2277)", () => {
  test.beforeEach(async ({ page }) => {
    await loginSeeded(page);
  });

  test("the default Workspace's 404 persona options do not kill the control", async ({
    page,
  }) => {
    // The default Workspace shape: persona `personal`, options 404.
    await stubPersonaSeam(page, "owner", "personal", 404, {
      detail: "unknown persona template: personal",
    });
    await page.goto("/home", { waitUntil: "domcontentloaded" });

    await page.getByTestId("workspace-switcher-btn").click();
    await page.getByRole("button", { name: "Agent persona", exact: true }).click();
    const panel = page.getByRole("region", { name: "Workshop Agent persona" });
    await expect(panel).toBeVisible();

    // The Agent row loaded: its stable id is shown truthfully...
    await expect(panel.getByText(AGENT_ID)).toBeVisible();
    // ...the select is NOT disabled by the failed options read...
    const select = panel.getByRole("combobox", { name: "Workshop Agent persona template" });
    await expect(select).toBeEnabled();
    // ...the current persona is the one honest option there is...
    await expect(select.locator("option")).toHaveText(["program_manager"]);
    // ...no load error is on screen...
    await expect(panel.getByRole("alert")).toHaveCount(0);
    // ...and Save is truthfully inert while the draft equals the current row.
    await expect(panel.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    // The panel explains the empty option list instead of staying mute.
    await expect(panel.getByRole("status")).toContainText(/no swap targets/i);
  });

  test("an owner swaps the persona over the same durable row", async ({ page }) => {
    const puts: { persona_template_id: string }[] = [];
    await stubPersonaSeam(page, "owner", "content_creator", 200, [
      { agent_id: "ideation", role: "Ideation", default_tools: [], default_skills: [] },
      { agent_id: "scheduler", role: "Scheduler", default_tools: [], default_skills: [] },
      { agent_id: "analytics", role: "Analytics", default_tools: [], default_skills: [] },
    ]);
    // Registered AFTER the seam stub, so this handler wins for /agent and
    // must answer both verbs the control makes: the load GET and the swap PUT.
    await page.route(new RegExp(`/v1/workspaces/${WS_ID}/agent$`), (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(AGENT_ROW) });
      }
      expect(route.request().method()).toBe("PUT");
      puts.push(route.request().postDataJSON() as { persona_template_id: string });
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...AGENT_ROW,
          persona_template_id: "ideation",
        }),
      });
    });
    await page.goto("/home", { waitUntil: "domcontentloaded" });

    await page.getByTestId("workspace-switcher-btn").click();
    await page.getByRole("button", { name: "Agent persona", exact: true }).click();
    const panel = page.getByRole("region", { name: "Workshop Agent persona" });
    const select = panel.getByRole("combobox", { name: "Workshop Agent persona template" });
    await expect(select).toBeEnabled();
    await select.selectOption("ideation");
    await panel.getByRole("button", { name: "Save", exact: true }).click();

    // The one write door got the picked persona...
    expect(puts).toEqual([{ persona_template_id: "ideation" }]);
    // ...the UI confirmed on the same durable row and closed the panel.
    await expect(page.getByText("Workshop Agent persona updated")).toBeVisible();
    await expect(panel).not.toBeVisible();
  });

  test("a viewer reads the persona but cannot swap it", async ({ page }) => {
    await stubPersonaSeam(page, "viewer", "personal", 200, [
      { agent_id: "ideation", role: "Ideation", default_tools: [], default_skills: [] },
    ]);
    await page.goto("/home", { waitUntil: "domcontentloaded" });

    await page.getByTestId("workspace-switcher-btn").click();
    await page.getByRole("button", { name: "Agent persona", exact: true }).click();
    const panel = page.getByRole("region", { name: "Workshop Agent persona" });
    await expect(panel).toBeVisible();
    await expect(panel.getByText(AGENT_ID)).toBeVisible();
    // Fail closed, honestly: the select and Save are dead, and the panel says
    // why instead of rendering a control that silently does nothing.
    await expect(panel.getByRole("combobox", { name: "Workshop Agent persona template" })).toBeDisabled();
    await expect(panel.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    await expect(panel.getByRole("status")).toContainText(/Only a Workspace owner can swap/i);
  });
});
