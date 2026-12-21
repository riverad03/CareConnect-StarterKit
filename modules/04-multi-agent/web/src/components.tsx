import { useState } from "react";
import type { Action, Answer, PanelText, ReviewView } from "./types";
const NEEDS_RATIONALE: Action[] = ["accept_true", "accept_false"];
const ACTIONS: Action[] = ["accept_true", "accept_false", "reject_candidate", "request_information", "defer"];
/** The investigator's findings. Always labeled AI-generated (the label comes from the server), never a diagnosis. */
export function ReviewDetail({ review, text }: { review: ReviewView; text: PanelText }) {
  const support = review.evidence.filter((e) => e.side === "support");
  const against = review.evidence.filter((e) => e.side === "contradiction");
  const item = (e: ReviewView["evidence"][number]) => (
    <article key={e.id} className="evidence">
      <span className={`pill ${e.side}`}>{e.source_type}</span> <span className="muted">{e.date}</span>
      <blockquote>{e.quote}</blockquote>
      <p className="ai">{review.ai_label} {e.interpretation}</p>
    </article>
  );
  return (
    <section aria-label={text.title}>
      <p className="ai">{review.ai_label} {text.ai_notice}</p>
      <h2>{text.criterion_heading}</h2>
      <p>{review.criterion_id}</p>
      {review.notice && <p role="note">{text.no_evidence_text}</p>}
      {support.length > 0 && <><h2>{text.evidence_heading}</h2>{support.map(item)}</>}
      {against.length > 0 && <><h2>{text.contradictions_heading}</h2>{against.map(item)}</>}
      {review.gaps.length > 0 && <><h2>{text.gaps_heading}</h2><ul>{review.gaps.map((g, i) => <li key={i}>{g}</li>)}</ul></>}
      {(review.withheld?.length ?? 0) > 0 && <p className="muted">{text.withheld_text} ({review.withheld!.length})</p>}
      <h2>{text.verifier_heading}</h2>
      <p>{review.verifier.status}{review.verifier.reason ? `: ${review.verifier.reason}` : ""}</p>
    </section>
  );
}
/** The decision buttons. Confirming a value needs a rationale, the way the API requires it. */
export function DecisionForm({ text, busy, onDecide }: { text: PanelText; busy: boolean; onDecide: (action: Action, rationale: string) => void }) {
  const [rationale, setRationale] = useState("");
  const needsRationale = (a: Action) => NEEDS_RATIONALE.includes(a);
  return (
    <section>
      <label>{text.rationale_label}
        <textarea value={rationale} maxLength={500} onChange={(e) => setRationale(e.target.value)} />
      </label>
      {ACTIONS.map((action) => (
        <button key={action} type="button" disabled={busy || (needsRationale(action) && rationale.trim() === "")}
                onClick={() => onDecide(action, rationale.trim())}>{text.actions[action] ?? action}</button>
      ))}
    </section>
  );
}
export type SendState = "idle" | "sent" | "failed" | "copied";
/** The result and the fixed patient wording: Send to patient, or Copy when the chat can't be written to from here.
 *  On a workitem the patient is no longer in a chat: no Send, the wording is for a follow-up, Copy only (`onSend` is omitted). */
export function ResultCard({ answer, text, send, onSend, onCopy }: {
  answer: Answer; text: PanelText; send: SendState; onSend?: (wording: string) => void; onCopy: (wording: string) => void;
}) {
  const label = text.result_labels[answer.determination ?? answer.status] ?? "";
  const wording = `${answer.message} ${text.anything_else}`.trim();
  return (
    <section aria-label={text.result_heading}>
      <h2>{text.result_heading}</h2>
      <p><strong>{label}</strong></p>
      <h2>{onSend ? text.patient_heading : text.follow_up_heading}</h2>
      {!onSend && <p className="muted">{text.follow_up_note}</p>}
      <p className="wording">{wording}</p>
      {onSend && send !== "sent" && <button type="button" onClick={() => onSend(wording)}>{text.send_label}</button>}
      <button type="button" onClick={() => onCopy(wording)}>{text.copy_label}</button>
      {send === "sent" && <p role="status">{text.sent_text}</p>}
      {send === "copied" && <p role="status">{text.copied_text}</p>}
      {send === "failed" && <p role="alert">{text.send_failed_text}</p>}
    </section>
  );
}
