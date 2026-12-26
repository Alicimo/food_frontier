"""Run the browser checks against local synthetic data and optionally a real build."""

import csv
import sys
import tempfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright
from test_build import sample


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

        initial = count("#nRows")
        winners = count("#total")
        print(root, mobile, initial, winners)
        assert 0 < winners < initial
        if not real:
            assert (initial, winners) == (5, 3)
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
        page.click("#only")
        assert count("#nRows") == winners
        with page.expect_download() as pending:
            page.click("#export")
        with open(pending.value.path()) as f:
            selection = list(csv.DictReader(f))
            assert len(selection) == winners and all(p["frontier"] == "true" for p in selection)
        page.click("#all")
        page.fill("#query", "no product with this name 0x0000")
        assert count("#nRows") == 0
        page.fill("#query", "Muhle" if not real else "skyr")
        assert count("#nRows") > 0
        if not real:
            assert count("#total") == 1
        page.fill("#query", "")
        page.click("#category")
        page.fill("#find", "en:milks")
        page.keyboard.press("Enter")
        assert page.locator("#chosen").inner_text() == "Milk"
        page.locator("#best button").first.click()
        assert "openfoodfacts.org/product/" in page.locator("dialog a").first.get_attribute("href")
        page.keyboard.press("Escape")
        page.click("#downloads")
        for file in ("products.csv", "food.sqlite"):
            with page.expect_download() as download:
                page.click(f'dialog a[download="{file}"]')
            assert download.value.path().stat().st_size == (root / file).stat().st_size
        page.goto((root / "index.html").resolve().as_uri())
        page.wait_for_selector("#explorer:not([hidden])")
        assert count("#nRows") == initial
        assert not errors, errors
        page.close()
        server.shutdown()


if __name__ == "__main__":
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        browser = pw.chromium.launch()
        dest = Path(tmp) / "site"
        sample(Path(tmp) / "raw", dest)
        for root in [*map(Path, sys.argv[1:]), dest]:
            for mobile in (False, True):
                check(browser, root, mobile, root != dest)
        browser.close()
