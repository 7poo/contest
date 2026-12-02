/**
 * Real browser acceptance for the bill and ledger reconciliation workspaces.
 * All bill drafts, previews, receipts and metric results come from FastAPI;
 * one confirmation response is deliberately dropped after the server handles
 * it to check that the same idempotency key replays the original receipt.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:5173/";

function isApiResponse(response, method, suffix) {
  return response.request().method() === method && new URL(response.url()).pathname.endsWith(suffix);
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

async function submitText(page, text) {
  const previousAssistantCount = await page.locator(".transcript .chat-row--assistant .chat-bubble--assistant").count();
  await page.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }).fill(text);
  const responsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" && /\/conversations\/[^/]+\/turns$/.test(new URL(response.url()).pathname));
  await page.getByRole("button", { name: /^(Gửi|Ngắt và gửi)$/ }).click();
  const response = await responsePromise;
  const body = await response.json();
  if (response.status() === 200) {
    await page.waitForFunction(
      ({ count, expected }) => {
        const bubbles = Array.from(document.querySelectorAll(".transcript .chat-row--assistant .chat-bubble--assistant"));
        return bubbles.length > count && bubbles.at(-1)?.textContent === expected;
      },
      { count: previousAssistantCount, expected: body.assistant_text },
    );
  }
  return { response, body, request: response.request().postDataJSON() };
}

async function getLedger(page, token) {
  return page.evaluate(async (bearer) => {
    const response = await fetch("/api/ledger/history", { headers: { Authorization: `Bearer ${bearer}` } });
    return { status: response.status, body: await response.json() };
  }, token);
}

async function assertWorkspaceTargets(page) {
  const targets = await page.evaluate(() =>
    Array.from(document.querySelectorAll(
      ".bill-split-flow button, .bill-split-flow select, .bill-split-flow input:not([type=checkbox]), .bill-owner-list label, " +
      ".reconciliation-flow button, .reconciliation-flow input:not([type=checkbox]), .reconciliation-flow select, .reconciliation-flow summary, " +
      ".monthly-metric-panel button, .monthly-metric-panel summary",
    ))
      .filter((element) => element.getClientRects().length > 0)
      .map((element) => {
        const rect = element.getBoundingClientRect();
        return { label: element.textContent?.trim(), width: rect.width, height: rect.height };
      }),
  );
  assert.ok(targets.length > 0);
  assert.ok(
    targets.every((target) => target.width >= 44 && target.height >= 44),
    `expanded workspace target below 44px: ${JSON.stringify(targets.filter((target) => target.width < 44 || target.height < 44))}`,
  );
}

const browser = await chromium.launch(launchOptions());
const pageErrors = [];
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  page.setDefaultTimeout(20_000);
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.goto(WEB_URL);

  const expandedEntry = page.getByRole("button", { name: "Bắt đầu demo chia hóa đơn" });
  const expandedEntrySize = await expandedEntry.boundingBox();
  assert.ok(expandedEntrySize && expandedEntrySize.width >= 44 && expandedEntrySize.height >= 44);
  const sessionResponsePromise = page.waitForResponse((response) => isApiResponse(response, "POST", "/demo/session"));
  await expandedEntry.click();
  const sessionResponse = await sessionResponsePromise;
  assert.equal(sessionResponse.status(), 200, "expanded demo session creation failed");
  const session = await sessionResponse.json();
  assert.equal(session.profile_id, "standard");
  assert.equal(session.ledger_variant, "expanded", "bill demo must explicitly select the expanded fixture");
  assert.equal(new URL(page.url()).search, "", "session credentials must not be placed in the URL");
  await page.getByRole("heading", { name: /Chào bạn, mình có thể giúp gì/ }).waitFor();

  const eligibleResponse = await page.waitForResponse((response) => isApiResponse(response, "GET", "/bills/eligible-expenses"));
  assert.equal(eligibleResponse.status(), 200, "minimal bill source list failed");
  const eligible = await eligibleResponse.json();
  assert.equal(eligible.snapshot_id, session.snapshot_id);
  assert.ok(eligible.expenses.length > 1, "expanded fixture should expose several eligible expenses");
  const firstExpense = eligible.expenses[0];
  const secondExpense = eligible.expenses.find((expense) => expense.transaction_id !== firstExpense.transaction_id);
  assert.ok(firstExpense && secondExpense);

  const historyBefore = await getLedger(page, session.token);
  assert.equal(historyBefore.status, 200);
  const cashOutflowBefore = historyBefore.body.monthly.reduce((sum, month) => sum + month.cash_outflow_vnd, 0);

  await page.getByRole("button", { name: "Mở tiện ích" }).click();
  await page.getByRole("button", { name: "Chia hóa đơn", exact: true }).click();
  const billSourceSelect = page.getByRole("combobox", { name: "Khoản chi" });
  await billSourceSelect.selectOption(firstExpense.transaction_id);
  await assertWorkspaceTargets(page);
  await page.getByRole("textbox", { name: "Số tiền món 1" }).fill(String(firstExpense.amount_vnd));
  const billDraftPromise = page.waitForResponse((response) => isApiResponse(response, "POST", "/bills/drafts"));
  await page.getByRole("button", { name: "Xem trước phân bổ" }).click();
  const billDraftResponse = await billDraftPromise;
  assert.equal(billDraftResponse.status(), 200, "bill draft preview failed");
  const billDraft = await billDraftResponse.json();
  assert.equal(billDraft.preview.source_transaction_id, firstExpense.transaction_id);
  assert.equal(billDraft.preview.total_vnd, firstExpense.amount_vnd);
  assert.equal(billDraft.preview.cash_movement_added, false);
  assert.equal(billDraftResponse.request().postDataJSON().base_snapshot_id, session.snapshot_id);
  assert.equal(Object.hasOwn(billDraftResponse.request().postDataJSON(), "session_id"), false);
  await page.getByRole("heading", { name: "Xem trước phân bổ" }).waitFor();
  assert.equal((await page.locator("body").textContent()).includes(firstExpense.transaction_id), false, "internal source ID must not render");

  const confirmationRequests = [];
  let firstServerReceipt = null;
  let firstConfirmationIntercepted = false;
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/bills\/drafts\/[^/]+\/confirm$/.test(new URL(request.url()).pathname)) {
      confirmationRequests.push(request);
    }
  });
  await page.route("**/bills/drafts/*/confirm", async (route) => {
    if (!firstConfirmationIntercepted) {
      firstConfirmationIntercepted = true;
      const response = await route.fetch();
      assert.equal(response.status(), 200, "server did not commit the first bill confirmation");
      firstServerReceipt = await response.json();
      await route.abort("failed");
    } else {
      await route.continue();
    }
  });

  assert.equal(confirmationRequests.length, 0, "preview creation must not commit the bill split");
  await page.getByRole("button", { name: "Xác nhận chia hóa đơn" }).click();
  await page.getByRole("alert").filter({ hasText: "Chưa nhận được biên nhận" }).waitFor();
  const replayResponsePromise = page.waitForResponse((response) =>
    isApiResponse(response, "POST", `/bills/drafts/${billDraft.bill_draft_id}/confirm`) && response.status() === 200,
  );
  await page.getByRole("button", { name: "Thử lại cùng mã xác nhận" }).click();
  const replayResponse = await replayResponsePromise;
  const receiptHeading = page.getByRole("heading", { name: "Đã xác nhận chia hóa đơn" });
  await receiptHeading.waitFor();
  assert.equal(confirmationRequests.length, 2);
  assert.ok(firstServerReceipt);
  const firstHeaders = await confirmationRequests[0].allHeaders();
  const retryHeaders = await confirmationRequests[1].allHeaders();
  assert.ok(firstHeaders["idempotency-key"]);
  assert.equal(retryHeaders["idempotency-key"], firstHeaders["idempotency-key"], "retry must reuse the same key");
  assert.deepEqual(await replayResponse.json(), firstServerReceipt, "same-key replay must return the original receipt");

  const afterBill = await getLedger(page, session.token);
  assert.equal(afterBill.status, 200);
  const cashOutflowAfter = afterBill.body.monthly.reduce((sum, month) => sum + month.cash_outflow_vnd, 0);
  assert.equal(cashOutflowAfter, cashOutflowBefore, "bill split must not add a second cash movement");
  assert.equal(afterBill.body.bill_splits.filter((split) => split.source_transaction_id === firstExpense.transaction_id).length, 1);

  // Keep a second bill preview pending so a reconciliation version bump can
  // prove that an unattempted old bill preview is discarded by the workspace.
  await billSourceSelect.selectOption(secondExpense.transaction_id);
  await page.getByRole("textbox", { name: "Số tiền món 1" }).fill(String(secondExpense.amount_vnd));
  const staleBillDraftPromise = page.waitForResponse((response) => isApiResponse(response, "POST", "/bills/drafts"));
  await page.getByRole("button", { name: "Xem trước phân bổ" }).click();
  const staleBillDraft = await staleBillDraftPromise;
  assert.equal(staleBillDraft.status(), 200);
  await page.getByRole("heading", { name: "Xem trước phân bổ" }).waitFor();

  const oldWorkflow = await submitText(page, "Lập kế hoạch tài chính của tôi.");
  assert.equal(oldWorkflow.response.status(), 200);
  assert.equal(oldWorkflow.body.workflow.status, "collecting");
  const oldWorkflowId = oldWorkflow.body.workflow_id;

  await page.getByRole("button", { name: "Mở tiện ích" }).click();
  await page.getByRole("button", { name: "Đối soát", exact: true }).click();
  await page.getByText("Đối soát giao dịch trong dữ liệu demo").click();
  await assertWorkspaceTargets(page);
  await page.getByRole("textbox", { name: "Số tiền dòng 1" }).fill("250000");
  const reconciliationDraftPromise = page.waitForResponse((response) => isApiResponse(response, "POST", "/ledger/reconciliation/drafts"));
  await page.getByRole("button", { name: "Xem trước đối soát" }).click();
  const reconciliationDraftResponse = await reconciliationDraftPromise;
  assert.equal(reconciliationDraftResponse.status(), 200, "reconciliation draft preview failed");
  const reconciliationDraft = await reconciliationDraftResponse.json();
  assert.equal(reconciliationDraft.preview.planned, null, "historical date must not imply a zero plan");
  await page.getByText("Không có kế hoạch tại ngày này.").waitFor();

  const reconciliationConfirmPromise = page.waitForResponse((response) =>
    isApiResponse(response, "POST", `/ledger/reconciliation/drafts/${reconciliationDraft.draft_id}/confirm`),
  );
  const updatedProfilePromise = page.waitForResponse(async (response) => {
    if (!isApiResponse(response, "GET", "/profile") || response.status() !== 200) return false;
    try {
      return (await response.json()).version > eligible.version;
    } catch {
      return false;
    }
  });
  await page.getByRole("button", { name: "Xác nhận đối soát" }).click();
  const reconciliationReceiptResponse = await reconciliationConfirmPromise;
  assert.equal(reconciliationReceiptResponse.status(), 200);
  const reconciliationReceipt = await reconciliationReceiptResponse.json();
  assert.equal(reconciliationReceipt.status, "committed");
  assert.equal(reconciliationReceipt.transaction_count, 1);
  await page.getByRole("heading", { name: "Đã lưu các dòng đối soát" }).waitFor();

  await updatedProfilePromise;
  await page.getByRole("button", { name: "Mở tiện ích" }).click();
  await page.getByRole("button", { name: "Chia hóa đơn", exact: true }).click();
  await page.getByRole("alert").filter({ hasText: "Bản nháp thuộc phiên hoặc phiên bản hồ sơ cũ" }).waitFor();
  assert.equal(await page.getByRole("heading", { name: "Xem trước phân bổ" }).count(), 0, "version bump must discard the unattempted stale bill preview");

  const restarted = await submitText(page, "Lập kế hoạch tài chính của tôi.");
  assert.equal(restarted.response.status(), 200, "planning should restart after reconciliation refresh");
  assert.equal(Object.hasOwn(restarted.request, "workflow_id"), false, "stale workflow cursor must not be reused");
  assert.equal(Object.hasOwn(restarted.request, "workflow_revision"), false);
  assert.notEqual(restarted.body.workflow_id, oldWorkflowId);

  await page.getByRole("button", { name: "Mở tiện ích" }).click();
  await page.getByRole("button", { name: "Thu chi", exact: true }).click();
  await page.getByText("Xu hướng thu chi theo tháng").click();
  await assertWorkspaceTargets(page);
  const incomeMetricPromise = page.waitForResponse((response) =>
    response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/tools/query-metric"),
  );
  await page.getByRole("button", { name: "Xem thu chi 12 tháng" }).click();
  const metricResponse = await incomeMetricPromise;
  assert.equal(metricResponse.status(), 200);
  const metricRequest = metricResponse.request().postDataJSON();
  assert.equal(metricRequest.source, "ledger");
  assert.equal(metricRequest.group_by, "month");
  assert.equal(Object.hasOwn(metricRequest, "session_id"), false);
  await page.getByRole("table", { name: "Thu và chi theo tháng" }).waitFor();
  await page.getByText(/Dữ liệu tổng hợp/).waitFor();

  assert.equal(pageErrors.length, 0, `uncaught browser errors: ${pageErrors.join("; ")}`);
  await context.close();
  process.stdout.write(
    "L6 workspace E2E: expanded entry, bill preview/explicit confirm/idempotent retry, unchanged cash outflow, stale draft cleanup, reconciliation confirm/version bump, workflow restart, monthly semantic metrics passed\n",
  );
} finally {
  await browser.close();
}
