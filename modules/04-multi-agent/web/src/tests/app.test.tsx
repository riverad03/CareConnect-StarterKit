import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import * as api from "../api";
import * as auth from "../auth";
import { CONV, TASK, WORKITEM, config, decided, noEvidence, open } from "./fixtures";
const TOKEN = { accessToken: "tok", expiresAt: Date.now() + 60000 };
async function signedIn() {
  vi.spyOn(auth, "signIn").mockResolvedValue(TOKEN);
  render(<App config={config} conversationId={CONV} />);
  await act(async () => { screen.getByRole("button", { name: "Sign in" }).click(); });
}
afterEach(() => vi.restoreAllMocks());
test("without a conversation the panel says to open it from a chat and calls nothing", () => {
  const fetchSpy = vi.spyOn(globalThis, "fetch");
  render(<App config={config} conversationId={null} />);
  expect(screen.getByText("Open this panel from a chat.")).toBeInTheDocument();
  expect(fetchSpy).not.toHaveBeenCalled();
});
test("before sign-in nothing is requested", () => {
  const get = vi.spyOn(api, "getReview");
  render(<App config={config} conversationId={CONV} />);
  expect(screen.getByText(config.text.sign_in_text)).toBeInTheDocument();
  expect(get).not.toHaveBeenCalled();
});
test("no review for the chat yet says so", async () => {
  vi.spyOn(api, "getReview").mockRejectedValue(new api.ApiError(404, "not_found"));
  await signedIn();
  expect(await screen.findByText(config.text.no_review_text)).toBeInTheDocument();
});
test("a task still being investigated shows the working text", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue({ task_id: TASK, task_ref: "x", state: "INVESTIGATING", ai_label: "AI-generated:" });
  await signedIn();
  expect(await screen.findByText(config.text.working_text)).toBeInTheDocument();
});
test("the evidence is shown with the AI-generated label, sources, the other side, gaps and the verifier", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(open);
  await signedIn();
  expect(await screen.findByText("Imaging confirms the condition.")).toBeInTheDocument();
  expect(screen.getByText("Earlier note says otherwise.")).toBeInTheDocument();
  expect(screen.getAllByText(/AI-generated:/).length).toBeGreaterThan(1);
  expect(screen.getByText("No referral found")).toBeInTheDocument();
  expect(screen.getByText(/supported: quotes match/)).toBeInTheDocument();
  expect(screen.getByText(/Some passages withheld/)).toBeInTheDocument();
});
test("a review with no evidence says so and shows no passage", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(noEvidence);
  await signedIn();
  expect(await screen.findByText(config.text.no_evidence_text)).toBeInTheDocument();
  expect(screen.queryByText("Imaging confirms the condition.")).not.toBeInTheDocument();
});
test("confirming a value needs a rationale; the other decisions don't", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(open);
  await signedIn();
  await screen.findByText("Imaging confirms the condition.");
  expect(screen.getByRole("button", { name: "Confirms" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Does not apply" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  await userEvent.type(screen.getByLabelText(config.text.rationale_label), "The note confirms it.");
  expect(screen.getByRole("button", { name: "Confirms" })).toBeEnabled();
});
test("a decision is sent with the review version that was shown, then the review is fetched again", async () => {
  const get = vi.spyOn(api, "getReview").mockResolvedValue(open);
  const decide = vi.spyOn(api, "decide").mockResolvedValue();
  await signedIn();
  await screen.findByText("Imaging confirms the condition.");
  await userEvent.type(screen.getByLabelText(config.text.rationale_label), "Because.");
  get.mockResolvedValue(decided);
  await userEvent.click(screen.getByRole("button", { name: "Confirms" }));
  expect(decide).toHaveBeenCalledWith(config, "tok", TASK, "accept_true", "Because.", 3);
  await waitFor(() => expect(screen.getByText("Not required")).toBeInTheDocument());
});
test("a review someone else already decided shows 'already decided'", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(open);
  vi.spyOn(api, "decide").mockRejectedValue(new api.ApiError(409, "wrong_state"));
  await signedIn();
  await screen.findByText("Imaging confirms the condition.");
  await userEvent.click(screen.getByRole("button", { name: "Later" }));
  expect(await screen.findByText(config.text.already_decided_text)).toBeInTheDocument();
});
test("any other failed decision says it was not saved", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(open);
  vi.spyOn(api, "decide").mockRejectedValue(new api.ApiError(500, "unavailable"));
  await signedIn();
  await screen.findByText("Imaging confirms the condition.");
  await userEvent.click(screen.getByRole("button", { name: "Later" }));
  expect(await screen.findByText(config.text.decision_failed_text)).toBeInTheDocument();
});
test("the result shows the fixed wording plus the pack's closing line, and Send puts it in the chat", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(decided);
  const send = vi.spyOn(api, "sendToPatient").mockResolvedValue();
  await signedIn();
  expect(await screen.findByText("Your record already shows it. Anything else?")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Send to patient" }));
  expect(send).toHaveBeenCalledWith(config, "tok", CONV, "Your record already shows it. Anything else?");
  expect(await screen.findByText("Sent.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Send to patient" })).not.toBeInTheDocument();
});
test("when the chat can't be written to, the panel says so and Copy still works", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(decided);
  vi.spyOn(api, "sendToPatient").mockRejectedValue(new api.ApiError(403, "forbidden"));
  const write = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
  await signedIn();
  await userEvent.click(await screen.findByRole("button", { name: "Send to patient" }));
  expect(await screen.findByText(config.text.send_failed_text)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Copy wording" }));
  expect(write).toHaveBeenCalledWith("Your record already shows it. Anything else?");
  expect(await screen.findByText("Copied.")).toBeInTheDocument();
});
test("a refusal from the review API explains it and shows no review", async () => {
  vi.spyOn(api, "getReview").mockRejectedValue(new api.ApiError(403, "forbidden"));
  await signedIn();
  expect(await screen.findByRole("alert")).toHaveTextContent(/reviewer role/);
});
test("an expired sign-in goes back to the sign-in prompt", async () => {
  vi.spyOn(api, "getReview").mockRejectedValue(new api.ApiError(401, "unauthenticated"));
  await signedIn();
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
});
// ------------------------------------------------------------------ on a workitem (the patient is no longer in a chat)
async function signedInOnWorkitem() {
  vi.spyOn(auth, "signIn").mockResolvedValue(TOKEN);
  render(<App config={config} conversationId={null} workitemId={WORKITEM} />);
  await act(async () => { screen.getByRole("button", { name: "Sign in" }).click(); });
}
test("on a workitem the review is asked for by workitem, never by conversation", async () => {
  const byChat = vi.spyOn(api, "getReview");
  const byItem = vi.spyOn(api, "getWorkitemReview").mockResolvedValue(open);
  await signedInOnWorkitem();
  expect(await screen.findByText("Imaging confirms the condition.")).toBeInTheDocument();
  expect(byItem).toHaveBeenCalledWith(config, "tok", WORKITEM);
  expect(byChat).not.toHaveBeenCalled();
});
test("on a chat the workitem route is never used", async () => {
  const byItem = vi.spyOn(api, "getWorkitemReview");
  vi.spyOn(api, "getReview").mockResolvedValue(open);
  await signedIn();
  await screen.findByText("Imaging confirms the condition.");
  expect(byItem).not.toHaveBeenCalled();
});
test("a decision on a workitem is sent the same way, with the version shown, and the result follows", async () => {
  const get = vi.spyOn(api, "getWorkitemReview").mockResolvedValue(open);
  const decide = vi.spyOn(api, "decide").mockResolvedValue();
  await signedInOnWorkitem();
  await screen.findByText("Imaging confirms the condition.");
  await userEvent.type(screen.getByLabelText(config.text.rationale_label), "Because.");
  get.mockResolvedValue(decided);
  await userEvent.click(screen.getByRole("button", { name: "Confirms" }));
  expect(decide).toHaveBeenCalledWith(config, "tok", TASK, "accept_true", "Because.", 3);
  await waitFor(() => expect(screen.getByText("Not required")).toBeInTheDocument());
});
test("after a decision on a workitem the fixed wording is for a follow-up: Copy, and no Send to patient", async () => {
  vi.spyOn(api, "getWorkitemReview").mockResolvedValue(decided);
  const send = vi.spyOn(api, "sendToPatient").mockResolvedValue();
  const write = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
  await signedInOnWorkitem();
  expect(await screen.findByText("Your record already shows it. Anything else?")).toBeInTheDocument();
  expect(screen.getByText(config.text.follow_up_heading)).toBeInTheDocument();
  expect(screen.getByText(config.text.follow_up_note)).toBeInTheDocument();
  expect(screen.queryByText(config.text.patient_heading)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Send to patient" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Copy wording" }));
  expect(write).toHaveBeenCalledWith("Your record already shows it. Anything else?");
  expect(await screen.findByText("Copied.")).toBeInTheDocument();
  expect(send).not.toHaveBeenCalled();
});
test("on a chat the result still has Send to patient and the patient heading", async () => {
  vi.spyOn(api, "getReview").mockResolvedValue(decided);
  await signedIn();
  expect(await screen.findByRole("button", { name: "Send to patient" })).toBeInTheDocument();
  expect(screen.getByText(config.text.patient_heading)).toBeInTheDocument();
  expect(screen.queryByText(config.text.follow_up_heading)).not.toBeInTheDocument();
});
test("a workitem the specialist doesn't hold explains the refusal and shows no review", async () => {
  vi.spyOn(api, "getWorkitemReview").mockRejectedValue(new api.ApiError(403, "forbidden"));
  await signedInOnWorkitem();
  expect(await screen.findByRole("alert")).toHaveTextContent(/workitem/);
  expect(screen.queryByText("Imaging confirms the condition.")).not.toBeInTheDocument();
});
test("a workitem with no review yet says so", async () => {
  vi.spyOn(api, "getWorkitemReview").mockRejectedValue(new api.ApiError(404, "not_found"));
  await signedInOnWorkitem();
  expect(await screen.findByText(config.text.no_review_text)).toBeInTheDocument();
});
