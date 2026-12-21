import { createRoot } from "react-dom/client";
import { App } from "./App";
import { finishPopup } from "./auth";
import "./styles.css";
import type { AppConfig } from "./types";
async function start() {
  if (finishPopup()) return;                       // this window is the sign-in popup
  const root = createRoot(document.getElementById("root")!);
  const response = await fetch("./config.json", { cache: "no-store" });
  if (!response.ok) {
    root.render(<p>Configuration not found. Re-run the module's deploy.</p>);
    return;
  }
  const config = (await response.json()) as AppConfig;
  const query = new URLSearchParams(window.location.search);
  // The chat widget passes conversationId, the workitem widget passes workitemId (infra/investigation_panel.tf).
  root.render(<App config={config} conversationId={query.get("conversationId")} workitemId={query.get("workitemId")} />);
}
void start();
