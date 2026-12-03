import { ApiError, request } from "./client";
import { postTurn } from "./realtime";
import type { AgentTurnRequest, AgentTurnResponse } from "./types";

export interface SavedConversation {
  id: string;
  title?: string;
  created_at?: string;
  messages?: { id: string; role: "user" | "assistant"; text: string }[];
}

export function listConversations(token: string): Promise<{ conversations: SavedConversation[] }> {
  return request("/conversations", { token });
}

export function createConversation(token: string): Promise<SavedConversation> {
  return request("/conversations", { method: "POST", token });
}

export function getConversation(token: string, id: string): Promise<SavedConversation> {
  return request(`/conversations/${encodeURIComponent(id)}`, { token });
}

export function deleteConversation(token: string, id: string): Promise<void> {
  return request(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE", token });
}

export class ChatImageError extends Error {}

export async function uploadConversationImage(token: string, id: string, snapshotId: string, image: ArrayBuffer, signal?: AbortSignal): Promise<{ attachment_id: string; text: string }> {
  try {
    return await request(`/conversations/${encodeURIComponent(id)}/image?snapshot_id=${encodeURIComponent(snapshotId)}`, {
      method: "POST", token, rawBody: image, signal, timeoutMs: 60_000,
    });
  } catch (cause) {
    if (cause instanceof ApiError && [413, 422, 429, 502, 503].includes(cause.status) && cause.detail) {
      throw new ChatImageError(`Chưa đọc được ảnh: ${cause.detail}`);
    }
    throw cause;
  }
}

export function postConversationTurn(token: string, id: string, body: AgentTurnRequest & { attachment_id?: string }, signal?: AbortSignal): Promise<AgentTurnResponse> {
  return postTurn(`/conversations/${encodeURIComponent(id)}/turns`, token, body, signal);
}
