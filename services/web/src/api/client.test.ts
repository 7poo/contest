import { afterEach, expect, it, vi } from "vitest";
import { ApiError, request } from "./client";

afterEach(() => vi.unstubAllGlobals());

it("attaches the bearer header but never leaks it into a thrown error", async () => {
  const token = "private-app-bearer";
  const mockedFetch = vi.fn().mockResolvedValue({ ok: false, status: 401, headers: new Headers() });
  vi.stubGlobal("fetch", mockedFetch);

  await expect(request("/profile", { token })).rejects.toMatchObject({
    status: 401,
    code: "unauthorized",
  } satisfies Partial<ApiError>);
  expect(JSON.stringify(mockedFetch.mock.calls)).toContain("Bearer " + token);
  try {
    await request("/profile", { token });
  } catch (error) {
    expect(String(error)).not.toContain(token);
  }
});

it("maps 409/422/429/5xx to distinct, stable error codes", async () => {
  const cases: Array<[number, string]> = [
    [404, "not_found"],
    [409, "conflict"],
    [422, "invalid"],
    [429, "rate_limited"],
    [500, "server_error"],
  ];
  for (const [status, code] of cases) {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status, headers: new Headers(), clone: () => ({ json: async () => ({}) }) }),
    );
    await expect(request("/x")).rejects.toMatchObject({ status, code });
  }
});

it("calls the registered unauthorized handler exactly once on a 401", async () => {
  const { onUnauthorized } = await import("./client");
  const handler = vi.fn();
  onUnauthorized(handler);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401, headers: new Headers() }));
  await expect(request("/profile", { token: "t" })).rejects.toBeInstanceOf(ApiError);
  expect(handler).toHaveBeenCalledTimes(1);
  onUnauthorized(null);
});

it("identifies an old conversation API rejecting the idempotency key without exposing submitted data", async () => {
  const detail = [{ type: "extra_forbidden", loc: ["body", "request_id"], input: "private" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: false, status: 422, headers: new Headers(), clone: () => ({ json: async () => ({ detail }) }),
  }));
  try {
    await request("/conversations/chat/turns", { method: "POST", body: { request_id: "private" } });
    throw new Error("expected request to fail");
  } catch (error) {
    expect(error).toMatchObject({ status: 422, code: "api_version_mismatch" });
    expect(JSON.stringify(error)).not.toContain("private");
  }
});
