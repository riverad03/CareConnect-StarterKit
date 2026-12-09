// Messages from module 09's WebSocket. They match schemas/ws_*.schema.json
// (src/tests/contracts.test.ts checks the recorded fixtures against them).

export type SentimentLabel = "POSITIVE" | "NEGATIVE" | "NEUTRAL" | "MIXED";
export interface Sentiment { label: SentimentLabel; score: number }

export interface Entity { category: "MEDICATION" | "MEDICAL_CONDITION" | "TEST_TREATMENT_PROCEDURE"; text: string }

export interface Utterance {
  utterance_id: string;
  offset_ms: number;
  channel: "patient" | "nurse" | "unknown";
  text: string;
  entities: Entity[];
  sentiment?: Sentiment;
}

export interface Source { doc_id: string; title: string; passage: string }
export interface Suggestion { text: string; origin: "model" | "rule"; sources: Source[] }
export interface SuggestionSet { set_id: string; created_ms: number; red_flag: boolean; ai_label: string; suggestions: Suggestion[] }

export type SectionValue = string | string[];
export interface Summary { status: "ready" | "unavailable"; ai_label: string; sections: Record<string, SectionValue> }

export type ServerMessage =
  | { type: "backlog"; conversation_id: string; part: number; parts: number; utterances: Utterance[];
      suggestion_sets: SuggestionSet[]; call_sentiment?: Sentiment; ended?: boolean; summary?: Summary }
  | { type: "utterance"; conversation_id: string; utterance: Utterance; call_sentiment?: Sentiment }
  | { type: "call_ended"; conversation_id: string; call_sentiment?: Sentiment }
  | { type: "suggestions"; conversation_id: string; set: SuggestionSet }
  | { type: "summary"; conversation_id: string; summary: Summary }
  | { type: "error"; code: "unauthorized" | "forbidden" | "invalid_request" | "unknown_action" | "unavailable" };

// config.json, written by Terraform at deploy (infra/hosting.tf). Story wording comes from the scenario pack.
export interface AppConfig {
  websocket_url: string;
  oauth_client_id: string;
  genesys_domain: string;            // for example usw2.pure.cloud
  ai_label: string;
  text: {
    title: string;
    speakers: Record<"patient" | "nurse" | "unknown", string>;
    automated_label: string;
    summary_label: string;
    waiting_text: string;
    sign_in_text: string;
    drafting_text: string;
  };
  summary_sections: { key: string; label: string }[];
}
