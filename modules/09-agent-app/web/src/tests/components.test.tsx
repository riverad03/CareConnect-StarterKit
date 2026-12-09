import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { SentimentHeader, SummaryReview, Suggestions, Transcript } from "../components";
import { config, nurseLine, patientLine, redFlagSet, set } from "./fixtures";

test("transcript shows speakers, text, entity chips and the automated label", () => {
  render(<Transcript utterances={[nurseLine, patientLine]} speakers={config.text.speakers}
                     automatedLabel={config.text.automated_label} waiting={config.text.waiting_text} />);
  const lines = screen.getAllByTestId("utterance");
  expect(lines[0]).toHaveTextContent("Nurse: Nurse line");
  expect(lines[1]).toHaveTextContent("Patient: I ran out");
  expect(screen.getByText("test pill")).toBeInTheDocument();
  expect(screen.getByText("Automated analysis.")).toBeInTheDocument();
});

test("suggestions show their source and passage, red flags stand out, and carry the AI label", async () => {
  render(<Suggestions sets={[redFlagSet, set]} />);
  const sets = screen.getAllByTestId("suggestion-set");
  expect(sets[0]).toHaveClass("red-flag");
  expect(screen.getAllByText("AI-generated.")).toHaveLength(2);
  await userEvent.click(screen.getByRole("button", { name: "Source: Leg and ankle swelling" }));
  expect(screen.getByText("Is it in one leg or both?")).toBeInTheDocument();
});

test("sentiment header is labeled automated", () => {
  render(<SentimentHeader sentiment={{ label: "NEGATIVE", score: 0.7 }} trend={[]} label="Automated analysis." />);
  expect(screen.getByText("negative")).toBeInTheDocument();
  expect(screen.getByText("Automated analysis.")).toBeInTheDocument();
});

test("the draft summary is labeled, editable and copied as edited", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  render(<SummaryReview summary={{ status: "ready", ai_label: "x", sections: { reason: "Refill." } }}
                        labels={config.summary_sections} reviewLabel={config.text.summary_label} />);
  expect(screen.getByText("Draft, review before use.")).toBeInTheDocument();
  const box = screen.getByLabelText("Draft call summary text");
  await userEvent.type(box, " Checked by nurse.");
  await userEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(writeText).toHaveBeenCalledWith("Reason:\nRefill. Checked by nurse.");
});

test("nothing is written to localStorage", async () => {
  const spy = vi.spyOn(Storage.prototype, "setItem");
  render(<Transcript utterances={[patientLine]} speakers={config.text.speakers} automatedLabel="a" waiting="w" />);
  render(<Suggestions sets={[set]} />);
  expect(spy).not.toHaveBeenCalled();
});
