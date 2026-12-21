import { ApiError, decide, decisionBody, getReview, getWorkitemReview, sendToPatient } from "../api";
import { CONV, TASK, WORKITEM, config, open } from "./fixtures";
function reply(status: number, body: unknown) { return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) } as Response); }
afterEach(() => vi.restoreAllMocks());
test("a review is fetched with the caller's own token, for this conversation only", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(() => reply(200, open));
  expect((await getReview(config, "tok", CONV)).task_id).toBe(TASK);
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe(`https://api.example.test/reviews/by-conversation/${CONV}`);
  expect((init!.headers as Record<string, string>).Authorization).toBe("Bearer tok");
});
test("a refusal carries the API's fixed code and nothing else", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(() => reply(403, { error: "forbidden" }));
  await expect(getReview(config, "tok", CONV)).rejects.toMatchObject({ status: 403, code: "forbidden" });
});
test("confirming a value sends accept_value with the value, the rationale and the version the specialist saw", () => {
  expect(decisionBody("accept_true", "because", 3)).toEqual({ action: "accept_value", value: "true", rationale: "because", expected_version: 3 });
  expect(decisionBody("accept_false", "because", 3)).toEqual({ action: "accept_value", value: "false", rationale: "because", expected_version: 3 });
  expect(decisionBody("defer", "ignored", 3)).toEqual({ action: "defer", expected_version: 3 });
});
test("a decision is posted to the task's decision route", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(() => reply(200, { status: "recorded" }));
  await decide(config, "tok", TASK, "request_information", "", 3);
  expect(fetchMock.mock.calls[0][0]).toBe(`https://api.example.test/reviews/${TASK}/decision`);
  expect(fetchMock.mock.calls[0][1]!.method).toBe("POST");
});
test("sending finds the signed-in agent's own communication and posts the text", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
    const u = String(url);
    if (u.endsWith("/users/me")) return reply(200, { id: "u1" });
    if (u.endsWith(`/messages/${CONV}`)) return reply(200, { participants: [{ purpose: "customer" }, { purpose: "agent", userId: "u1", messages: [{ id: "c1" }] }] });
    return reply(200, {});
  });
  await sendToPatient(config, "tok", CONV, "hello");
  const post = fetchMock.mock.calls.at(-1)!;
  expect(post[0]).toBe(`https://api.genesys.example.test/api/v2/conversations/messages/${CONV}/communications/c1/messages`);
  expect(JSON.parse(String(post[1]!.body))).toEqual({ textBody: "hello" });
});
test("sending fails when the agent has no open communication on the chat", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation((url) =>
    String(url).endsWith("/users/me") ? reply(200, { id: "u1" }) : reply(200, { participants: [{ purpose: "agent", userId: "someone-else", messages: [{ id: "c1" }] }] }));
  await expect(sendToPatient(config, "tok", CONV, "hello")).rejects.toBeInstanceOf(ApiError);
});
test("a workitem's review is fetched with the caller's own token, from the by-workitem route only", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(() => reply(200, open));
  expect((await getWorkitemReview(config, "tok", WORKITEM)).task_id).toBe(TASK);
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe(`https://api.example.test/reviews/by-workitem/${WORKITEM}`);
  expect((init!.headers as Record<string, string>).Authorization).toBe("Bearer tok");
});
test("a refused workitem carries the API's fixed code", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(() => reply(403, { error: "forbidden" }));
  await expect(getWorkitemReview(config, "tok", WORKITEM)).rejects.toMatchObject({ status: 403, code: "forbidden" });
});
