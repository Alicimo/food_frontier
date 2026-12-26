"""Offline build. SQLite is the source for every browser and download artifact."""

import csv
import json
import math
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import duckdb
from plotly.offline import get_plotlyjs

from .download import SOURCE

COUNTRY = "en:austria"
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE products (
    barcode TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, brand TEXT, quantity TEXT,
    kcal_100 REAL, protein_g_100 REAL, fat_g_100 REAL, carbs_g_100 REAL, sugars_g_100 REAL,
    stores TEXT, obsolete INTEGER NOT NULL, issues TEXT, source_flags TEXT,
    source_url TEXT NOT NULL, last_modified INTEGER,
    comparable INTEGER GENERATED ALWAYS AS (obsolete=0 AND issues='') STORED
);
CREATE TABLE categories (tag TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL);
CREATE TABLE product_categories (
    barcode TEXT REFERENCES products, tag TEXT REFERENCES categories,
    PRIMARY KEY (barcode, tag)
) WITHOUT ROWID;
CREATE INDEX category_lookup ON product_categories(tag, barcode);
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

SELECT = """
WITH regional AS (
    SELECT code, product_name, brands, quantity, stores, categories_tags, nutriments,
        obsolete, last_modified_t, data_quality_errors_tags, data_quality_warnings_tags
    FROM read_parquet(?)
    WHERE list_contains(countries_tags, ?)
)
SELECT * FROM regional ORDER BY code, last_modified_t DESC NULLS LAST
"""


def display_name(names, code):
    by_lang = {
        entry["lang"]: entry["text"].strip()
        for entry in names or []
        if entry and (entry["text"] or "").strip()
    }
    for key in ("de", "main", "en"):
        if key in by_lang:
            return by_lang[key]
    return next(iter(by_lang.values()), code)


def nutrition(items):
    values = {}
    for item in items or []:
        if not item or item["100g"] is None:
            continue
        value = float(item["100g"])
        if math.isfinite(value):
            # Parquet stores float32. Suppress binary noise without rounding label amounts to integers.
            values[item["name"]] = float(f"{value:.7g}")
    kcal = values.get("energy-kcal")
    kj = values.get("energy-kj", values.get("energy"))
    if kcal is None and kj is not None:
        kcal = round(kj / 4.184, 2)
    protein = values.get("proteins")
    issues = []
    if kcal is None:
        issues.append("Missing calories")
    elif not 0 <= kcal <= 900:
        issues.append("Invalid calories")
    if protein is None:
        issues.append("Missing protein")
    elif not 0 <= protein <= 100:
        issues.append("Invalid protein")
    elif kcal is not None and (4 * protein > kcal + max(3, kcal * 0.05) or (kcal == 0 and protein)):
        issues.append("Protein exceeds energy")
    return (
        kcal,
        protein,
        values.get("fat"),
        values.get("carbohydrates"),
        values.get("sugars"),
        ", ".join(issues),
    )


def label(tag):
    return tag.split(":", 1)[-1].replace("-", " ").capitalize()


