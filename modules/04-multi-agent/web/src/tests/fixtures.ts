// Made-up wording and a made-up review: the tests never read the scenario pack (a copy of this folder must pass on its own).
import type { AppConfig, ConversationReview } from "../types";
export const CONV = "123e4567-e89b-12d3-a456-426614174000";
export const WORKITEM = "323e4567-e89b-12d3-a456-426614174000";
export const TASK = "tsk_" + "A".repeat(32);
export const config: AppConfig = {
  review_api_url: "https://api.example.test", oauth_client_id: "client-1", genesys_domain: "genesys.example.test",
  text: {
    title: "Review panel", sign_in_text: "Sign in to see the review.", working_text: "Reading the documents.", no_review_text: "No review for this chat yet.",
    criterion_heading: "Checked for", evidence_heading: "Passages", contradictions_heading: "Against", gaps_heading: "Gaps", withheld_text: "Some passages withheld",
    verifier_heading: "Second check", no_evidence_text: "No document evidence found.", ai_notice: "Summary of the documents. Not a diagnosis.",
    rationale_label: "Why", actions: { accept_true: "Confirms", accept_false: "Does not apply", reject_candidate: "Reject", request_information: "More information", defer: "Later" },
    already_decided_text: "Already decided.", decision_failed_text: "Not saved.", result_heading: "Result",
    result_labels: { not_required: "Not required", required: "Required", more_information_needed: "More needed", needs_info: "More needed", unresolved: "No answer" },
    patient_heading: "Wording for the patient", anything_else: "Anything else?", send_label: "Send to patient", copy_label: "Copy wording",
    sent_text: "Sent.", copied_text: "Copied.", send_failed_text: "Could not send. Copy it.",
    follow_up_heading: "Wording for a follow-up", follow_up_note: "The patient has left the chat.",
  },
};
export const open: ConversationReview = {
  task_id: TASK, task_ref: "tsk_AAAA…AAAA", state: "REVIEW_PENDING", ai_label: "AI-generated:",
  review: {
    task_ref: "tsk_AAAA…AAAA", criterion_id: "fact_one", candidate: "supports_true", review_version: 3,
    evidence: [
      { id: "e1", side: "support", document: "d1", version: 1, source_type: "specialist_note", date: "2026-08-20", quote: "Imaging confirms the condition.", interpretation: "Confirms it." },
      { id: "e2", side: "contradiction", document: "d2", version: 1, source_type: "progress_note", date: "2026-06-12", quote: "Earlier note says otherwise.", interpretation: "Disagrees." },
    ],
    gaps: ["No referral found"], verifier: { status: "supported", reason: "quotes match" }, ai_label: "AI-generated:", withheld: ["p9"],
  },
};
export const noEvidence: ConversationReview = {
  ...open, review: { ...open.review!, evidence: [], gaps: [], withheld: [], notice: "no document evidence found" },
};
export const decided: ConversationReview = {
  task_id: TASK, task_ref: "tsk_AAAA…AAAA", state: "DECIDED", ai_label: "AI-generated:",
  answer: { status: "final", determination: "not_required", reason_code: "documented", message: "Your record already shows it." },
};
