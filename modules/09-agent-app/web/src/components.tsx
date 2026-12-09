// The panel's parts. Everything from modules 06 and 07 carries its label:
// automated analysis for transcript insights, the AI label for suggestions,
// and the review label for the draft summary. Nothing here is a diagnosis.

import { useState } from "react";

import { summaryText } from "./feed";
import type { AppConfig, Sentiment, SuggestionSet, Summary, Utterance } from "./types";

const lower = (s: string) => s.toLowerCase();

export function SentimentHeader({ sentiment, trend, label }: { sentiment?: Sentiment; trend: Sentiment[]; label: string }) {
  return (
    <section className="sentiment" aria-label="Patient sentiment">
      <div className="row">
        <strong>Patient sentiment:</strong>{" "}
        <span className={`pill ${sentiment ? lower(sentiment.label) : "none"}`}>{sentiment ? lower(sentiment.label) : "not yet"}</span>
      </div>
      <div className="trend" aria-label="Recent patient sentiment">
        {trend.map((s, i) => <span key={i} className={`dot ${lower(s.label)}`} title={lower(s.label)} />)}
      </div>
      <small className="label">{label}</small>
    </section>
  );
}

export function Suggestions({ sets }: { sets: SuggestionSet[] }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!sets.length) return null;
  return (
    <section className="suggestions" aria-label="Suggested next steps">
      <h2>Suggested next steps</h2>
      {sets.map((set) => (
        <div key={set.set_id} className={`set${set.red_flag ? " red-flag" : ""}`} data-testid="suggestion-set">
          <ol>
            {set.suggestions.map((s, i) => {
              const id = `${set.set_id}-${i}`;
              return (
                <li key={id}>
                  <span>{s.text}</span>
                  <button type="button" className="link" aria-expanded={open === id} onClick={() => setOpen(open === id ? null : id)}>
                    Source: {s.sources.map((x) => x.title).join(", ")}
                  </button>
                  {open === id && s.sources.map((x) => <blockquote key={x.doc_id}>{x.passage}</blockquote>)}
                </li>
              );
            })}
          </ol>
          <small className="label">{set.ai_label}</small>
        </div>
      ))}
    </section>
  );
}

export function Transcript({ utterances, speakers, automatedLabel, waiting }:
  { utterances: Utterance[]; speakers: AppConfig["text"]["speakers"]; automatedLabel: string; waiting: string }) {
  return (
    <section className="transcript" aria-label="Live transcript">
      <h2>Transcript</h2>
      {!utterances.length && <p className="muted">{waiting}</p>}
      {utterances.map((u) => (
        <div key={u.utterance_id} className={`line ${u.channel}`} data-testid="utterance">
          <strong>{speakers[u.channel] ?? speakers.unknown}:</strong> {u.text}
          {u.entities.length > 0 && (
            <div className="chips">
              {u.entities.map((e, i) => <span key={i} className={`chip ${lower(e.category)}`}>{e.text}</span>)}
            </div>
          )}
        </div>
      ))}
      {utterances.some((u) => u.entities.length) && <small className="label">{automatedLabel}</small>}
    </section>
  );
}

export function SummaryReview({ summary, labels, reviewLabel }:
  { summary: Summary; labels: AppConfig["summary_sections"]; reviewLabel: string }) {
  const [text, setText] = useState(() => summaryText(summary.sections, labels));
  const [copied, setCopied] = useState(false);
  if (summary.status !== "ready") return <section className="summary"><h2>Call summary</h2><p className="muted">No draft is available for this call.</p></section>;
  return (
    <section className="summary" aria-label="Draft call summary">
      <h2>Call summary</h2>
      <small className="label">{reviewLabel}</small>
      <textarea aria-label="Draft call summary text" value={text} rows={12} onChange={(e) => { setText(e.target.value); setCopied(false); }} />
      <button type="button" onClick={async () => { await navigator.clipboard.writeText(text); setCopied(true); }}>
        {copied ? "Copied" : "Copy"}
      </button>
    </section>
  );
}
