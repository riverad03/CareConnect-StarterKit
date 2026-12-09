"""Browser test: a patient uses the Messenger widget on the local test page (eval E5 step 1, through the real UI).

Opt-in. Drives Google Chrome (Playwright, channel "chrome") against the test
page that `terraform apply` writes to infra/.build/test-page.html, so it covers
what a demo audience sees: the Messenger launcher, the bot's prompts and the
handoff, not just the WebSocket protocol.

    export CARECONNECT_SANDBOX=1
    source ../../scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
    export CARECONNECT_TEST_FAMILY_NAME=... CARECONNECT_TEST_BIRTH_DATE=YYYY-MM-DD CARECONNECT_TEST_POSTAL_CODE=...
    (cd infra/.build && python3 -m http.server 8000 --bind 127.0.0.1) &
    pytest tests/sandbox/test_browser.py -s

CARECONNECT_TEST_PAGE_URL overrides the page URL (default http://127.0.0.1:8000/test-page.html).
CARECONNECT_HEADED=1 shows the browser. Screenshots go to infra/.build/ (git-ignored).
Only synthetic data is typed; nothing here prints patient values.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

playwright = pytest.importorskip("playwright.sync_api")

BUILD = Path(__file__).resolve().parents[2] / "infra" / ".build"
PAGE_URL = os.environ.get("CARECONNECT_TEST_PAGE_URL", "http://127.0.0.1:8000/test-page.html")
REPLY_TIMEOUT_MS = 45_000


class Chat:
    """The Messenger widget as a patient sees it."""

    def __init__(self, page):
        self.page = page
        self.frame = page.frame_locator("iframe[name='MessengerFrame']")

    def open(self):
        self.page.goto(PAGE_URL)
        self.page.frame_locator("iframe[name='MessengerLauncherFrame']").get_by_role(
            "button", name="Open Assistance panel").click()
        self.frame.locator("#mxg-message-input").wait_for(timeout=30_000)

    # Each chat bubble's text is a p.mxg-markdown element in the Messenger frame.
    BUBBLES = "p.mxg-markdown"

    def bubbles(self) -> list[str]:
        return self.page.frame(name="MessengerFrame").locator(self.BUBBLES).all_inner_texts()

    def transcript(self) -> str:
        return "\n".join(self.bubbles())

    def say(self, text: str) -> str:
        """Send a message and return the bot's reply bubbles that follow it."""
        before = len(self.bubbles())
        self.frame.locator("#mxg-message-input").fill(text)
        self.frame.get_by_role("button", name="Send your message").click()
        frame = self.page.frame(name="MessengerFrame")
        frame.wait_for_function(
            "([sel, before, mine]) => { const b = [...document.querySelectorAll(sel)].slice(before)"
            " .map(e => e.innerText.trim()).filter(t => t && t !== mine); return b.length > 0; }",
            arg=[self.BUBBLES, before, text], timeout=REPLY_TIMEOUT_MS, polling=500,
        )
        frame.wait_for_timeout(1500)  # let multi-part replies finish rendering
        return "\n".join(t for t in self.bubbles()[before:] if t.strip() != text)

    def shot(self, name: str):
        BUILD.mkdir(exist_ok=True)
        self.page.screenshot(path=str(BUILD / f"browser-{name}.png"))


@pytest.fixture()
def chat():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=os.environ.get("CARECONNECT_HEADED") != "1")
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        try:
            yield Chat(page)
        finally:
            browser.close()


def test_patient_is_verified_through_the_messenger_ui(chat):
    family = os.environ["CARECONNECT_TEST_FAMILY_NAME"]
    birth = os.environ["CARECONNECT_TEST_BIRTH_DATE"]
    postal = os.environ["CARECONNECT_TEST_POSTAL_CODE"]
    intent = os.environ.get("CARECONNECT_TEST_INTENT_TEXT", "I need to refill my prescription")

    # Checks are computed into booleans first, so a failure never prints chat text
    # (it contains the synthetic persona's answers).
    chat.open()
    chat.shot("1-open")
    asks_name = "name" in chat.say(intent).lower()
    assert asks_name, "after the intent, the bot should ask for a name"
    asks_birth = bool(re.search(r"birth|born", chat.say(family), re.I))
    assert asks_birth, "after the name, the bot should ask for a date of birth"
    asks_zip = "zip" in chat.say(birth).lower()
    chat.shot("2-disambiguation")
    assert asks_zip, "two synthetic patients share the name and birth date, so the bot should ask for a ZIP code"
    verified = "verified" in chat.say(postal).lower()
    chat.shot("3-verified")
    assert verified, "after the ZIP code, the bot should confirm the patient is verified"

    # The bot never repeats verification answers back (requirement 2.6).
    bot_text = chat.transcript()
    repeated = [name for name, value in (("birth date", birth), ("ZIP code", postal)) if bot_text.count(value) > 1]
    assert not repeated, f"the bot repeated: {', '.join(repeated)}"
