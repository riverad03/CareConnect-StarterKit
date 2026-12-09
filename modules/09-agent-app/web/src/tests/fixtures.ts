// Recorded messages (synthetic) used by the component tests. contracts.test.ts
// checks them against schemas/ws_*.schema.json, so the app and the server
// agree on the shapes.
import type { AppConfig, ServerMessage, SuggestionSet, Utterance } from "../types";

export const CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d";

export const patientLine: Utterance = {
  utterance_id: "utt-0002", offset_ms: 4200, channel: "patient", text: "I ran out of my test pill and my ankles are swollen.",
  entities: [{ category: "MEDICATION", text: "test pill" }, { category: "MEDICAL_CONDITION", text: "ankles are swollen" }],
  sentiment: { label: "NEGATIVE", score: 0.8 },
};
export const nurseLine: Utterance = { utterance_id: "utt-0001", offset_ms: 1000, channel: "nurse", text: "Nurse line, how can I help?", entities: [] };

export const set: SuggestionSet = {
  set_id: "5d2c1b0a9f8e4d7c6b5a4f3e2d1c0b9a", created_ms: 1793372403000, red_flag: false, ai_label: "AI-generated.",
  suggestions: [{ text: "Ask whether the swelling is in one leg or both.", origin: "model",
                  sources: [{ doc_id: "leg-ankle-swelling", title: "Leg and ankle swelling", passage: "Is it in one leg or both?" }] }],
};
export const redFlagSet: SuggestionSet = {
  ...set, set_id: "6e3d2c1b0a9f8e4d7c6b5a4f3e2d1c0b", created_ms: 1793372409000, red_flag: true,
  suggestions: [{ text: "Escalate now.", origin: "rule", sources: [{ doc_id: "escalate", title: "Escalation", passage: "Stay on the line." }] }],
};

export const messages: Record<string, ServerMessage> = {
  backlog: { type: "backlog", conversation_id: CONV, part: 1, parts: 1, utterances: [patientLine], suggestion_sets: [set],
             call_sentiment: { label: "NEGATIVE", score: 0.6 }, ended: false },
  utterance: { type: "utterance", conversation_id: CONV, utterance: nurseLine, call_sentiment: { label: "NEUTRAL", score: 0.5 } },
  suggestions: { type: "suggestions", conversation_id: CONV, set: redFlagSet },
  call_ended: { type: "call_ended", conversation_id: CONV },
  summary: { type: "summary", conversation_id: CONV, summary: { status: "ready", ai_label: "AI-generated draft.",
             sections: { reason: "Ran out of a medication.", follow_ups: ["Refill today."] } } },
  error: { type: "error", code: "forbidden" },
};

export const config: AppConfig = {
  websocket_url: "wss://example.test/live", oauth_client_id: "client", genesys_domain: "example.test", ai_label: "AI-generated.",
  text: { title: "Assist", speakers: { patient: "Patient", nurse: "Nurse", unknown: "Speaker" },
          automated_label: "Automated analysis.", summary_label: "Draft, review before use.",
          waiting_text: "Waiting...", sign_in_text: "Sign in.", drafting_text: "Drafting..." },
  summary_sections: [{ key: "reason", label: "Reason" }, { key: "follow_ups", label: "Follow-up" }],
};
