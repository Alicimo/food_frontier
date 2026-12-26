"""Run the browser checks against local synthetic data and optionally a real build."""

import csv
import sys
import tempfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright
from test_build import product, sample


def check(browser, root, mobile, real):
    handler = partial(SimpleHTTPRequestHandler, directory=root)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        page = browser.new_page(
            viewport={"width": 390 if mobile else 1440, "height": 920}, has_touch=mobile
        )
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        page.wait_for_selector("#explorer:not([hidden]), #loading:has-text('Could not')")
        assert not errors, errors
        assert page.locator("#chosen").inner_text() == "Yogurt"

        def count(selector):
            return int(page.locator(selector).inner_text().replace(",", ""))

        initial = count("#plotCount")
        winners = page.locator("#best button").count()
        assert count("#total") == winners
        assert page.locator("aside .rank strong").inner_text() == "Protein\nper 100 g"
        assert page.locator("table, #downloads").count() == 0
        print(root, mobile, initial, winners)
        assert 0 < winners < initial
        if not real:
            assert (initial, winners) == (7, 3)
            assert page.locator("#best strong").all_text_contents() == ["4 g", "10 g", "10 g"]
            assert page.locator("#best .ratio").all_text_contents() == ["8 g", "16.67 g", "16.67 g"]
            assert page.locator("#best b").all_text_contents() == ["Naturjoghurt", "Skyr", "Skyr 2"]
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        if not mobile:
            point = page.locator("#chart .scatterlayer .trace").last.locator(".point").first
            rect = point.bounding_box()
            page.mouse.move(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
            page.wait_for_selector(".hoverlayer .hovertext")
            assert "kcal" in page.locator(".hoverlayer").text_content()
            page.mouse.down()
            page.mouse.up()
            page.wait_for_selector("dialog[open]")
            page.keyboard.press("Escape")
        assert page.evaluate("""() => {
            const xs = document.getElementById("chart").data[1].x;
            return xs.every((x,i) => !i || x > xs[i-1]);
        }""")
        with page.expect_download() as pending:
            page.click("#export")
        with open(pending.value.path()) as f:
            selection = list(csv.DictReader(f))
            assert len(selection) == initial
            assert sum(p["frontier"] == "true" for p in selection) == winners
            if not real:
                zeros = [p for p in selection if float(p["protein_g_100"]) == 0]
                assert len(zeros) == 2 and all(p["frontier"] == "false" for p in zeros)
        page.click("#only")
        assert count("#total") == winners
        assert count("#plotCount") == winners
        with page.expect_download() as pending:
            page.click("#export")
        with open(pending.value.path()) as f:
            selection = list(csv.DictReader(f))
            assert len(selection) == winners and all(p["frontier"] == "true" for p in selection)
            assert all(float(p["protein_g_100"]) > 0 for p in selection)
        if not real:
            page.fill("#query", "Zero")
            assert count("#total") == count("#plotCount") == 0
            assert "0 g of protein" in page.locator("#chart").inner_text()
            assert page.locator("#export").is_disabled()
            page.click("#all")
            assert count("#plotCount") == 2
            assert count("#total") == 0
            page.fill("#query", "Zero Plus")
            assert count("#plotCount") == 1 and count("#total") == 0
        page.click("#all")
        page.fill("#query", "no product with this name 0x0000")
        assert count("#plotCount") == 0
        assert count("#total") == 0
        assert page.locator("#export").is_disabled()
        page.fill("#query", "Muhle" if not real else "skyr")
        assert count("#plotCount") > 0
        if not real:
            assert count("#total") == 1
            assert page.locator("#best strong").inner_text() == "7 g"
            assert page.locator("#best .ratio").inner_text() == "11.67 g"
        page.fill("#query", "")
        page.click("#category")
        page.fill("#find", "en:milks")
        page.keyboard.press("Enter")
        assert page.locator("#chosen").inner_text() == "Milk"
        page.locator("#best button").first.click()
        assert "openfoodfacts.org/product/" in page.locator("dialog a").first.get_attribute("href")
        page.keyboard.press("Escape")
        page.goto((root / "index.html").resolve().as_uri())
        page.wait_for_selector("#explorer:not([hidden])")
        assert count("#plotCount") == initial
        if mobile:
            page.set_viewport_size({"width": 320, "height": 720})
            assert page.locator("#export").bounding_box()["height"] <= 42
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
        assert not errors, errors
        page.close()
        server.shutdown()


if __name__ == "__main__":
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        browser = pw.chromium.launch()
        dest = Path(tmp) / "site"
        sample(
            Path(tmp) / "raw",
            dest,
            extra_products=[product("012", "Zero", 0, 0), product("013", "Zero Plus", 12, 0)],
        )
        for root in [*map(Path, sys.argv[1:]), dest]:
            for mobile in (False, True):
                check(browser, root, mobile, root != dest)
        browser.close()
