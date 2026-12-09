// The WebSocket to module 09. Connect, subscribe with the agent's token
// (browsers can't send an auth header on a WebSocket; the token goes in the
// first message, never in the URL), apply what arrives, and reconnect after a
// drop. A reconnect subscribes again and gets the backlog again.

import type { ServerMessage } from "./types";

export const BACKOFF_SECONDS = [1, 2, 5, 10];

export interface FeedConnection { close(): void }

export function connectFeed(url: string, conversationId: string, token: string,
                            onMessage: (m: ServerMessage) => void,
                            onStatus: (s: "connecting" | "live" | "retrying" | "stopped") => void,
                            makeSocket: (url: string) => WebSocket = (u) => new WebSocket(u)): FeedConnection {
  let attempt = 0;
  let stopped = false;
  let socket: WebSocket | undefined;
  let timer: number | undefined;

  const open = () => {
    onStatus(attempt === 0 ? "connecting" : "retrying");
    socket = makeSocket(url);
    socket.onopen = () => {
      socket!.send(JSON.stringify({ action: "subscribe", conversation_id: conversationId, token }));
    };
    socket.onmessage = (event) => {
      const message = JSON.parse(String(event.data)) as ServerMessage;
      if (message.type === "backlog") { attempt = 0; onStatus("live"); }
      if (message.type === "error" && (message.code === "unauthorized" || message.code === "forbidden")) stopped = true;
      onMessage(message);
    };
    socket.onclose = () => {
      if (stopped) { onStatus("stopped"); return; }
      const wait = BACKOFF_SECONDS[Math.min(attempt, BACKOFF_SECONDS.length - 1)];
      attempt += 1;
      onStatus("retrying");
      timer = window.setTimeout(open, wait * 1000);
    };
  };
  open();
  return {
    close() { stopped = true; if (timer) window.clearTimeout(timer); socket?.close(); },
  };
}
