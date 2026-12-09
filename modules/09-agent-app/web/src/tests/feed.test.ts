import { emptyFeed, reduce, sentimentTrend, summaryText } from "../feed";
import { messages, nurseLine, patientLine, redFlagSet, set } from "./fixtures";

test("backlog then live updates build the feed in order", () => {
  let s = reduce(emptyFeed, messages.backlog);
  s = reduce(s, messages.utterance);
  s = reduce(s, messages.suggestions);
  expect(s.utterances.map((u) => u.utterance_id)).toEqual([nurseLine.utterance_id, patientLine.utterance_id]); // by offset
  expect(s.sets.map((x) => x.set_id)).toEqual([redFlagSet.set_id, set.set_id]);                               // newest first
  expect(s.callSentiment?.label).toBe("NEUTRAL");
});

test("repeats and a backlog after live updates never duplicate", () => {
  let s = reduce(emptyFeed, messages.utterance);
  s = reduce(s, messages.utterance);
  s = reduce(s, messages.backlog);
  s = reduce(s, messages.backlog);
  expect(s.utterances).toHaveLength(2);
  expect(s.sets).toHaveLength(1);
});

test("call end and summary are kept", () => {
  const s = reduce(reduce(emptyFeed, messages.call_ended), messages.summary);
  expect(s.ended).toBe(true);
  expect(s.summary?.status).toBe("ready");
});

test("trend uses patient lines only", () => {
  const s = reduce(reduce(emptyFeed, messages.backlog), messages.utterance);
  expect(sentimentTrend(s).map((x) => x.label)).toEqual(["NEGATIVE"]);
});

test("summary text uses the scenario's labels and lists", () => {
  expect(summaryText({ reason: "Refill.", follow_ups: ["Call back."] }, [{ key: "reason", label: "Reason" }]))
    .toBe("Reason:\nRefill.\n\nfollow_ups:\n- Call back.");
});
