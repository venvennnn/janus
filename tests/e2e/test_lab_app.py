"""Browser walk of the sample crash test with no API key."""

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def lab_url():
    env = os.environ.copy()
    env["ANTHROPIC_API_KEY"] = ""
    port = "8766"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "janus.server:app", "--host", "127.0.0.1", "--port", port],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 30
    url = f"http://127.0.0.1:{port}"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/health", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(0.2)
    else:
        output = process.stdout.read().decode() if process.stdout else ""
        process.kill()
        raise RuntimeError(output)
    yield url
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def test_sample_flow_without_an_llm(lab_url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(lab_url + "/app")
        page.locator("#meta-line").wait_for()
        assert "off" in page.locator("#meta-line").inner_text()
        page.screenshot(path="/tmp/janus-lab-1-upload.png")
        page.get_by_test_id("try-sample").click()
        page.get_by_test_id("row-count").wait_for()
        assert page.get_by_test_id("row-count").inner_text() == "1000"
        assert page.get_by_test_id("col-count").inner_text() == "21"
        page.screenshot(path="/tmp/janus-lab-2-profile.png")
        page.get_by_test_id("to-schema").click()
        description = page.locator("input[data-col='checking_status']")
        description.wait_for()
        description.fill("Edited description for the checking account")
        page.screenshot(path="/tmp/janus-lab-3-columns.png")
        with page.expect_response(lambda response: response.url.endswith("/schema") and response.request.method == "PUT") as saved:
            page.get_by_test_id("confirm-columns").click()
        assert saved.value.ok
        assert "Edited description for the checking account" in (saved.value.request.post_data or "")
        page.get_by_test_id("target").wait_for()
        assert page.get_by_test_id("target").input_value() == "class"
        page.get_by_test_id("positive").wait_for()
        page.get_by_test_id("option-d").check()
        page.get_by_test_id("train").click()
        page.get_by_test_id("choose-gradient_boosting").wait_for(timeout=60_000)
        page.get_by_test_id("choose-gradient_boosting").check()
        page.screenshot(path="/tmp/janus-lab-4-model.png")
        page.get_by_test_id("confirm-model").click()
        page.locator("#hypotheses article").first.wait_for()
        assert page.locator("#hypotheses article").count() >= 6
        page.wait_for_timeout(400)
        page.screenshot(path="/tmp/janus-lab-5-hypotheses.png")
        page.get_by_test_id("run").click()
        page.locator("#progress p").first.wait_for()
        page.screenshot(path="/tmp/janus-lab-6-run.png")
        page.get_by_test_id("verdict-cards").locator(".card").first.wait_for(timeout=180_000)
        assert page.get_by_test_id("verdict-cards").locator(".card").count() >= 3
        interval = page.get_by_test_id("ci").first.inner_text()
        assert "to" in interval
        for test_id in ("download-html", "download-pdf", "download-json", "download-repro"):
            href = page.get_by_test_id(test_id).get_attribute("href")
            response = page.request.get(lab_url + href)
            assert response.ok
            assert len(response.body()) > 200
        page.screenshot(path="/tmp/janus-lab-report.png")
        browser.close()
