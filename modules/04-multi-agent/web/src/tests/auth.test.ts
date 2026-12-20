import { base64url, challengeFor, randomString } from "../auth";
test("the PKCE challenge is the base64url SHA-256 of the verifier (RFC 7636 example)", async () => {
  // RFC 7636 appendix B's published example values, not secrets.
  const verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"; // pragma: allowlist secret
  const challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"; // pragma: allowlist secret
  expect(await challengeFor(verifier)).toBe(challenge);
});
test("random strings are the right length, from the allowed characters, and differ", () => {
  const a = randomString(64), b = randomString(64);
  expect(a).toMatch(/^[A-Za-z0-9\-._~]{64}$/);
  expect(a).not.toBe(b);
});
test("base64url has no padding or unsafe characters", () => {
  expect(base64url(new Uint8Array([251, 255, 254]).buffer)).toBe("-__-");
});
