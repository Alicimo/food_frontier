"""Refresh the Austrian database from Open Food Facts' daily MongoDB exports."""

import gzip
import json
import re
import sqlite3
import struct
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from urllib.request import Request, urlopen

from .build import COUNTRY, SCHEMA_VERSION, build, database_site, insert_product
from .download import download

BASE = "https://static.openfoodfacts.org/data/delta/"
FILENAME = re.compile(r"openfoodfacts_products_(\d+)_(\d+)\.json\.gz")


def fetch(name):
    request = Request(
        BASE + name,
        headers={"User-Agent": "FoodFrontier/0.1 (https://github.com/Alicimo/food_frontier)"},
    )
    return urlopen(request, timeout=120)


def pending(index, cursor):
    """Plan a continuous sequence of (start, end] windows, or None for a gap."""
    windows = []
    for name in index.split():
        match = FILENAME.fullmatch(name)
        if not match:
            raise ValueError(f"Unexpected delta filename: {name}")
        start, end = map(int, match.groups())
        if start >= end or end > datetime.now(UTC).timestamp():
            raise ValueError(f"Invalid delta window: {name}")
        windows.append((start, end, name))
    if not windows:
        raise ValueError("Empty delta index")
    result = []
    for start, end, name in sorted(windows):
        if end <= cursor:
            continue
        if start > cursor:
            return None
        result.append((start, end, name))
        cursor = end
    return result


def nutrients(product):
    """Match the Parquet export's as-sold basis and float32 precision."""
    if int(product.get("schema_version") or 0) < 1003:
        values = {
            key.removesuffix("_100g"): value
            for key, value in (product.get("nutriments") or {}).items()
            if key.endswith("_100g") and not key.endswith("_prepared_100g")
        }
    else:
        data = (product.get("nutrition") or {}).get("aggregated_set") or {}
        if data.get("preparation") != "as_sold" or data.get("per") not in ("100g", "100ml"):
            return []
        values = {k: v.get("value") for k, v in data["nutrients"].items()}
    wanted = {"energy", "energy-kj", "energy-kcal", "proteins", "fat", "carbohydrates", "sugars"}
    return [
        {"name": key, "100g": struct.unpack("f", struct.pack("f", float(value)))[0]}
        for key, value in values.items()
        if key in wanted and value is not None
    ]


def apply_product(db, product, stats):
    code = product["code"]
    modified = product["last_modified_t"]
    old = db.execute("SELECT last_modified FROM products WHERE barcode=?", (code,)).fetchone()
    if old and old[0] is not None and old[0] >= modified:
        return
    if old:
        db.execute("DELETE FROM product_categories WHERE barcode=?", (code,))
        db.execute("DELETE FROM products WHERE barcode=?", (code,))
    deleted = product.get("deleted") in (True, "1")
    if deleted or COUNTRY not in (product.get("countries_tags") or []):
        if old:
            stats["removed"] += 1
        return
    names = [{"lang": "main", "text": product.get("product_name")}]
    names.extend(
        {"lang": key[-2:], "text": value}
        for key, value in product.items()
        if re.fullmatch("product_name_[a-z]{2}", key)
    )
    insert_product(
        db,
        code,
        names,
        product.get("brands"),
        product.get("quantity"),
        product.get("stores"),
        product.get("categories_tags"),
        nutrients(product),
        product.get("obsolete") in (True, "1"),
        modified,
        product.get("data_quality_errors_tags"),
        product.get("data_quality_warnings_tags"),
    )
    stats["updated" if old else "added"] += 1


def increment(previous, dest, old, windows, parent_run):
    cursor = int(old["cursor"])
    meta = {
        k: old[k]
        for k in ("source", "country", "license", "last_full", "base_snapshot", "snapshot")
    }
    if "revision" in old:
        meta["revision"] = old["revision"]
    if parent_run:
        meta["parent_run"] = parent_run
    meta.update(
        built=datetime.now(UTC).isoformat(),
        schema_version=SCHEMA_VERSION,
        refresh_type="incremental" if windows else "unchanged",
        delta_files=len(windows),
    )
    stats = Counter(added=0, updated=0, removed=0)
    with database_site(dest, meta, previous) as db:
        for start, end, name in windows:
            print(f"Applying {name}", flush=True)
            with fetch(name) as response, gzip.GzipFile(fileobj=response) as stream:
                rows = 0
                for line in stream:
                    product = json.loads(line)
                    modified = product["last_modified_t"]
                    if not product.get("code") or not start < modified <= end:
                        raise ValueError(f"Invalid product in {name}")
                    if modified > cursor:
                        apply_product(db, product, stats)
                    rows += 1
                if not rows:
                    raise ValueError(f"Empty delta: {name}")
            db.execute("INSERT INTO applied_deltas VALUES (?,?,?)", (start, end, name))
            cursor = end
            meta["snapshot"] = datetime.fromtimestamp(end, UTC).isoformat()
        db.execute(
            "DELETE FROM categories WHERE NOT EXISTS "
            "(SELECT 1 FROM product_categories pc WHERE pc.tag=categories.tag)"
        )
        meta.update(stats, cursor=cursor)
    return meta


def refresh(raw, dest, previous, *, full=False, parent_run=None):
    """Use a full export on bootstrap, the first refresh of a UTC month, or a gap."""
    old = {}
    if previous.is_file():
        with closing(sqlite3.connect(previous.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            old = dict(db.execute("SELECT key, value FROM metadata"))
    if old.get("country") != COUNTRY:
        previous = None
    elif old.get("schema_version") != str(SCHEMA_VERSION):
        # Older snapshots need a full nutrition pass but share the coverage tables.
        if old.get("schema_version") not in {"1", "2"}:
            previous = None
    elif not full and old["last_full"][:7] == datetime.now(UTC).strftime("%Y-%m"):
        with fetch("index.txt") as response:
            windows = pending(response.read().decode(), int(old["cursor"]))
        if windows is not None:
            return increment(previous, dest, old, windows, parent_run)
        print("Gap in delta coverage. Fetching a new full snapshot.")
    download(raw)
    return build(raw, dest, previous=previous, parent_run=parent_run)
