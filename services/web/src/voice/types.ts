/**
 * Shared voice UI state. The real WebRTC provider adapter (F07, blocked on
 * AI A02-A06 and BE B08 per docs/release-plan-fe.md) does not exist yet.
 * This module only types the states the input bar renders; it never invents
 * a transcript or a financial result.
 */
export type VoiceState = "idle" | "listening" | "processing" | "speaking";

export type MicPermissionState = "unknown" | "granted" | "denied" | "unavailable";
