// Sign in with Genesys Cloud: Authorization Code with PKCE, in a popup.
//
// Genesys Cloud's login page can't be shown inside the workspace's iframe, so
// the app opens it in a popup (the widget's sandbox allows popups). The popup
// comes back to index.html with ?code=..., hands the code to the app with
// postMessage, and closes. The code verifier never leaves this window's
// memory, and the token is kept in memory only: nothing is stored.

export interface Token { accessToken: string; expiresAt: number }

const VERIFIER_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~";

export function randomString(length = 64): string {
  const bytes = new Uint8Array(length);
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => VERIFIER_CHARS[b % VERIFIER_CHARS.length]).join("");
}

export function base64url(bytes: ArrayBuffer): string {
  let binary = "";
  for (const b of new Uint8Array(bytes)) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function challengeFor(verifier: string): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(digest);
}

export function redirectUri(): string {
  return `${window.location.origin}${window.location.pathname}`;
}

/** In the popup: pass the code back to the app and close. Returns true if this window was the popup. */
export function finishPopup(): boolean {
  const params = new URLSearchParams(window.location.search);
  const code = params.get("code");
  if (!code || !window.opener) return false;
  window.opener.postMessage({ careconnectAuth: true, code, state: params.get("state") }, window.location.origin);
  window.close();
  return true;
}

/** In the app: open the popup and wait for the token. Must be called from a click (popups need a user gesture). */
export async function signIn(clientId: string, genesysDomain: string): Promise<Token> {
  const verifier = randomString();
  const state = randomString(24);
  const query = new URLSearchParams({
    response_type: "code", client_id: clientId, redirect_uri: redirectUri(), state,
    code_challenge: await challengeFor(verifier), code_challenge_method: "S256",
  });
  const popup = window.open(`https://login.${genesysDomain}/oauth/authorize?${query}`, "careconnect-sign-in", "width=520,height=640");
  if (!popup) throw new Error("popup_blocked");

  const code = await new Promise<string>((resolve, reject) => {
    const timer = window.setInterval(() => {
      if (popup.closed) { cleanup(); reject(new Error("sign_in_closed")); }
    }, 500);
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || !event.data?.careconnectAuth) return;
      cleanup();
      if (event.data.state !== state || typeof event.data.code !== "string") reject(new Error("sign_in_state_mismatch"));
      else resolve(event.data.code);
    };
    const cleanup = () => { window.clearInterval(timer); window.removeEventListener("message", onMessage); };
    window.addEventListener("message", onMessage);
  });

  const response = await fetch(`https://login.${genesysDomain}/oauth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: redirectUri(),
                                client_id: clientId, code_verifier: verifier }),
  });
  if (!response.ok) throw new Error(`token_exchange_${response.status}`);
  const body = await response.json();
  return { accessToken: body.access_token, expiresAt: Date.now() + (Number(body.expires_in) || 3600) * 1000 };
}
