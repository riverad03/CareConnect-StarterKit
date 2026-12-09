import { base64url, challengeFor, randomString } from "../auth";
import { connectFeed } from "../socket";
import { CONV, messages } from "./fixtures";

test("PKCE verifier and S256 challenge follow RFC 7636", async () => {
  const v = randomString();
  expect(v).toMatch(/^[A-Za-z0-9\-._~]{43,128}$/);
  // RFC 7636 appendix B example (a public test vector, recorded as reviewed in .secrets.baseline).
  expect(await challengeFor("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")).toBe("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM");
  expect(base64url(new Uint8Array([251, 255]).buffer)).toBe("-_8");
});

class FakeSocket {
  sent: string[] = [];
  onopen?: () => void; onmessage?: (e: { data: string }) => void; onclose?: () => void;
  send(data: string) { this.sent.push(data); }
  close() { this.onclose?.(); }
}

test("subscribes with the token in the first message, never in the URL, and reconnects after a drop", () => {
  vi.useFakeTimers();
  const sockets: FakeSocket[] = [];
  const urls: string[] = [];
  const received: string[] = [];
  const statuses: string[] = [];
  const make = (u: string) => { urls.push(u); const s = new FakeSocket(); sockets.push(s); return s as unknown as WebSocket; };
  const conn = connectFeed("wss://example.test/live", CONV, "tok-123", (m) => received.push(m.type), (s) => statuses.push(s), make);
  sockets[0].onopen!();
  expect(JSON.parse(sockets[0].sent[0])).toEqual({ action: "subscribe", conversation_id: CONV, token: "tok-123" });
  expect(urls[0]).not.toContain("tok-123");
  sockets[0].onmessage!({ data: JSON.stringify(messages.backlog) });
  sockets[0].onclose!();
  vi.advanceTimersByTime(1000);
  expect(sockets).toHaveLength(2);           // reconnected, and will subscribe again
  expect(received).toEqual(["backlog"]);
  expect(statuses).toContain("live");
  conn.close();
  vi.useRealTimers();
});

test("a forbidden reply stops reconnecting", () => {
  vi.useFakeTimers();
  const sockets: FakeSocket[] = [];
  const make = () => { const s = new FakeSocket(); sockets.push(s); return s as unknown as WebSocket; };
  connectFeed("wss://example.test/live", CONV, "tok", () => undefined, () => undefined, make);
  sockets[0].onmessage!({ data: JSON.stringify(messages.error) });
  sockets[0].onclose!();
  vi.advanceTimersByTime(20000);
  expect(sockets).toHaveLength(1);
  vi.useRealTimers();
});
