// The panel: sign in, subscribe to this interaction's feed, render it.
// Genesys Cloud gives the conversation ID in the URL ({{gcConversationId}}).

import { useEffect, useReducer, useState } from "react";

import { signIn, type Token } from "./auth";
import { SentimentHeader, SummaryReview, Suggestions, Transcript } from "./components";
import { emptyFeed, reduce, sentimentTrend } from "./feed";
import { connectFeed } from "./socket";
import type { AppConfig } from "./types";

const ERRORS: Record<string, string> = {
  unauthorized: "Your sign-in expired. Sign in again.",
  forbidden: "You're not on this conversation, so its transcript isn't available.",
  unavailable: "Live assist is unavailable right now.",
};

export function App({ config, conversationId }: { config: AppConfig; conversationId: string | null }) {
  const [token, setToken] = useState<Token | null>(null);
  const [status, setStatus] = useState("signed out");
  const [problem, setProblem] = useState<string | null>(null);
  const [feed, dispatch] = useReducer(reduce, emptyFeed);

  useEffect(() => {
    if (!token || !conversationId) return;
    const conn = connectFeed(config.websocket_url, conversationId, token.accessToken, dispatch, setStatus);
    return () => conn.close();
  }, [token, conversationId, config.websocket_url]);

  useEffect(() => {
    if (feed.error === "unauthorized") setToken(null);
  }, [feed.error]);

  if (!conversationId) return <main><h1>{config.text.title}</h1><p className="muted">Open this panel from a call.</p></main>;

  return (
    <main>
      <header>
        <h1>{config.text.title}</h1>
        <span className={`status ${status.replace(" ", "-")}`}>{status}</span>
      </header>
      {feed.error && ERRORS[feed.error] && <p role="alert">{ERRORS[feed.error]}</p>}
      {!token ? (
        <section className="sign-in">
          <p>{config.text.sign_in_text}</p>
          <button type="button" onClick={async () => {
            setProblem(null);
            try { setToken(await signIn(config.oauth_client_id, config.genesys_domain)); }
            catch (e) { setProblem(e instanceof Error && e.message === "popup_blocked" ? "Allow popups for this panel, then try again." : "Sign-in didn't finish. Try again."); }
          }}>Sign in</button>
          {problem && <p role="alert">{problem}</p>}
        </section>
      ) : (
        <>
          <SentimentHeader sentiment={feed.callSentiment} trend={sentimentTrend(feed)} label={config.text.automated_label} />
          <Suggestions sets={feed.sets} />
          {feed.summary && <SummaryReview key={JSON.stringify(feed.summary.sections)} summary={feed.summary}
                                          labels={config.summary_sections} reviewLabel={config.text.summary_label} />}
          {feed.ended && !feed.summary && <p className="drafting" role="status">{config.text.drafting_text}</p>}
          <Transcript utterances={feed.utterances} speakers={config.text.speakers}
                      automatedLabel={config.text.automated_label} waiting={config.text.waiting_text} />
        </>
      )}
    </main>
  );
}
