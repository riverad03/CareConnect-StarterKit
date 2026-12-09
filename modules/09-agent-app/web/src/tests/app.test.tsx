import { act, render, screen } from "@testing-library/react";

import { App } from "../App";
import * as auth from "../auth";
import * as socket from "../socket";
import type { ServerMessage } from "../types";
import { CONV, config, messages } from "./fixtures";

test("after hang-up the panel says the summary is coming, then shows it", async () => {
  let push: (m: ServerMessage) => void = () => undefined;
  vi.spyOn(socket, "connectFeed").mockImplementation((_u, _c, _t, onMessage) => { push = onMessage; return { close() {} }; });
  vi.spyOn(auth, "signIn").mockResolvedValue({ accessToken: "t", expiresAt: Date.now() + 60000 });
  render(<App config={config} conversationId={CONV} />);
  await act(async () => { screen.getByRole("button", { name: "Sign in" }).click(); });
  act(() => { push(messages.backlog); push(messages.call_ended); });
  expect(screen.getByRole("status")).toHaveTextContent("Drafting...");
  act(() => { push(messages.summary); });
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Draft call summary text")).toBeInTheDocument();
});
