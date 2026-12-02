/**
 * Browser integration coverage for the local text gateway and its structured
 * workspace events. Start the API and Vite dev server first; see the test:e2e
 * command in package.json and docs/release-gates.md for the expected URLs.
 *
 * This uses the real SQLite-backed API. Route interception below only changes
 * selected responses after the backend has processed them, to exercise the
 * browser's stale/unsupported event boundary.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:5173/";
const AGENT_PATH = /\/conversations\/[^/]+\/turns$/;

function isAgentTurn(response) {
  return (
    response.request().method() === "POST" &&
    AGENT_PATH.test(new URL(response.url()).pathname)
  );
}

function isPlansList(response) {
  return (
    response.request().method() === "GET" &&
    new URL(response.url()).pathname.endsWith("/plans") &&
    response.status() === 200
  );
}

function addCalendarDays(isoDate, days) {
  const date = new Date(`${isoDate}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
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

async function installAgentRoute(page) {
  const mutations = { request: null, response: null };
  await page.route("**/conversations/*/turns", async (route) => {
    if (mutations.request) {
      const mutate = mutations.request;
      mutations.request = null;
      const body = route.request().postDataJSON();
      await route.continue({ postData: JSON.stringify(mutate(body)) });
      return;
    }
    if (mutations.response) {
      const mutate = mutations.response;
      mutations.response = null;
      const upstream = await route.fetch();
      const body = mutate(await upstream.json());
      await route.fulfill({ response: upstream, json: body });
      return;
    }
    await route.continue();
  });
  return mutations;
}

async function startSession(context, pageErrors) {
  const page = await context.newPage();
  page.setDefaultTimeout(12_000);
  page.on("pageerror", (error) => pageErrors.push(error.message));
  const mutations = await installAgentRoute(page);
  await page.goto(WEB_URL);
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  await page.getByRole("heading", { name: /Chào bạn, mình có thể giúp gì/ }).waitFor();
  const session = await page.evaluate(() => {
    const raw = sessionStorage.getItem("fintwin.demo.session");
    if (!raw) return null;
    const value = JSON.parse(raw);
    return { session_id: value.session_id, snapshot_id: value.snapshot_id };
  });
  assert.ok(session?.session_id, "demo session was not stored in this tab");
  assert.ok(session?.snapshot_id, "session snapshot id is missing");
  assert.equal(new URL(page.url()).search, "", "session credentials must not be placed in the URL");
  return { page, session, mutations };
}

async function submitText(page, text) {
  const previousAssistantCount = await page.locator(".transcript .chat-row--assistant .chat-bubble--assistant").count();
  await page.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }).fill(text);
  const responsePromise = page.waitForResponse(isAgentTurn);
  await page.getByRole("button", { name: /^(Gửi|Ngắt và gửi)$/ }).click();
  const response = await responsePromise;
  const body = await response.json();
  if (response.status() === 200 && typeof body.assistant_text === "string") {
    await waitForAssistantTurn(page, previousAssistantCount, body.assistant_text);
  }
  return { response, body, request: response.request().postDataJSON() };
}

async function submitThirtyDayChip(page) {
  const asOf = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem("fintwin.demo.session")).token;
    const response = await fetch("/api/profile", { headers: { Authorization: `Bearer ${token}` } });
    return (await response.json()).as_of;
  });
  return submitText(page, `Mức chi an toàn đến ngày ${addCalendarDays(asOf, 30)}`);
}

async function waitForAssistantTurn(page, previousCount, expectedText) {
  await page.waitForFunction(
    ({ count, text }) => {
      const bubbles = Array.from(
        document.querySelectorAll(".transcript .chat-row--assistant .chat-bubble--assistant"),
      );
      return bubbles.length > count && bubbles.at(-1)?.textContent === text;
    },
    { count: previousCount, text: expectedText },
  );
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

function assertNoIdentityInTurnBody(body) {
  assert.equal(Object.hasOwn(body, "session_id"), false, "browser must not choose the session id");
  assert.equal(Object.hasOwn(body, "user_id"), false, "browser must not choose the user id");
}

const browser = await chromium.launch(launchOptions());
const pageErrors = [];
try {
  const context = await browser.newContext({ viewport: { width: 375, height: 812 } });
  const first = await startSession(context, pageErrors);
  const { page: pageA, session: sessionA, mutations: mutateA } = first;

  // The 30-day chip must preserve its horizon all the way through the real
  // gateway and typed financial summary tool.
  const summary = await submitThirtyDayChip(pageA);
  assert.equal(summary.response.status(), 200, "30-day text turn did not reach the backend successfully");
  assertNoIdentityInTurnBody(summary.request);
  assert.ok(summary.request.snapshot_id === sessionA.snapshot_id, "turn must be tied to the active snapshot");
  assert.ok(summary.body.session_id === sessionA.session_id, "backend response must belong to this tab's session");
  assert.ok(summary.body.snapshot_id === sessionA.snapshot_id, "backend response must keep the active snapshot");
  assert.ok(Number.isSafeInteger(summary.body.turn_id));
  assert.ok(summary.body.assistant_text.length > 0);

  const summaryEvent = summary.body.events.find((event) => event.type === "ui.cashflow");
  assert.ok(summaryEvent, "backend did not return the allowlisted financial summary event");
  assert.equal(summaryEvent.schema_version, 1);
  assert.ok(summaryEvent.session_id === sessionA.session_id, "summary event session does not match the tab");
  assert.ok(summaryEvent.turn_id === summary.body.turn_id, "summary event turn does not match the response");
  assert.ok(summaryEvent.snapshot_id === sessionA.snapshot_id, "summary event snapshot does not match the tab");
  assert.equal(summaryEvent.payload.source, "financial_summary");
  assert.ok(summaryEvent.payload.snapshot_id === sessionA.snapshot_id, "summary payload snapshot does not match the tab");

  const expectedHorizon = addCalendarDays(summaryEvent.payload.summary.as_of, 30);
  assert.ok(
    summary.request.input_text.includes(expectedHorizon),
    "30-day suggestion did not send the date derived from the backend snapshot date",
  );
  assert.ok(
    summaryEvent.payload.horizon_date === expectedHorizon,
    "backend event must return the selected 30-day horizon relative to snapshot as_of",
  );
  assert.ok(
    summaryEvent.payload.series.at(-1)?.date <= expectedHorizon,
    "cashflow event points must not extend beyond the selected horizon",
  );
  const localizedHorizon = expectedHorizon.split("-").reverse().join("/");
  assert.ok(
    summary.body.assistant_text.includes(localizedHorizon),
    "assistant answer must state the selected horizon using the Vietnamese date format",
  );

  const authorization = (await summary.response.request().allHeaders()).authorization;
  assert.ok(authorization?.startsWith("Bearer "), "text turns must use the app session bearer");
  const vnd = (amount) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";
  const summaryHeading = pageA.getByRole("heading", { name: `Tổng quan tài chính đến ${expectedHorizon}` });
  await summaryHeading.waitFor();
  const summaryCard = summaryHeading.locator("xpath=../..");
  await summaryCard.getByText(vnd(summaryEvent.payload.summary.available_vnd), { exact: true }).waitFor();

  const mobileLayout = await pageA.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
  }));
  assert.equal(mobileLayout.viewport, 375);
  assert.ok(mobileLayout.content <= mobileLayout.viewport, "workspace overflows a 375px viewport");

  // A structurally valid response with an old turn event still shows its
  // assistant text, but the stale card must not reach the workspace.
  mutateA.response = (body) => ({
    ...body,
    events: body.events.map((event) => ({ ...event, turn_id: event.turn_id + 1 })),
  });
  const staleTurn = await submitText(pageA, summary.request.input_text);
  assert.equal(staleTurn.response.status(), 200);
  assert.equal(staleTurn.body.events[0].turn_id, staleTurn.body.turn_id + 1);
  assert.equal(await pageA.locator(".workspace-cashflow-panel").count(), 0, "stale-turn event rendered a workspace card");

  // Unknown component types from an otherwise real backend response must be
  // dropped before payload content can render.
  mutateA.response = (body) => ({
    ...body,
    events: body.events.map((event) => ({
      ...event,
      type: "ui.untrusted",
      payload: { html: '<span data-qa-injected="true">untrusted</span>' },
    })),
  });
  const unsupportedEvent = await submitText(pageA, summary.request.input_text);
  assert.equal(unsupportedEvent.response.status(), 200);
  assert.equal(await pageA.locator('[data-qa-injected="true"]').count(), 0, "unallowlisted payload reached the DOM");
  assert.equal(await pageA.locator(".workspace-cashflow-panel").count(), 0);

  // A plan intent creates and renders a pending draft. The backend must not
  // receive a confirm request until the explicit UI action is clicked.
  const purchaseDate = summaryEvent.payload.summary.as_of;
  const purchaseHorizon = addCalendarDays(purchaseDate, 30);
  const planPrompt = `Tạo bản nháp kế hoạch mua máy tính 25 triệu trả thẳng vào ngày ${purchaseDate}, tính đến ngày ${purchaseHorizon}.`;
  const confirmRequests = [];
  pageA.on("request", (request) => {
    const pathname = new URL(request.url()).pathname;
    if (request.method() === "POST" && /\/plans\/[^/]+\/confirm$/.test(pathname)) {
      confirmRequests.push(pathname);
    }
  });
  const planTurn = await submitText(pageA, planPrompt);
  assert.equal(planTurn.response.status(), 200, "plan draft intent failed");
  assertNoIdentityInTurnBody(planTurn.request);
  assert.equal(planTurn.request.snapshot_id, sessionA.snapshot_id);
  const draftEvent = planTurn.body.events.find((event) => event.type === "ui.draft");
  assert.ok(draftEvent, "backend did not return a structured plan draft");
  assert.ok(draftEvent.session_id === sessionA.session_id, "draft event belongs to the wrong session");
  assert.ok(draftEvent.snapshot_id === sessionA.snapshot_id, "draft event belongs to the wrong snapshot");
  assert.equal(draftEvent.payload.status, "pending");
  const draftId = draftEvent.payload.draft_id;
  await openUtility(pageA);
  await pageA.getByRole("heading", { name: /Xem trước kế hoạch/ }).waitFor();
  const confirmButton = pageA.getByRole("button", { name: "Xác nhận lưu kế hoạch" });
  await confirmButton.waitFor();
  assert.equal(confirmRequests.length, 0, "a text/model response must not commit a plan");

  const draftBeforeReload = await pageA.evaluate(() => {
    const raw = sessionStorage.getItem("fintwin.planDraft");
    if (!raw) return null;
    const value = JSON.parse(raw);
    return { draftId: value.draftId, idempotencyKey: value.idempotencyKey };
  });
  assert.ok(draftBeforeReload?.draftId, "pending draft was not persisted for this tab");
  assert.ok(draftBeforeReload?.idempotencyKey, "pending draft is missing its idempotency key");
  assert.ok(draftBeforeReload.draftId === draftId, "stored draft does not match the gateway draft");

  // Reload before the user confirms. The server draft remains pending, the
  // preview must reappear from tab state, and retries must keep the same key.
  const plansBeforeConfirmPromise = pageA.waitForResponse(isPlansList);
  await pageA.reload();
  const plansBeforeConfirm = await (await plansBeforeConfirmPromise).json();
  assert.equal(plansBeforeConfirm.plans.length, 0, "draft reload must not commit a plan");
  await openUtility(pageA);
  await pageA.getByRole("heading", { name: /Xem trước kế hoạch/ }).waitFor();
  const draftAfterReload = await pageA.evaluate(() => {
    const raw = sessionStorage.getItem("fintwin.planDraft");
    if (!raw) return null;
    const value = JSON.parse(raw);
    return { draftId: value.draftId, idempotencyKey: value.idempotencyKey };
  });
  assert.ok(draftAfterReload);
  assert.ok(draftAfterReload.draftId === draftBeforeReload.draftId, "reload changed the pending draft id");
  assert.ok(draftAfterReload.idempotencyKey === draftBeforeReload.idempotencyKey, "reload changed the idempotency key");
  assert.equal(confirmRequests.length, 0, "reload must not send the confirm request");

  const confirmResponsePromise = pageA.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(`/plans/${draftId}/confirm`),
  );
  const refreshedPlansPromise = pageA.waitForResponse(isPlansList);
  await confirmButton.click();
  const confirmResponse = await confirmResponsePromise;
  assert.equal(confirmResponse.status(), 200, "explicit UI confirmation failed");
  const receipt = await confirmResponse.json();
  assert.equal(receipt.status, "committed");
  assert.ok(receipt.draft_id === draftId, "confirmation receipt belongs to a different draft");
  assert.ok(receipt.plan_id);
  const idempotencyKey = (await confirmResponse.request().allHeaders())["idempotency-key"];
  assert.ok(idempotencyKey, "plan confirmation must use an Idempotency-Key");
  assert.ok(
    idempotencyKey === draftAfterReload.idempotencyKey,
    "confirm must reuse the pending draft's key after reload",
  );
  assert.equal(confirmRequests.length, 1, "explicit confirmation should issue one commit request");

  const refreshedPlans = await refreshedPlansPromise;
  const planList = await refreshedPlans.json();
  assert.ok(planList.plans.some((plan) => plan.id === receipt.plan_id), "committed plan missing from backend history");
  await pageA.locator(".plan-history-item strong").filter({ hasText: "Trả thẳng" }).waitFor();

  const persistedPlansPromise = pageA.waitForResponse(isPlansList);
  await pageA.reload();
  const persistedPlans = await (await persistedPlansPromise).json();
  assert.ok(persistedPlans.plans.some((plan) => plan.id === receipt.plan_id), "committed plan did not survive reload");
  await openUtility(pageA);
  await pageA.locator(".plan-history-item strong").filter({ hasText: "Trả thẳng" }).waitFor();

  // Open a second tab/session. It must not inherit the first bearer/session or
  // see the plan committed by the first session after an authoritative reload.
  const second = await startSession(context, pageErrors);
  const { page: pageB, session: sessionB } = second;
  assert.ok(sessionA.session_id !== sessionB.session_id, "each tab must receive its own session id");
  const plansBPromise = pageB.waitForResponse(isPlansList);
  await pageB.reload();
  const plansBResponse = await plansBPromise;
  const plansB = await plansBResponse.json();
  assert.equal(plansB.plans.length, 0, "session B must not read session A's committed plan");
  assert.equal(await pageB.locator(".plan-history-item strong").filter({ hasText: "Trả thẳng" }).count(), 0);

  const greeting = await submitText(pageB, "hi");
  assert.equal(greeting.response.status(), 200, "greeting did not reach the backend successfully");
  assert.equal(greeting.body.events.length, 0, "greeting must not trigger financial tools");
  assert.ok(greeting.body.assistant_text.startsWith("Chào bạn!"), "greeting was not recognized");

  // Unsupported natural language returns a clarification with no tool event
  // and no financial/plan side effects.
  const nonToolRequests = [];
  pageB.on("request", (request) => {
    const pathname = new URL(request.url()).pathname;
    if (/\/tools\//.test(pathname) || /\/plans\/drafts$/.test(pathname)) nonToolRequests.push(pathname);
  });
  const unknown = await submitText(pageB, "Kể cho tôi một câu chuyện vui.");
  assert.equal(unknown.response.status(), 200);
  assert.ok(unknown.body.session_id === sessionB.session_id, "unknown turn response belongs to the wrong session");
  assert.equal(unknown.body.events.length, 0, "unsupported intent must not emit financial UI events");
  assert.equal(nonToolRequests.length, 0, "unsupported text must not call a financial tool or create a draft");
  assert.equal(await pageB.locator(".workspace-cashflow-panel").count(), 0);
  assert.equal(await pageA.getByText(unknown.body.assistant_text, { exact: true }).count(), 0);

  // Forward a stale snapshot in the real request. The backend must return 409
  // and the browser must keep the workspace clear instead of showing stale data.
  second.mutations.request = (body) => ({ ...body, snapshot_id: "stale-snapshot" });
  const staleSnapshot = await submitText(pageB, "Mức chi an toàn đến ngày 2026-12-31.");
  assert.equal(staleSnapshot.response.status(), 409, "stale snapshot request should be rejected by the backend");
  await pageB.getByText("Hồ sơ đã thay đổi. Hãy tải lại dữ liệu rồi hỏi lại.", { exact: true }).waitFor();
  assert.equal(await pageB.locator(".workspace-cashflow-panel").count(), 0);

  assert.equal(pageErrors.length, 0, "browser raised an uncaught exception");
  await context.close();
  process.stdout.write("text gateway browser flow: summary/horizon, stale and unsupported events, session isolation, draft/confirm passed\n");
} finally {
  await browser.close();
}
