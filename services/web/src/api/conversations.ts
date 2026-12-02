import { request } from "./client";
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

export function postConversationTurn(token: string, id: string, body: AgentTurnRequest, signal?: AbortSignal): Promise<AgentTurnResponse> {
  return postTurn(`/conversations/${encodeURIComponent(id)}/turns`, token, body, signal);
}
