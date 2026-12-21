// What config.json holds (written by Terraform; the wording comes from the scenario pack) and what the review API returns.
export interface PanelText {
  title: string; sign_in_text: string; working_text: string; no_review_text: string;
  criterion_heading: string; evidence_heading: string; contradictions_heading: string; gaps_heading: string;
  withheld_text: string; verifier_heading: string; no_evidence_text: string; ai_notice: string;
  rationale_label: string; actions: Record<string, string>; already_decided_text: string; decision_failed_text: string;
  result_heading: string; result_labels: Record<string, string>; patient_heading: string; anything_else: string;
  send_label: string; copy_label: string; sent_text: string; copied_text: string; send_failed_text: string;
  follow_up_heading: string; follow_up_note: string;
}
export interface AppConfig { review_api_url: string; oauth_client_id: string; genesys_domain: string; text: PanelText }
export interface Evidence {
  id: string; side: "support" | "contradiction"; document: string; version: number; source_type: string; date: string;
  quote: string; interpretation: string;
}
export interface ReviewView {
  task_ref: string; criterion_id: string; candidate: string; review_version: number; evidence: Evidence[]; gaps: string[];
  verifier: { status: string; reason?: string }; ai_label: string; withheld?: string[]; notice?: string;
}
export interface Answer { status: "final" | "needs_info" | "unresolved"; determination?: string; reason_code?: string; message: string }
export interface ConversationReview { task_id: string; task_ref: string; state: string; ai_label: string; review?: ReviewView; answer?: Answer }
export type Action = "accept_true" | "accept_false" | "reject_candidate" | "request_information" | "defer";
