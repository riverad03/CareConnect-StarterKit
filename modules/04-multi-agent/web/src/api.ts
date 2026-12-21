// The review API (module 04) and the one Genesys Cloud call that sends a message into the chat. Every call carries the specialist's own token.
import type { Action, AppConfig, ConversationReview } from "./types";
export class ApiError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}
async function call(url: string, token: string, init: RequestInit = {}): Promise<unknown> {
  const response = await fetch(url, { ...init, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...(init.headers ?? {}) } });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, typeof body?.error === "string" ? body.error : "error");
  return body;
}
export async function getReview(config: AppConfig, token: string, conversationId: string): Promise<ConversationReview> {
  return (await call(`${config.review_api_url}/reviews/by-conversation/${encodeURIComponent(conversationId)}`, token)) as ConversationReview;
}
/** The review for a workitem in the review queue (the patient is no longer in a chat). The API checks the specialist is the workitem's assignee. */
export async function getWorkitemReview(config: AppConfig, token: string, workitemId: string): Promise<ConversationReview> {
  return (await call(`${config.review_api_url}/reviews/by-workitem/${encodeURIComponent(workitemId)}`, token)) as ConversationReview;
}
export function decisionBody(action: Action, rationale: string, version: number) {
  if (action === "accept_true" || action === "accept_false") {
    return { action: "accept_value", value: action === "accept_true" ? "true" : "false", rationale, expected_version: version };
  }
  return { action, expected_version: version };
}
export async function decide(config: AppConfig, token: string, taskId: string, action: Action, rationale: string, version: number): Promise<void> {
  await call(`${config.review_api_url}/reviews/${encodeURIComponent(taskId)}/decision`, token, {
    method: "POST", body: JSON.stringify(decisionBody(action, rationale, version)),
  });
}
/** Send text into the patient's chat as the signed-in agent. Throws on any failure: the panel then offers Copy. */
export async function sendToPatient(config: AppConfig, token: string, conversationId: string, text: string): Promise<void> {
  const api = `https://api.${config.genesys_domain}/api/v2`;
  const me = (await call(`${api}/users/me`, token)) as { id: string };
  const conversation = (await call(`${api}/conversations/messages/${encodeURIComponent(conversationId)}`, token)) as {
    participants?: { purpose?: string; userId?: string; endTime?: string; messages?: { id?: string }[] }[];
  };
  const agent = (conversation.participants ?? []).find((p) => p.purpose === "agent" && p.userId === me.id && !p.endTime);
  const communicationId = agent?.messages?.[0]?.id;
  if (!communicationId) throw new ApiError(0, "no_agent_communication");
  await call(`${api}/conversations/messages/${encodeURIComponent(conversationId)}/communications/${encodeURIComponent(communicationId)}/messages`, token, {
    method: "POST", body: JSON.stringify({ textBody: text }),
  });
}
