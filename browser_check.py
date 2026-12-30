"""Offline UI regression check. Install playwright and its Chromium browser first."""
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

import pulse
from test_pulse import CollectorTest


PUBLIC = Path(__file__).parent / "public"
VUE = (PUBLIC / "vue.runtime.global.prod.js").exists()
PAGES = "Overview Topology Guests Storage Network Backups Metrics Logs Alerts Settings".split()


def sample():
    fixture = CollectorTest()
    fixture.setUp()
    try:
        (pulse.CFG / "token").chmod(0o600)
        fixture.resources[-1].update(disk=100, maxdisk=100)
        fixture.resources.append(dict(id="qemu/101", vmid=101, type="qemu",
                                      node="pve1", name="backup", status="stopped"))
        with patch.object(pulse, "api", side_effect=fixture.fake):
            pulse.collect()
        data = pulse.data(24)
        data["history"] = [[data["ts"] - 30, 20, 60, 2, 1], [data["ts"], 23, 75, 3, 2]]
        return data
    finally:
        fixture.doCleanups()


def check(page):
    data = sample()
    errors = []
    requests = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def respond(route):
        url = urlsplit(route.request.url)
        requests.append(url.path + "?" + url.query)
        if url.path == "/api/state":
            route.fulfill(json=data)
        elif url.path.endswith("/metrics"):
            values = [42, 73] if "/lxc/102/" in url.path else [None, None]
            route.fulfill(json=dict(ts=data["ts"], bucket_seconds=30, history=[[data["ts"], *values]]))
        elif url.path.startswith("/api/guests/"):
            route.fulfill(json={"events": [dict(ts=int(time.time()), id="102", title="vzstart",
                                               detail="Started web", level="ok")]})
        elif url.path == "/api/events":
            route.fulfill(content_type="text/event-stream", body="data: 1\n\n")
        else:
            file = PUBLIC / (url.path.lstrip("/") or "index.html")
            if file.parent == PUBLIC and file.is_file():
                route.fulfill(path=file)
            else:
                route.abort()

    page.route("**/*", respond)
    page.set_default_timeout(4000)
    page.goto("https://pulse.test/")
    expect(page.locator("h1")).to_be_visible()

    def click(action, scope=""):
        page.locator(f'{scope} [data-action="{action}"]').click()

    for width, theme in [(1440, "light"), (375, "dark"), (320, "light"), (1024, "dark")]:
        page.set_viewport_size(dict(width=width, height=900))
        click(theme, "header")
        expect(page.locator(f'header [data-action="{theme}"]')).to_have_attribute("aria-pressed", "true")
        if width <= 1110:
            click("menu")
            page.keyboard.press("Escape")
            expect(page.locator("header .mobile")).to_be_focused()
            click("menu")
            click("close")
            expect(page.locator("aside")).to_be_hidden()
        for name in PAGES:
            if width <= 1110:
                click("menu")
            click("page" + name, "nav")
            expect(page.locator("nav [aria-current]")).to_contain_text(name)
            expect(page.locator("h1")).to_contain_text(name, ignore_case=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, name)
            if name == "Guests":
                for status in ("Running", "Stopped"):
                    expect(page.get_by_text(status, exact=True)).to_be_visible()
            if name == "Alerts":
                expect(page.locator(".capacity")).to_contain_text("Critical")
    page.set_viewport_size(dict(width=1360, height=960))
    click("pageOverview", "nav")
    page.locator(".skip").focus()
    page.keyboard.press("Enter")
    expect(page.locator("main")).to_be_focused()
    for selector in (".blocks", ".plot"):
        series = page.locator(selector)
        series.focus()
        page.keyboard.press("Home")
        expect(series).to_have_attribute("aria-valuenow", "0")
        page.keyboard.press("ArrowRight")
        expect(series).to_have_attribute("aria-valuenow", "1")
        expect(page.locator("#tip")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#tip")).to_be_hidden()
    for hours in (6, 168, 720, 24):
        page.locator("summary").focus()
        page.keyboard.press("ArrowDown")
        page.locator(f'[data-hours="{hours}"]').click()
        expect(page.locator(f'[data-hours="{hours}"]')).to_have_attribute("aria-pressed", "true")
        assert f"/api/state?hours={hours}" in requests
    click("pageStorage", ".capacity")
    expect(page.locator("#content")).to_contain_text("vol")
    click("pageTopology", "nav")
    for status in ("stopped", "running"):
        click("show-" + status)
        expect(page.locator(".leaf")).to_have_count(1)
        expect(page.locator(".leaf .lamp")).to_have_attribute("aria-label", status)
        expect(page.locator(".chart h2")).to_have_text(
            "VM performance" if status == "stopped" else "Container performance")
        if status == "stopped":
            expect(page.locator(".plot")).to_contain_text("No running samples")
        else:
            expect(page.locator(".plot")).to_have_attribute("aria-valuemax", "0")
            assert "CPU 42%" in page.locator(".plot").get_attribute("aria-valuetext")
    page.click(".root-node")
    expect(page.locator(".chart h2")).to_have_text("Host performance")
    expect(page.locator(".plot")).to_have_attribute("aria-valuemax", "1")
    for button, value in (("in", "120%"), ("out", "100%"), ("reset", "100%")):
        click(button)
        expect(page.locator(".percent")).to_have_text(value)
    page.locator(".leaf").click()
    click("logs", ".info")
    expect(page.locator("#filter")).to_have_value("lxc/102" if VUE else "102")
    if VUE:
        expect(page.locator(".events")).to_contain_text("Started web")
        page.get_by_role("searchbox").fill("missing")
        expect(page.locator("#content")).to_contain_text("No matching")
        page.get_by_role("searchbox").fill("")
        page.get_by_label("Activity type").select_option("errors")
        expect(page.locator("#content")).to_contain_text("No matching")
    page.select_option("#filter", "All")
    click("pageBackups", "nav")
    expect(page.locator(".events")).to_be_visible()
    click("pageAlerts", "nav")
    data["capacity"] = []
    click("refresh")
    expect(page.locator(".capacity")).to_have_count(0)
    data["ts"] = 1
    click("refresh")
    expect(page.locator("#content")).to_contain_text("Measurements unavailable")
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        check(browser.new_page(reduced_motion="reduce"))
        browser.close()
    print("Dashboard browser checks passed")
