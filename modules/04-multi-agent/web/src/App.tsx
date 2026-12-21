// The panel: sign in, find the review for this chat (Genesys Cloud gives the conversation ID in the URL), show it, record the
// specialist's decision, then show the result and the fixed wording for the patient. It polls the review API; nothing is pushed.
// The same panel opens on a workitem in the review queue (a patient who has left the chat): it then asks for the review by workitem, and the
// wording is for a follow-up: Copy only, since there is no chat to send it into.
import { useCallback, useEffect, useState } from "react";
import { ApiError, decide, getReview, getWorkitemReview, sendToPatient } from "./api";
import { signIn, type Token } from "./auth";
import { DecisionForm, ResultCard, ReviewDetail, type SendState } from "./components";
import type { Action, AppConfig, ConversationReview } from "./types";
export const POLL_MS = 4000;
const ERRORS: Record<string, string> = {
  unauthenticated: "Your sign-in expired. Sign in again.",
  forbidden: "You can't see this review: it needs the reviewer role, and a place on this chat or this workitem.",
  unavailable: "The review service is unavailable right now.",
};
export function App({ config, conversationId, workitemId = null }: { config: AppConfig; conversationId: string | null; workitemId?: string | null }) {
  const text = config.text;
  const onWorkitem = !!workitemId;
  const [token, setToken] = useState<Token | null>(null);
  const [review, setReview] = useState<ConversationReview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [send, setSend] = useState<SendState>("idle");
  const refresh = useCallback(async () => {
    if (!token || !(workitemId || conversationId)) return;
    try {
      setReview(workitemId ? await getWorkitemReview(config, token.accessToken, workitemId) : await getReview(config, token.accessToken, conversationId!));
      setProblem(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) { setReview(null); setProblem(null); return; }
      if (e instanceof ApiError && e.status === 401) setToken(null);
      setProblem(e instanceof ApiError ? e.code : "unavailable");
    }
  }, [config, token, conversationId, workitemId]);
  useEffect(() => {
    if (!token) return;
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [token, refresh]);
  if (!conversationId && !workitemId) return <main><h1>{text.title}</h1><p className="muted">Open this panel from a chat.</p></main>;
  const onDecide = async (action: Action, rationale: string) => {
    if (!token || !review?.review) return;
    setBusy(true); setNotice(null);
    try {
      await decide(config, token.accessToken, review.task_id, action, rationale, review.review.review_version);
    } catch (e) {
      const settled = e instanceof ApiError && ["wrong_state", "stale_review", "expired"].includes(e.code);
      setNotice(settled ? text.already_decided_text : text.decision_failed_text);
    }
    setBusy(false);
    await refresh();
  };
  const onSend = async (wording: string) => {
    if (!token || !conversationId || onWorkitem) return;
    try { await sendToPatient(config, token.accessToken, conversationId, wording); setSend("sent"); }
    catch { setSend("failed"); }
  };
  const onCopy = async (wording: string) => {
    try { await navigator.clipboard.writeText(wording); setSend("copied"); } catch { setSend("failed"); }
  };
  return (
    <main>
      <h1>{text.title}</h1>
      {problem && ERRORS[problem] && <p role="alert">{ERRORS[problem]}</p>}
      {!token ? (
        <section>
          <p>{text.sign_in_text}</p>
          <button type="button" onClick={async () => {
            setProblem(null);
            try { setToken(await signIn(config.oauth_client_id, config.genesys_domain)); }
            catch (e) { setNotice(e instanceof Error && e.message === "popup_blocked" ? "Allow popups for this panel, then try again." : "Sign-in didn't finish. Try again."); }
          }}>Sign in</button>
          {notice && <p role="alert">{notice}</p>}
        </section>
      ) : (
        <>
          {notice && <p role="alert">{notice}</p>}
          {!review && <p className="muted">{text.no_review_text}</p>}
          {review && !review.review && !review.answer && <p role="status">{text.working_text}</p>}
          {review?.review && <><ReviewDetail review={review.review} text={text} /><DecisionForm text={text} busy={busy} onDecide={onDecide} /></>}
          {review?.answer && <ResultCard answer={review.answer} text={text} send={send} onSend={onWorkitem ? undefined : onSend} onCopy={onCopy} />}
        </>
      )}
    </main>
  );
}
