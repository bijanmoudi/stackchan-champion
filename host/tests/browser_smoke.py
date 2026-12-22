"""Browser end-to-end check against a running Champion Server.

Optional developer tool. Install playwright, then run:
    python host/tests/browser_smoke.py http://127.0.0.1:8765
Set CHAMPION_TOKEN for protected servers and CHROMIUM_PATH for a non-default browser.
This exercises simulated inputs only, not hardware or audio synthesis quality.
"""
from __future__ import annotations

import os
import shutil
import sys

from playwright.sync_api import expect, sync_playwright


def run(url: str) -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            executable_path=os.environ.get("CHROMIUM_PATH") or (
                None if os.path.exists(pw.chromium.executable_path) else shutil.which("chromium")
            ),
        )
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            if token := os.environ.get("CHAMPION_TOKEN"):
                page.locator("#connection-settings").wait_for()
                if page.locator("#connection-settings").get_attribute("open") is None:
                    page.locator("#connection-settings summary").click()
                page.locator("#token-input").fill(token)
                page.locator("#token-form button").click()
            expect(page.locator("#connection")).to_have_attribute("data-state", "connected")
            page.locator('[data-game="colors"]').click()
            expect(page.locator("#state-game")).to_have_text("colors")
            expect(page.locator("#utterance")).to_contain_text("قرمز")
            target = page.locator("#state-target").inner_text()
            wrong = "blue" if target != "blue" else "yellow"
            page.locator(f'[data-color="{wrong}"]').click()
            expect(page.locator("#state-score")).to_have_text("0")
            page.locator(f'[data-color="{target}"]').click()
            expect(page.locator("#state-score")).to_have_text("1")
            # Verify text goes through API, not a simulator-side score.
            target = page.locator("#state-target").inner_text()
            translation = {"red":"قرمز", "blue":"آبی", "yellow":"زرد"}[target]
            page.locator("#speech-input").fill(translation)
            page.locator("#speech-form button").click()
            expect(page.locator("#state-score")).to_have_text("2")
            expect(page.locator("#state-round")).to_have_text("3")
            page.locator('[data-game="peekaboo"]').click()
            expect(page.locator("#state-phase")).to_have_text("seeking_face")
            # False positive must not trigger "found" from an initial hidden frame.
            page.locator('[data-face="false"]').click()
            page.locator('[data-face="false"]').click()
            expect(page.locator("#state-score")).to_have_text("0")
            page.locator('[data-face="true"]').click()
            page.locator('[data-face="true"]').click()
            expect(page.locator("#state-phase")).to_have_text("waiting_hide")
            page.locator('[data-face="false"]').click()
            page.locator('[data-face="false"]').click()
            expect(page.locator("#state-phase")).to_have_text("hidden")
            expect(page.locator("#face")).to_have_attribute("data-expression","hide")
            page.locator('[data-face="true"]').click()
            page.locator('[data-face="true"]').click()
            expect(page.locator("#state-score")).to_have_text("1")
            expect(page.locator("#utterance")).to_contain_text("دالی")
            expect(page.locator("#events li").first).to_contain_text("Face visible")
            page.locator("#stop-game").click()
            expect(page.locator("#state-game")).to_have_text("idle")
            # Mobile viewport must have no horizontal overflow.
            page.set_viewport_size({"width":390, "height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile layout overflow"
            page.locator("#restart").click()
            expect(page.locator("#connection")).to_have_attribute("data-state","connected")
            expect(page.locator("#state-score")).to_have_text("0")
            assert not errors, errors
            if screenshot := os.environ.get("CHAMPION_SMOKE_SCREENSHOT"):
                page.screenshot(path=screenshot, full_page=True)
        finally:
            browser.close()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765")
    print("PASS: browser color/peekaboo, text transcript, session restart, responsive layout")
