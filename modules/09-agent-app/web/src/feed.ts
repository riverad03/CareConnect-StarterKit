// The live feed as a pure reducer. Every update is keyed, so a repeat or an
// out-of-order delivery replaces instead of adding a line twice.

import type { Sentiment, ServerMessage, SuggestionSet, Summary, Utterance } from "./types";

export interface FeedState {
  utterances: Utterance[];          // by offset
  sets: SuggestionSet[];            // newest first
  callSentiment?: Sentiment;
  ended: boolean;
  summary?: Summary;
  error?: string;
}

export const emptyFeed: FeedState = { utterances: [], sets: [], ended: false };

function mergeUtterances(current: Utterance[], incoming: Utterance[]): Utterance[] {
  const byId = new Map(current.map((u) => [u.utterance_id, u]));
  for (const u of incoming) byId.set(u.utterance_id, u);
  return [...byId.values()].sort((a, b) => a.offset_ms - b.offset_ms);
}

function mergeSets(current: SuggestionSet[], incoming: SuggestionSet[]): SuggestionSet[] {
  const byId = new Map(current.map((s) => [s.set_id, s]));
  for (const s of incoming) byId.set(s.set_id, s);
  return [...byId.values()].sort((a, b) => b.created_ms - a.created_ms);
}

export function reduce(state: FeedState, message: ServerMessage): FeedState {
  switch (message.type) {
    case "backlog":
      return {
        ...state,
        utterances: mergeUtterances(state.utterances, message.utterances),
        sets: mergeSets(state.sets, message.suggestion_sets),
        callSentiment: message.call_sentiment ?? state.callSentiment,
        ended: state.ended || Boolean(message.ended),
        summary: message.summary ?? state.summary,
        error: undefined,
      };
    case "utterance":
      return { ...state, utterances: mergeUtterances(state.utterances, [message.utterance]),
               callSentiment: message.call_sentiment ?? state.callSentiment };
    case "call_ended":
      return { ...state, ended: true, callSentiment: message.call_sentiment ?? state.callSentiment };
    case "suggestions":
      return { ...state, sets: mergeSets(state.sets, [message.set]) };
    case "summary":
      return { ...state, summary: message.summary };
    case "error":
      return { ...state, error: message.code };
  }
}

/** The last n patient sentiment labels, oldest first, for the trend strip. */
export function sentimentTrend(state: FeedState, n = 10): Sentiment[] {
  return state.utterances.filter((u) => u.channel === "patient" && u.sentiment).map((u) => u.sentiment!).slice(-n);
}

/** The summary as plain text, for the copy button. */
export function summaryText(sections: Record<string, string | string[]>, labels: { key: string; label: string }[]): string {
  const known = new Map(labels.map((l) => [l.key, l.label]));
  return Object.entries(sections)
    .map(([key, value]) => `${known.get(key) ?? key}:\n${Array.isArray(value) ? value.map((v) => `- ${v}`).join("\n") : value}`)
    .join("\n\n");
}