def populate(db, path):
    db.executescript(SCHEMA)
    seen = set()
    tags = set()
    stats = Counter()
    with duckdb.connect(config={"threads": 4, "memory_limit": "2GB"}) as engine:
        result = engine.execute(SELECT, [str(path), COUNTRY])
        while rows := result.fetchmany(1000):
            for (
                code,
                names,
                brand,
                quantity,
                stores,
                categories,
                items,
                obsolete,
                modified,
                errors,
                warnings,
            ) in rows:
                stats["matched"] += 1
                if not code:
                    stats["missing_barcode"] += 1
                    continue
                if code in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(code)
                kcal, protein, fat, carbs, sugars, issues = nutrition(items)
                if not issues and any(
                    tag.startswith("en:nutrition-packaging-as-sold-")
                    and ("energy-value" in tag or "proteins" in tag)
                    for tag in errors or []
                    if tag
                ):
                    issues = "Source nutrition error"
                # A misclassified jar of pickles otherwise appears on the milk frontier.
                if not issues and {"en:milks", "en:pickled-cucumbers"}.issubset(categories or []):
                    issues = "Conflicting categories"
                flags = [
                    f"{kind}:{tag}"
                    for kind, group in (("error", errors), ("warning", warnings))
                    for tag in group or []
                    if tag
                ]
                db.execute(
                    "INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        code,
                        display_name(names, code),
                        brand,
                        quantity,
                        kcal,
                        protein,
                        fat,
                        carbs,
                        sugars,
                        stores,
                        int(bool(obsolete)),
                        issues,
                        " | ".join(flags),
                        "https://world.openfoodfacts.org/product/" + quote(code, safe=""),
                        modified,
                    ),
                )
                for tag in sorted(set(filter(None, categories or []))):
                    if tag not in tags:
                        db.execute("INSERT INTO categories VALUES (?,?)", (tag, label(tag)))
                        tags.add(tag)
                    db.execute("INSERT INTO product_categories VALUES (?,?)", (code, tag))
    if not seen or not tags:
        raise ValueError("No Austrian products or categories found. Check snapshot format.")
    stats.update(products=len(seen), categories=len(tags))
    stats["comparable"], stats["obsolete"], stats["excluded_quality"] = db.execute(
        "SELECT sum(comparable), sum(obsolete), sum(issues!='' AND NOT obsolete) FROM products"
    ).fetchone()
    if not stats["comparable"]:
        raise ValueError("No comparable products. Check nutritional fields.")
    return dict(stats)


def export(db, out, meta):
    tags = dict(db.execute("SELECT tag, label FROM categories ORDER BY tag"))
    indices = {tag: i for i, tag in enumerate(tags)}
    products = []
    with (out / "products.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        rows = db.execute("""
            SELECT p.*, (SELECT group_concat(tag, '|' ORDER BY tag) FROM product_categories
                         WHERE barcode=p.barcode) AS categories
            FROM products p ORDER BY barcode
        """)
        writer.writerow([col[0] for col in rows.description])
        for row in rows:
            writer.writerow(row)
            categories = [indices[tag] for tag in row[-1].split("|")] if row[-1] else []
            # Small indexed rows avoid sending full quality metadata to every visitor.
            products.append([*row[:6], row[9], row[10], row[11], categories])
    payload = {"metadata": meta, "categories": list(tags.items()), "products": products}
    # A local script also works when opening index.html directly via file://.
    (out / "products.js").write_text(
        "const foodSnapshot = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    )


def build(raw: Path, dest: Path):
    path = raw / "food.parquet"
    snapshot = raw / "snapshot.json"
    meta = json.loads(snapshot.read_text()) if snapshot.exists() else {"source": SOURCE}
    if meta.get("bytes", path.stat().st_size) != path.stat().st_size:
        raise ValueError("Snapshot size mismatch. Run download again.")
    meta.update(
        built=datetime.now(UTC).isoformat(),
        country=COUNTRY,
        license="Open Food Facts contributors, ODbL 1.0",
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        out = Path(temp) / "new"
        shutil.copytree(Path(__file__).with_name("static"), out)
        print(f"Extracting {COUNTRY} products from {path}", flush=True)
        with closing(sqlite3.connect(out / "food.sqlite")) as db:
            with db:
                meta.update(populate(db, path))
                db.executemany("INSERT INTO metadata VALUES (?,?)", meta.items())
            if (
                db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or db.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("SQLite validation failed")
            export(db, out, meta)
        (out / "plotly.js").write_text(get_plotlyjs())
        previous = Path(temp) / "previous"
        if dest.exists():
            dest.rename(previous)
        try:
            out.rename(dest)
        except BaseException:
            if previous.exists():
                previous.rename(dest)
            raise
    print(json.dumps(meta, indent=2))
    return meta
