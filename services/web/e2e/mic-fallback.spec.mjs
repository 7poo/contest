/**
 * Real Chromium integration for the microphone button's text fallback.
 *
 * Start the API and Vite dev server first. This script does not intercept or
 * fulfill API requests: it denies the browser microphone permission through
 * Chromium's permission API, clicks the real UI button, takes the browser
 * offline, then reconnects and checks the actual `/agent/turns` response and
 * rendered workspace. See `npm run test:e2e:mic` for the command.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:5173/";
const AGENT_PATH = "/agent/turns";
const QUESTION = "Tóm tắt tài chính";
const FALLBACK_NOTICE = "Trình duyệt từ chối quyền dùng mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.";

function isAgentTurn(requestOrResponse) {
  return (
    requestOrResponse.request?.().method() === "POST" &&
    new URL(requestOrResponse.url()).pathname.endsWith(AGENT_PATH)
  );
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

async function createSession(page) {
  await page.goto(WEB_URL);
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  await page.getByRole("heading", { name: /Chào bạn, mình có thể giúp gì/ }).waitFor();

  const session = await page.evaluate(() => {
    const raw = sessionStorage.getItem("fintwin.demo.session");
    if (!raw) return null;
    const value = JSON.parse(raw);
    return {
      session_id: value.session_id,
      snapshot_id: value.snapshot_id,
      has_token: typeof value.token === "string" && value.token.length > 0,
    };
  });
  assert.ok(session?.session_id, "the demo session was not stored in this tab");
  assert.ok(session?.snapshot_id, "the active snapshot id is missing");
  assert.equal(session?.has_token, true, "the tab session bearer is missing");
  assert.equal(new URL(page.url()).search, "", "session credentials must not be placed in the URL");
  return session;
}

async function clickMicWithText(page, text) {
  await page.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }).fill(text);
  await page.getByRole("button", { name: "Bắt đầu nói" }).click();
}

const browser = await chromium.launch(launchOptions());
try {
  const context = await browser.newContext({ viewport: { width: 375, height: 812 } });
  const page = await context.newPage();
  page.setDefaultTimeout(12_000);
  const pageErrors = [];
  const agentRequests = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(AGENT_PATH)) {
      agentRequests.push(request);
    }
  });

  // Observe the native API's rejection and rethrow it unchanged. Chromium's
  // CDP permission setting below is what denies access; this wrapper does not
  // fake or replace the media stream.
  await page.addInitScript(() => {
    const mediaDevices = navigator.mediaDevices;
    if (!mediaDevices?.getUserMedia) return;
    const nativeGetUserMedia = mediaDevices.getUserMedia.bind(mediaDevices);
    Object.defineProperty(mediaDevices, "getUserMedia", {
      configurable: true,
      value: async (...constraints) => {
        try {
          return await nativeGetUserMedia(...constraints);
        } catch (error) {
          window.__fintwinMicFailures ??= [];
          window.__fintwinMicFailures.push({ name: error?.name ?? "unknown" });
          throw error;
        }
      },
    });
  });

  const cdp = await browser.newBrowserCDPSession();
  const { targetInfos } = await cdp.send("Target.getTargets");
  const browserContextId = targetInfos.find(
    (target) => target.type === "page" && target.browserContextId,
  )?.browserContextId;
  assert.ok(browserContextId, "Chromium did not expose the isolated browser context for permission setup");
  await cdp.send("Browser.setPermission", {
    browserContextId,
    origin: new URL(WEB_URL).origin,
    permission: { name: "microphone" },
    setting: "denied",
  });

  const session = await createSession(page);
  const permissionState = await page.evaluate(async () => {
    const permission = await navigator.permissions.query({ name: "microphone" });
    return permission.state;
  });
  assert.equal(permissionState, "denied", "Chromium did not apply its real microphone denial");

  // Use the genuine mic button with no transcript. A permission error must
  // show the honest fallback reason without inventing an empty agent turn.
  await page.getByRole("button", { name: "Bắt đầu nói" }).click();
  await page.waitForFunction(
    () => window.__fintwinMicFailures?.length === 1,
    null,
  );
  const initialMicFailure = await page.evaluate(() => window.__fintwinMicFailures[0].name);
  assert.equal(initialMicFailure, "NotAllowedError", "the real browser media request was not denied");
  const status = page.locator(".voice-status");
  await status.getByText(FALLBACK_NOTICE, { exact: false }).waitFor();
  assert.equal(agentRequests.length, 0, "an empty mic press must not submit a fabricated turn");
  assert.ok(!(await status.textContent())?.includes("đã gửi"), "empty mic press must not claim a text turn was sent");

  // Send a typed question through the same mic-button fallback while offline.
  // This must surface the network error and leave the structured workspace
  // empty. The browser's request failure is observed without a mocked route.
  await context.setOffline(true);
  await page.waitForFunction(() => navigator.onLine === false);
  const failedRequestPromise = page.waitForEvent("requestfailed", {
    predicate: (request) => request.method() === "POST" && new URL(request.url()).pathname.endsWith(AGENT_PATH),
  });
  await clickMicWithText(page, QUESTION);
  const failedRequest = await failedRequestPromise;
  assert.ok(failedRequest.failure()?.errorText, "offline `/agent/turns` request did not fail at the browser network layer");
  await page.getByRole("alert").getByText("Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.", { exact: true }).waitFor();
  const offlineAttempts = agentRequests.map((request) => request.postDataJSON());
  assert.equal(offlineAttempts.length, 3, "offline attempts must stop at the retry limit");
  assert.ok(offlineAttempts[0].request_id);
  assert.ok(offlineAttempts.every((request) => request.request_id === offlineAttempts[0].request_id));
  assert.equal(await page.locator(".workspace-cashflow-panel").count(), 0, "offline failure rendered a workspace event");
  assert.ok(!(await status.textContent())?.includes("đã gửi"), "offline failure must not claim the question reached the backend");

  // Reconnect, enter the same question again, and use the real mic button a
  // second time. A fresh authenticated backend response must render the
  // allowlisted financial summary for this tab's current snapshot.
  await context.setOffline(false);
  await page.waitForFunction(() => navigator.onLine === true);
  const responsePromise = page.waitForResponse(isAgentTurn);
  await clickMicWithText(page, QUESTION);
  const response = await responsePromise;
  assert.equal(response.status(), 200, "reconnected typed fallback did not reach the backend successfully");
  const body = await response.json();
  const request = response.request().postDataJSON();
  assert.equal(request.input_text, QUESTION);
  assert.equal(request.snapshot_id, session.snapshot_id);
  assert.equal(Object.hasOwn(request, "session_id"), false, "the browser must not choose its session id");
  assert.equal(Object.hasOwn(request, "user_id"), false, "the browser must not choose a user id");
  const authorization = (await response.request().allHeaders()).authorization;
  assert.ok(
    typeof authorization === "string" && authorization.startsWith("Bearer "),
    "typed fallback must use bearer session authentication",
  );

  assert.equal(body.schema_version, 1);
  assert.equal(body.session_id, session.session_id);
  assert.equal(body.snapshot_id, session.snapshot_id);
  assert.ok(Number.isSafeInteger(body.turn_id));
  assert.ok(body.assistant_text.length > 0);
  const event = body.events.find((candidate) => candidate.type === "ui.cashflow");
  assert.ok(event, "the actual backend response did not include its structured financial summary");
  assert.equal(event.schema_version, 1);
  assert.equal(event.session_id, session.session_id);
  assert.equal(event.turn_id, body.turn_id);
  assert.equal(event.snapshot_id, session.snapshot_id);
  assert.equal(event.payload.source, "financial_summary");
  assert.equal(event.payload.snapshot_id, session.snapshot_id);
  assert.equal(event.payload.horizon_date, event.payload.summary.as_of);

  const summaryHeading = page.getByRole("heading", {
    name: `Tổng quan tài chính đến ${event.payload.horizon_date}`,
  });
  await summaryHeading.waitFor();
  assert.equal(await page.locator(".workspace-cashflow-panel").count(), 1);
  const summaryCard = summaryHeading.locator("xpath=../..");
  await summaryCard
    .getByText(new Intl.NumberFormat("vi-VN").format(event.payload.summary.available_vnd) + " đ", { exact: true })
    .waitFor();
  assert.ok(!(await status.textContent())?.includes("đã gửi"), "fallback notice must describe the text path, not claim delivery");
  assert.equal(agentRequests.length, offlineAttempts.length + 1);
  assert.notEqual(request.request_id, offlineAttempts[0].request_id, "a new submission needs a fresh UUID");
  const micFailures = await page.evaluate(() => window.__fintwinMicFailures.map((failure) => failure.name));
  assert.deepEqual(micFailures, ["NotAllowedError", "NotAllowedError", "NotAllowedError"]);
  assert.equal(pageErrors.length, 0, "Chromium reported an uncaught page exception");

  await cdp.detach();
  await context.close();
  process.stdout.write(
    "mic fallback browser flow: Chromium NotAllowedError, offline request failure, and authenticated /agent/turns workspace recovery passed\n",
  );
} finally {
  await browser.close();
}
