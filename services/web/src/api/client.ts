/**
 * Centralized HTTP client for the FinTwin Live API.
 *
 * - Base URL comes from `VITE_API_BASE_URL` (a public, non-secret value — the
 *   backend origin or an `/api` reverse-proxy path). Never put a provider API
 *   key or any other secret in a `VITE_*` variable: Vite inlines it into the
 *   browser bundle.
 * - Bearer attachment, timeouts, and 401/404/409/422/429/5xx handling live in
 *   one place so every endpoint module behaves the same way.
 * - This module never computes a money figure; it only moves JSON the server
 *   already produced.
 */

export const API_BASE_URL: string =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api";

const DEFAULT_TIMEOUT_MS = 15_000;

export type ApiErrorCode =
  | "unauthorized" // 401 — bearer missing/invalid/expired
  | "not_found" // 404 — object missing or not owned by this session
  | "conflict" // 409 — stale version/snapshot, replayed idempotency key for another draft
  | "invalid" // 422 — malformed/incomplete input
  | "api_version_mismatch" // backend does not recognize the turn idempotency field
  | "rate_limited" // 429 — quota/rate limit
  | "server_error" // 5xx
  | "network_error" // fetch itself failed (offline, CORS, DNS, refused)
  | "timeout" // client-side abort after DEFAULT_TIMEOUT_MS
  | "unknown";

function codeForStatus(status: number): ApiErrorCode {
  switch (status) {
    case 401:
      return "unauthorized";
    case 404:
      return "not_found";
    case 409:
      return "conflict";
    case 422:
      return "invalid";
    case 429:
      return "rate_limited";
    default:
      return status >= 500 ? "server_error" : "unknown";
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: ApiErrorCode,
    message: string,
    /** Parsed `detail` field from the server body, when present and safe to show. */
    public detail?: string,
    /** Parsed `Retry-After` header (ms) for 429 responses, when present. */
    public retryAfterMs?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * Registered by session state (src/state/session.ts) so a 401 anywhere
 * clears the stored bearer in exactly one place, instead of every call site
 * duplicating that logic.
 */
let unauthorizedHandler: (() => void) | null = null;
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  token?: string;
  body?: unknown;
  /** Binary body sent as-is (e.g. a WAV for /voice/transcribe); excludes `body`. */
  rawBody?: ArrayBuffer | { data: Blob | ArrayBuffer; contentType: string };
  idempotencyKey?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}

function friendlyMessage(code: ApiErrorCode, status: number): string {
  switch (code) {
    case "unauthorized":
      return "Phiên đã hết hạn hoặc không hợp lệ.";
    case "not_found":
      return "Không tìm thấy dữ liệu yêu cầu.";
    case "conflict":
      return "Dữ liệu đã thay đổi. Hãy tải lại rồi thử lại.";
    case "invalid":
      return "Dữ liệu gửi lên chưa hợp lệ.";
    case "rate_limited":
      return "Đã vượt giới hạn yêu cầu. Vui lòng thử lại sau.";
    case "server_error":
      return "Máy chủ đang gặp sự cố. Vui lòng thử lại sau.";
    case "timeout":
      return "Yêu cầu mất quá nhiều thời gian. Kiểm tra kết nối rồi thử lại.";
    case "network_error":
      return "Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.";
    default:
      return "Yêu cầu không thành công (" + status + ").";
  }
}

async function parseDetail(response: Response): Promise<string | undefined> {
  try {
    const data: unknown = await response.clone().json();
    if (data && typeof data === "object" && "detail" in data) {
      const detail = (data as { detail: unknown }).detail;
      if (typeof detail === "string") return detail;
    }
  } catch {
    // Body wasn't JSON or had no detail field; fall through with no detail.
  }
  return undefined;
}

async function rejectsRequestId(response: Response): Promise<boolean> {
  try {
    const data: unknown = await response.clone().json();
    if (!data || typeof data !== "object" || !("detail" in data)) return false;
    const detail = (data as { detail: unknown }).detail;
    return Array.isArray(detail) && detail.some((issue: unknown) => {
      if (!issue || typeof issue !== "object") return false;
      const { type, loc } = issue as { type?: unknown; loc?: unknown };
      return type === "extra_forbidden" && Array.isArray(loc) && loc.length === 2 &&
        loc[0] === "body" && loc[1] === "request_id";
    });
  } catch {
    return false;
  }
}

/**
 * Low-level request helper. Every typed endpoint in src/api/*.ts goes through
 * this so bearer attachment, timeouts, and error mapping happen exactly once.
 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const abort = () => controller.abort();
  if (options.signal) {
    if (options.signal.aborted) abort();
    else options.signal.addEventListener("abort", abort, { once: true });
  }

  const headers: Record<string, string> = {};
  if (options.token) headers.Authorization = "Bearer " + options.token;
  const rawBody = options.rawBody;
  const binaryBody = rawBody === undefined
    ? undefined
    : rawBody instanceof ArrayBuffer
      ? rawBody
      : rawBody.data;
  const rawContentType = rawBody === undefined
    ? undefined
    : rawBody instanceof ArrayBuffer
      ? "application/octet-stream"
      : rawBody.contentType;
  if (rawContentType) headers["Content-Type"] = rawContentType;
  else if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const hasBody = options.body !== undefined || rawBody !== undefined;
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;

  let response: Response;
  try {
    response = await fetch(API_BASE_URL + path, {
      method: options.method ?? (hasBody ? "POST" : "GET"),
      headers,
      body: binaryBody
        ? binaryBody
        : options.body === undefined
          ? undefined
          : JSON.stringify(options.body),
      signal: controller.signal,
    });
  } catch (cause) {
    const aborted = controller.signal.aborted && !(options.signal?.aborted);
    const code: ApiErrorCode = aborted ? "timeout" : "network_error";
    // Never include request headers/body (bearer, personal finance inputs) in the thrown error.
    throw new ApiError(0, code, friendlyMessage(code, 0));
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", abort);
  }

  if (!response.ok) {
    const code = response.status === 422 && /^\/conversations\/[^/]+\/turns$/.test(path) &&
      await rejectsRequestId(response) ? "api_version_mismatch" : codeForStatus(response.status);
    if (code === "unauthorized") unauthorizedHandler?.();
    const detail = await parseDetail(response);
    let retryAfterMs: number | undefined;
    if (code === "rate_limited") {
      const header = response.headers.get("Retry-After");
      const seconds = header ? Number(header) : NaN;
      if (Number.isFinite(seconds)) retryAfterMs = seconds * 1000;
    }
    // Do not echo the response body verbatim: it can carry personal finance
    // inputs. `detail` is only surfaced because the backend uses it for
    // short, non-sensitive validation/ownership messages (see api-contract.md).
    throw new ApiError(response.status, code, friendlyMessage(code, response.status), detail, retryAfterMs);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
