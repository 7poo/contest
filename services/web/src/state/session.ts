import { useCallback, useEffect, useRef, useState } from "react";
import { api, onUnauthorized } from "../api";
import type { PlansListResponse, Profile, Session } from "../api";

/**
 * App session bearer + session ID live only in this tab's sessionStorage, per
 * docs/release-plan-fe.md's state table: cleared on 401/expiry, never put in
 * the URL, localStorage, or logs. Reloading the same tab reuses it; a second
 * tab gets its own session because sessionStorage isn't shared across tabs.
 */
const SESSION_KEY = "fintwin.demo.session";

function readStoredSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return null;
    const session = value as Partial<Session>;
    return typeof session.token === "string" && typeof session.session_id === "string"
      ? (session as Session)
      : null;
  } catch {
    sessionStorage.removeItem(SESSION_KEY);
    return null;
  }
}

function writeStoredSession(session: Session | null): void {
  try {
    if (session) sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
    else sessionStorage.removeItem(SESSION_KEY);
  } catch {
    // Storage can throw in locked-down browser contexts; the in-memory state
    // still works for the current render, it just won't survive a reload.
  }
}

export type ConnectionState = "connecting" | "ready" | "error";

export interface SessionState {
  session: Session | null;
  profile: Profile | null;
  plans: PlansListResponse | null;
  connection: ConnectionState;
  error: string;
  /** True once a session exists and the first profile+plans fetch has settled. */
  isReady: boolean;
  createSession: (profileId?: string, ledgerVariant?: "classic" | "expanded") => Promise<void>;
  /** Re-runs GET /profile and GET /plans against the current session. Used
   * for splash retries and after a plan receipt, so browser state is re-read
   * from the DB rather than patched from a local guess. */
  refetch: () => void;
}

/**
 * Owns the session lifecycle described in F03.1 of docs/release-plan-fe.md:
 * on mount, read sessionStorage; if there's no bearer, the splash/greeting UI
 * calls createSession() (a real POST /demo/session, never a fake timer).
 * Once a session exists, fetches the server profile context and plan history.
 * Mock profile catalog and transaction history stay on the backend for
 * deterministic data work; the product UI does not fetch or render them.
 * A 401 anywhere clears the stored bearer and surfaces a clear message
 * instead of silently retrying.
 */
export function useSession(): SessionState {
  const [session, setSession] = useState<Session | null>(readStoredSession);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [plans, setPlans] = useState<PlansListResponse | null>(null);
  const [connection, setConnection] = useState<ConnectionState>(session ? "connecting" : "ready");
  const [error, setError] = useState("");
  const [retryToken, setRetryToken] = useState(0);
  const creatingRef = useRef(false);

  useEffect(() => {
    onUnauthorized(() => {
      writeStoredSession(null);
      setSession(null);
      setProfile(null);
      setPlans(null);
      setConnection("ready");
      setError("Phiên đã hết hạn. Hãy tạo phiên demo mới.");
    });
    return () => onUnauthorized(null);
  }, []);

  useEffect(() => {
    if (!session) return;
    let live = true;
    const controller = new AbortController();
    // A background refetch after commit must not unmount the workspace while
    // its receipt is being shown. Initial session/profile loading still uses
    // the splash screen because there is no profile to keep on screen yet.
    if (!profile) setConnection("connecting");
    // F03.1: on load (and on any later refetch), read profile and plans
    // together — both calls fire before either settles, so a stale profile
    // never gets paired with plans from a different session/snapshot.
    Promise.all([
      api.getProfile(session.token, controller.signal),
      api.listPlans(session.token, controller.signal),
    ])
      .then(([profileResult, plansResult]) => {
        if (!live) return;
        setProfile(profileResult);
        setPlans(plansResult);
        setConnection("ready");
        setError("");
      })
      .catch((cause: unknown) => {
        if (!live) return;
        setConnection("error");
        // onUnauthorized already clears 401s with its own message; avoid
        // double-setting error for that case.
        if (!(cause instanceof Error) || cause.name !== "ApiError" || (cause as { status?: number }).status !== 401) {
          setError("Không tải được dữ liệu phiên. Kiểm tra kết nối API rồi thử lại.");
        }
      });
    return () => {
      live = false;
      controller.abort();
    };
  }, [session, retryToken]);

  const createSession = useCallback(async (profileId = "standard", ledgerVariant: "classic" | "expanded" = "classic") => {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setConnection("connecting");
    setError("");
    try {
      const result = await api.createSession(profileId, ledgerVariant);
      writeStoredSession(result);
      setSession(result);
    } catch {
      setConnection("error");
      setError("Không tạo được phiên demo. Kiểm tra kết nối API rồi thử lại.");
    } finally {
      creatingRef.current = false;
    }
  }, []);

  const refetch = useCallback(() => setRetryToken((value) => value + 1), []);

  return {
    session,
    profile,
    plans,
    connection,
    error,
    isReady: connection === "ready" && profile !== null,
    createSession,
    refetch,
  };
}
