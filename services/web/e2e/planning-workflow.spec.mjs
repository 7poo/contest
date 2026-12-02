/**
 * Real-browser E2E for the multi-turn planning route. The page uses Vite's
 * same-origin /api proxy and the local FastAPI backend; no financial API
 * response is stubbed or rewritten. Session bootstrap selects the existing
 * `steady_salary` synthetic fixture so the constraint-change turn can switch
 * between its two real goals.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:5173/";
const PROFILE_ID = process.env.PLANNING_PROFILE_ID || "steady_salary";

function isApiResponse(response, method, suffix) {
  return (
    response.request().method() === method &&
    new URL(response.url()).pathname.endsWith(suffix)
  );
}

function isAgentTurn(response) {
  return response.request().method() === "POST" && /\/conversations\/[^/]+\/turns$/.test(new URL(response.url()).pathname);
}

function isPlansList(response) {
  return isApiResponse(response, "GET", "/plans") && response.status() === 200;
}

function launchOptions() {
  const candidates = [
    process.env.CHROME_PATH,
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ].filter(Boolean);
  const executablePath = candidates.find((candidate) => existsSync(candidate));
  return executablePath ? { executablePath, headless: true } : { headless: true };
}

async function openUtility(page) {
  const sheet = page.locator("#chat-utility-sheet");
  try {
    await sheet.waitFor({ state: "visible", timeout: 500 });
    return;
  } catch {
    // A restored draft may open the sheet asynchronously; click only if it has not.
  }
  const toggle = page.getByRole("button", { name: "Mở tiện ích" });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") {
    try {
      await toggle.click({ timeout: 2_000 });
    } catch (cause) {
      if ((await toggle.getAttribute("aria-expanded")) !== "true") throw cause;
    }
  }
}

async function startSession(page, pageErrors, profileId = PROFILE_ID) {
  page.setDefaultTimeout(15_000);
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/demo/session", async (route) => {
    const requestBody = route.request().postDataJSON();
    await route.continue({
      postData: JSON.stringify({ ...requestBody, profile_id: profileId }),
    });
  });
  await page.goto(WEB_URL);
  const sessionResponsePromise = page.waitForResponse((response) =>
    isApiResponse(response, "POST", "/demo/session"),
  );
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  const sessionResponse = await sessionResponsePromise;
  assert.equal(sessionResponse.status(), 200, "real demo session creation failed");
  const session = await sessionResponse.json();
  await page.getByRole("heading", { name: /Chào bạn, mình có thể giúp gì/ }).waitFor();
  assert.equal(session.profile_id, profileId, "test fixture selection did not reach the real backend");
  assert.equal(new URL(page.url()).search, "", "session credentials must not be placed in the URL");

  const profileResult = await page.evaluate(async (token) => {
    const response = await fetch("/api/profile", {
      headers: { Authorization: `Bearer ${token}` },
    });
    return { status: response.status, body: await response.json() };
  }, session.token);
  assert.equal(profileResult.status, 200, "profile must be read through the authenticated Vite proxy");
  assert.equal(profileResult.body.snapshot_id, session.snapshot_id);
  assert.ok(profileResult.body.goals.length >= 2, "constraint-change fixture needs at least two real goals");
  return { session, profile: profileResult.body };
}

async function submitText(page, text) {
  const previousAssistantCount = await page
    .locator(".transcript .chat-row--assistant .chat-bubble--assistant")
    .count();
  await page.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }).fill(text);
  const responsePromise = page.waitForResponse(isAgentTurn);
  await page.getByRole("button", { name: /^(Gửi|Ngắt và gửi)$/ }).click();
  const response = await responsePromise;
  let body;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (response.status() === 200 && typeof body?.assistant_text === "string") {
    await page.waitForFunction(
      ({ count, expected }) => {
        const bubbles = Array.from(
          document.querySelectorAll(".transcript .chat-row--assistant .chat-bubble--assistant"),
        );
        return bubbles.length > count && bubbles.at(-1)?.textContent === expected;
      },
      { count: previousAssistantCount, expected: body.assistant_text },
    );
  }
  return { response, body, request: response.request().postDataJSON() };
}

function assertNoClientChosenIdentity(body) {
  assert.equal(Object.hasOwn(body, "session_id"), false, "browser must not choose the session id");
  assert.equal(Object.hasOwn(body, "user_id"), false, "browser must not choose the user id");
}

function eventOf(turn, type) {
  return turn.body.events.find((event) => event.type === type);
}

async function checkNaturalPlanning(page, pageErrors) {
  await startSession(page, pageErrors, "steady_salary");
  const start = await submitText(page, "Lập kế hoạch cho quỹ khẩn cấp và chuyến du lịch của mình.");
  assert.equal(start.response.status(), 200);
  assert.equal(start.body.workflow.status, "collecting");
  assert.match(start.request.request_id, /^[\da-f-]{36}$/i);

  let first = await submitText(page, "Ưu tiên quỹ khẩn cấp trước.");
  if (first.body.workflow.status === "collecting") first = await submitText(page, "Đúng rồi.");
  assert.ok(eventOf(first, "ui.comparison"));
  const changed = await submitText(page, "Khoan, nếu ưu tiên du lịch thì sao?");
  const comparison = eventOf(changed, "ui.comparison");
  assert.equal(changed.body.workflow.horizon_date, "2027-10-01");
  assert.ok(comparison.payload.allocation_deltas.every((goal) => goal.delta_vnd === 0));
  assert.notEqual(first.request.request_id, changed.request.request_id);
  await page.locator(".workspace-comparison").waitFor();

  const followUp = await submitText(page, "Số đó tính thế nào?");
  assert.equal(followUp.body.workflow_revision, changed.body.workflow_revision);
  await page.locator(".workspace-comparison").waitFor();
  const ledger = await submitText(page, "Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?");
  assert.equal(ledger.response.status(), 200);
  assert.equal(ledger.body.workflow_id, null);
  await page.locator(".workspace-comparison").waitFor();

  const draftText = "Lấy phương án ưu tiên du lịch, tạo nháp giúp mình.";
  const attempts = [];
  let firstDraftResponse;
  await page.route("**/conversations/*/turns", async (route) => {
    const request = route.request().postDataJSON();
    if (request.input_text !== draftText) return route.continue();
    attempts.push(request);
    if (attempts.length > 1) return route.continue();
    const response = await route.fetch();
    firstDraftResponse = await response.json();
    await route.abort("connectionreset");
  });
  const drafted = await submitText(page, draftText);
  await page.unroute("**/conversations/*/turns");
  assert.equal(attempts.length, 2);
  assert.deepEqual(attempts[1], attempts[0], "retry must preserve the original turn UUID");
  assert.deepEqual(drafted.body, firstDraftResponse, "server must replay the first draft result");
  assert.equal(drafted.request.workflow_revision, changed.body.workflow_revision);
  assert.ok(eventOf(drafted, "ui.draft"));
  await page.getByRole("button", { name: "Xác nhận lưu kế hoạch" }).waitFor();
  await page.getByRole("button", { name: "Đóng tiện ích" }).last().click();
  const spoken = await submitText(page, "Đồng ý, lưu luôn.");
  assert.equal(spoken.body.workflow.status, "awaiting_confirmation");
  await openUtility(page);
  await page.getByRole("button", { name: "Xác nhận lưu kế hoạch" }).waitFor();
}

const browser = await chromium.launch(launchOptions());
const pageErrors = [];
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  const { session, profile } = await startSession(page, pageErrors);

  const planHistoryResponses = [];
  const confirmRequests = [];
  page.on("response", (response) => {
    if (isPlansList(response)) planHistoryResponses.push(response);
  });
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/plans\/[^/]+\/confirm$/.test(new URL(request.url()).pathname)
    ) {
      confirmRequests.push(request);
    }
  });

  // Start a planning workflow, then resolve the backend's clarification with
  // an exact existing goal name and a valid horizon covering every goal.
  const start = await submitText(page, "Lập kế hoạch tài chính của tôi.");
  assert.equal(start.response.status(), 200);
  assertNoClientChosenIdentity(start.request);
  assert.equal(start.request.snapshot_id, profile.snapshot_id);
  assert.deepEqual(start.body.events, [], "starting planning must ask for clarification before scenarios exist");
  assert.equal(start.body.workflow.status, "collecting");
  assert.equal(start.body.workflow_revision, 0);
  assert.ok(start.body.workflow_id);
  await page.getByText(start.body.assistant_text, { exact: true }).waitFor();

  const selectedGoal = profile.goals[0];
  const horizonDate = profile.goals.reduce(
    (latest, goal) => (goal.deadline > latest ? goal.deadline : latest),
    profile.goals[0].deadline,
  );
  const clarifyText = `Ưu tiên mục tiêu ${selectedGoal.name}, đến ngày ${horizonDate}`;
  const clarified = await submitText(page, clarifyText);
  assert.equal(clarified.response.status(), 200, "clarified planning request failed");
  assertNoClientChosenIdentity(clarified.request);
  assert.equal(clarified.request.workflow_id, start.body.workflow_id);
  assert.equal(clarified.request.workflow_revision, start.body.workflow_revision);
  assert.equal(clarified.body.workflow.status, "comparison_ready");
  assert.ok(clarified.body.workflow_revision > start.body.workflow_revision);
  assert.equal(clarified.body.workflow.selected_goal_id, selectedGoal.id);
  assert.equal(clarified.body.workflow.horizon_date, horizonDate);

  const comparison = eventOf(clarified, "ui.comparison");
  assert.ok(comparison, "backend did not return the planning comparison event");
  assert.equal(comparison.session_id, session.session_id);
  assert.equal(comparison.snapshot_id, profile.snapshot_id);
  assert.equal(comparison.payload.workflow_id, clarified.body.workflow_id);
  assert.equal(comparison.payload.workflow_revision, clarified.body.workflow_revision);
  assert.equal(comparison.payload.options.length, 2);
  for (const option of comparison.payload.options) {
    const output = option.planning_output;
    assert.equal(output.allocation_timing, "goal_deadline_lump_sum");
    assert.equal(output.goals.length, profile.goals.length);
    assert.match(output.planned.after_allocation.minimum_balance_date, /^\d{4}-\d{2}-\d{2}$/);
    assert.ok(Number.isSafeInteger(output.stress.after_allocation.reserve_shortfall_vnd));
  }
  await page.getByRole("columnheader", { name: "Tiến độ mục tiêu vào hạn" }).waitFor();
  await page.getByText("Giữ ưu tiên hiện tại", { exact: true }).waitFor();
  await page.getByText("Đổi ưu tiên", { exact: true }).waitFor();
  const oldScenarioId = comparison.payload.options[0].scenario_id;
  const forecast = clarified.body.workflow.forecast;
  assert.equal(forecast.source, "ledger_transactions");
  assert.equal(forecast.basis, "synthetic");
  assert.equal(forecast.seed_version, "demo-ledger-v2");
  assert.ok(forecast.cutoff);
  assert.ok(forecast.model_version);
  assert.equal(forecast.method, "median_last_3_complete_months");
  assert.equal(forecast.training_months.length, 3);
  const optionForecast = comparison.payload.options[0].assumptions.forecast;
  assert.equal(optionForecast.basis, forecast.basis);
  assert.equal(optionForecast.cutoff, forecast.cutoff);
  assert.equal(optionForecast.model_version, forecast.model_version);

  await page.getByRole("heading", { name: `So sánh phương án đến ${horizonDate}` }).waitFor();
  const provenance = page.getByRole("note", { name: "Nguồn dự báo" });
  await provenance.waitFor();
  await provenance.getByText(/Dữ liệu dự báo là tổng hợp/).waitFor();
  await provenance.getByText(forecast.cutoff, { exact: false }).waitFor();
  for (const month of forecast.training_months) {
    await provenance.getByText(month, { exact: false }).waitFor();
  }
  assert.equal(await page.getByText(oldScenarioId, { exact: false }).count(), 0, "internal scenario ID leaked into the product UI");
  assert.equal(await page.locator(".profile-editor, .ledger-history, .debug-panel").count(), 0);

  // Changing the selected goal creates a new server comparison and retires
  // both old scenario IDs and the earlier workflow revision.
  const alternateGoal = profile.goals[1];
  const changed = await submitText(page, `Ưu tiên mục tiêu ${alternateGoal.name}`);
  assert.equal(changed.response.status(), 200, "constraint-change turn failed");
  assert.equal(changed.request.workflow_id, clarified.body.workflow_id);
  assert.equal(changed.request.workflow_revision, clarified.body.workflow_revision);
  assert.equal(changed.body.workflow.selected_goal_id, alternateGoal.id);
  assert.ok(changed.body.workflow_revision > clarified.body.workflow_revision);
  const changedComparison = eventOf(changed, "ui.comparison");
  assert.ok(changedComparison);
  const currentScenarioIds = changedComparison.payload.options.map((option) => option.scenario_id);
  assert.equal(currentScenarioIds.length, 2);
  assert.ok(!currentScenarioIds.includes(oldScenarioId), "changed comparison reused a superseded scenario");
  await page.getByRole("heading", { name: `So sánh phương án đến ${horizonDate}` }).waitFor();

  // Send an old workflow cursor through the real UI and let FastAPI return
  // its actual 409. The reducer clears the old comparison immediately, and
  // no stale draft preview can render from the rejected response.
  await page.route("**/conversations/*/turns", async (route) => {
    const body = route.request().postDataJSON();
    await route.continue({
      postData: JSON.stringify({
        ...body,
        workflow_id: clarified.body.workflow_id,
        workflow_revision: clarified.body.workflow_revision,
      }),
    });
  });
  const staleWorkflow = await submitText(page, "Tạo bản nháp phương án 1");
  assert.equal(staleWorkflow.response.status(), 409, "stale workflow revision should be rejected by the backend");
  assert.equal(staleWorkflow.request.workflow_id, clarified.body.workflow_id);
  assert.equal(staleWorkflow.request.workflow_revision, clarified.body.workflow_revision);
  await page.getByRole("alert").filter({ hasText: "Hồ sơ đã thay đổi" }).waitFor();
  assert.equal(await page.locator(".workspace-comparison").count(), 0, "old comparison remained after stale workflow 409");
  assert.equal(await page.locator(".plan-draft-card").count(), 0, "rejected stale turn rendered a plan preview");
  await page.unroute("**/conversations/*/turns");

  // A previous option is also rejected by the real POST /plans/drafts route;
  // this read-only test probe uses the authenticated browser bearer and the
  // exact wire request shape, without fabricating a response or draft.
  const staleOption = await page.evaluate(async ({ token, scenarioId, snapshotId, version }) => {
    const response = await fetch("/api/plans/drafts", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        scenario_id: scenarioId,
        note: "",
        base_snapshot_id: snapshotId,
        base_version: version,
      }),
    });
    return { status: response.status, body: await response.json() };
  }, {
    token: session.token,
    scenarioId: oldScenarioId,
    snapshotId: profile.snapshot_id,
    version: profile.version,
  });
  assert.equal(staleOption.status, 409, "superseded comparison option should not create a plan draft");
  assert.equal(await page.locator(".plan-draft-card").count(), 0, "stale option response rendered a plan preview");

  // The current workflow still works after rejected stale requests. Draft
  // creation is followed by an explicit confirm click, a receipt, and reload.
  const createDraft = await submitText(page, "Tạo bản nháp phương án 1");
  assert.equal(
    createDraft.response.status(),
    200,
    `current planning option did not create a draft (workflow revision ${createDraft.request.workflow_revision}; ${createDraft.body?.detail ?? "no detail"})`,
  );
  assert.equal(createDraft.request.workflow_id, changed.body.workflow_id);
  assert.equal(createDraft.request.workflow_revision, changed.body.workflow_revision);
  assert.equal(createDraft.body.workflow.status, "awaiting_confirmation");
  assert.ok(createDraft.body.workflow_revision > changed.body.workflow_revision);
  const draftEvent = eventOf(createDraft, "ui.draft");
  assert.ok(draftEvent, "current option did not return a structured plan draft");
  assert.equal(draftEvent.session_id, session.session_id);
  assert.equal(draftEvent.snapshot_id, profile.snapshot_id);
  assert.equal(draftEvent.payload.status, "pending");
  assert.equal(draftEvent.payload.workflow_id, createDraft.body.workflow_id);
  assert.equal(draftEvent.payload.workflow_revision, createDraft.body.workflow_revision);
  const draftId = draftEvent.payload.draft_id;
  await openUtility(page);
  await page.getByRole("heading", { name: /Xem trước kế hoạch/ }).waitFor();
  await page.getByRole("button", { name: "Xác nhận lưu kế hoạch" }).waitFor();
  assert.equal(confirmRequests.length, 0, "planning text must not confirm a plan");

  const pendingPlansPromise = page.waitForResponse(isPlansList);
  await page.reload();
  const plansBeforeConfirm = await (await pendingPlansPromise).json();
  assert.equal(plansBeforeConfirm.plans.length, 0, "pending draft must not appear in committed plan history");
  await openUtility(page);
  await page.getByRole("heading", { name: /Xem trước kế hoạch/ }).waitFor();
  assert.equal(confirmRequests.length, 0, "reload must not confirm a plan");

  const confirmResponsePromise = page.waitForResponse((response) =>
    isApiResponse(response, "POST", `/plans/${draftId}/confirm`),
  );
  const refreshedPlansPromise = page.waitForResponse(isPlansList);
  await page.getByRole("button", { name: "Xác nhận lưu kế hoạch" }).click();
  const confirmResponse = await confirmResponsePromise;
  assert.equal(confirmResponse.status(), 200, "explicit plan confirmation failed");
  const receipt = await confirmResponse.json();
  assert.equal(receipt.status, "committed");
  assert.equal(receipt.draft_id, draftId);
  assert.ok(receipt.plan_id);
  const confirmHeaders = await confirmResponse.request().allHeaders();
  assert.ok(confirmHeaders["idempotency-key"], "confirmation must use Idempotency-Key");
  await page.getByRole("heading", { name: "Kế hoạch đã được lưu" }).waitFor();

  const updatedPlans = await (await refreshedPlansPromise).json();
  assert.ok(updatedPlans.plans.some((plan) => plan.id === receipt.plan_id));
  const persistedPlansPromise = page.waitForResponse(isPlansList);
  await page.reload();
  const persistedPlans = await (await persistedPlansPromise).json();
  assert.ok(persistedPlans.plans.some((plan) => plan.id === receipt.plan_id), "committed plan did not survive reload");
  await openUtility(page);
  await page.getByText("Tối ưu phân bổ mục tiêu", { exact: true }).waitFor();

  assert.equal(pageErrors.length, 0, `uncaught browser errors: ${pageErrors.join("; ")}`);
  await context.close();
  process.stdout.write(
    "planning browser flow: clarification, forecast provenance, constraint revision, stale workflow/option 409, draft/confirm/receipt/reload passed\n",
  );
  const naturalContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await checkNaturalPlanning(await naturalContext.newPage(), pageErrors);
  assert.equal(pageErrors.length, 0, `uncaught browser errors: ${pageErrors.join("; ")}`);
  await naturalContext.close();
  process.stdout.write("natural Vietnamese planning, side read, retained comparison and explicit confirmation passed\n");
} finally {
  await browser.close();
}
