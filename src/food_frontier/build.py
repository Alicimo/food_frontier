"""Offline build. SQLite is the source for every browser and download artifact."""

import csv
import json
import math
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import duckdb
from plotly.offline import get_plotlyjs

from .download import SOURCE

COUNTRY = "en:austria"
SCHEMA_VERSION = 3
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
CREATE TABLE full_barcodes (barcode TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE applied_deltas (start INTEGER, end INTEGER PRIMARY KEY, filename TEXT NOT NULL);
CREATE TABLE coverage_history (
    comparison_start TEXT, comparison_end TEXT, baseline_products INTEGER,
    new_since_full INTEGER, left_austria INTEGER, absent_globally INTEGER,
    removed_at_refresh INTEGER
);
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


def consistency_issues(kcal, kj, protein, fat):
    """Check comparable as-sold values with allowances for label rounding."""
    issues = []
    if kj is not None:
        converted = kj / 4.184
        if abs(kcal - converted) > max(10, 0.20 * max(kcal, converted)):
            issues.append("Reported kcal and kJ disagree")
    # The chart's absolute rounding allowance can hide large ratios at low kcal.
    protein_energy = 4 * protein
    if protein_energy > 1.25 * kcal:
        issues.append("Protein is too high for the reported calories")
    if fat is not None and protein_energy + 9 * fat > kcal + max(10, 0.15 * kcal):
        issues.append("Protein and fat exceed the reported calories")
    return issues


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
    fat = values.get("fat")
    if not issues:
        # Compare independently reported units only, never the kJ fallback with itself.
        reported_kj = values.get("energy-kj") if "energy-kcal" in values else None
        issues.extend(consistency_issues(kcal, reported_kj, protein, fat))
    return (
        kcal,
        protein,
        fat,
        values.get("carbohydrates"),
        values.get("sugars"),
        ", ".join(issues),
    )


def label(tag):
    return tag.split(":", 1)[-1].replace("-", " ").capitalize()


def insert_product(
    db,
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
):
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
        db.execute("INSERT OR IGNORE INTO categories VALUES (?,?)", (tag, label(tag)))
        db.execute("INSERT INTO product_categories VALUES (?,?)", (code, tag))


def populate(db, path):
    db.executescript(SCHEMA)
    seen = set()
    stats = Counter()
    with duckdb.connect(config={"threads": 4, "memory_limit": "2GB"}) as engine:
        # The Hub publication time can be hours later than the underlying export.
        stats["cursor"] = engine.execute(
            "SELECT max(last_modified_t) FROM read_parquet(?)", [str(path)]
        ).fetchone()[0]
        result = engine.execute(SELECT, [str(path), COUNTRY])
        while rows := result.fetchmany(1000):
            for row in rows:
                code = row[0]
                stats["matched"] += 1
                if not code:
                    stats["missing_barcode"] += 1
                    continue
                if code in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(code)
                insert_product(db, *row)
    db.execute("INSERT INTO full_barcodes SELECT barcode FROM products")
    return dict(stats)


def counts(db):
    stats = {
        "products": db.execute("SELECT count(*) FROM products").fetchone()[0],
        "categories": db.execute("SELECT count(*) FROM categories").fetchone()[0],
    }
    if not stats["products"] or not stats["categories"]:
        raise ValueError("No Austrian products or categories found. Check snapshot format.")
    stats["comparable"], stats["obsolete"], stats["excluded_quality"] = db.execute(
        "SELECT sum(comparable), sum(obsolete), sum(issues!='' AND NOT obsolete) FROM products"
    ).fetchone()
    if not stats["comparable"]:
        raise ValueError("No comparable products. Check nutritional fields.")
    return stats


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


@contextmanager
def site_directory(dest: Path):
    """Stage data with the current frontend and replace the old site only on success."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        out = Path(temp) / "new"
        shutil.copytree(Path(__file__).with_name("static"), out)
        yield out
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


def assemble(snapshot: Path, dest: Path):
    """Use only the three data files, never frontend assets from an older build."""
    with site_directory(dest) as out:
        for name in ("food.sqlite", "products.csv", "products.js"):
            source = snapshot / name
            if not source.is_file() or source.stat().st_size == 0:
                raise ValueError(f"Missing or empty snapshot file: {source}")
            shutil.copyfile(source, out / name)


@contextmanager
def database_site(dest, meta, previous=None):
    """Update a staged database and publish its exports together after validation."""
    with site_directory(dest) as out:
        database = out / "food.sqlite"
        if previous is not None:
            shutil.copyfile(previous, database)
        with closing(sqlite3.connect(database)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
                meta.update(counts(db))
                db.execute("DELETE FROM metadata")
                db.executemany("INSERT INTO metadata VALUES (?,?)", meta.items())
            if (
                db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or db.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("SQLite validation failed")
            export(db, out, meta)
    print(json.dumps(meta, indent=2))


def compare_full(db, previous, path, meta):
    """Classify losses from the last full Austrian cohort, including intervening deltas."""
    with closing(sqlite3.connect(previous.as_uri() + "?mode=ro", uri=True)) as old:
        baseline = {row[0] for row in old.execute("SELECT barcode FROM full_barcodes")}
        prior = {row[0] for row in old.execute("SELECT barcode FROM products")}
        old_meta = dict(old.execute("SELECT key, value FROM metadata"))
        db.executemany(
            "INSERT INTO coverage_history VALUES (?,?,?,?,?,?,?)",
            old.execute("SELECT * FROM coverage_history"),
        )
    if meta["cursor"] < int(old_meta["cursor"]):
        raise ValueError("Full export predates the previous update. Keep the existing snapshot.")
    current = {row[0] for row in db.execute("SELECT barcode FROM products")}
    lost = baseline - current
    elsewhere = 0
    if lost:
        with duckdb.connect() as engine:
            elsewhere = engine.execute(
                "SELECT count(DISTINCT code) FROM read_parquet(?) WHERE code IN (FROM unnest(?))",
                [str(path), list(lost)],
            ).fetchone()[0]
    comparison = {
        "comparison_start": old_meta["base_snapshot"],
        "comparison_end": meta["base_snapshot"],
        "baseline_products": len(baseline),
        "new_since_full": len(current - baseline),
        "left_austria": elsewhere,
        "absent_globally": len(lost) - elsewhere,
        "removed_at_refresh": len(prior - current),
    }
    db.execute(
        """INSERT INTO coverage_history VALUES (
            :comparison_start, :comparison_end, :baseline_products, :new_since_full,
            :left_austria, :absent_globally, :removed_at_refresh
        )""",
        comparison,
    )
    return comparison


def build(raw: Path, dest: Path, *, previous=None, parent_run=None):
    path = raw / "food.parquet"
    snapshot = raw / "snapshot.json"
    meta = json.loads(snapshot.read_text()) if snapshot.exists() else {"source": SOURCE}
    if meta.get("bytes", path.stat().st_size) != path.stat().st_size:
        raise ValueError("Snapshot size mismatch. Run download again.")
    now = datetime.now(UTC).isoformat()
    meta.setdefault("snapshot", now)
    meta.update(
        built=now,
        last_full=now,
        base_snapshot=meta["snapshot"],
        schema_version=SCHEMA_VERSION,
        refresh_type="full",
        country=COUNTRY,
        license="Open Food Facts contributors, ODbL 1.0",
    )
    if parent_run:
        meta["parent_run"] = parent_run
    with database_site(dest, meta) as db:
        print(f"Extracting {COUNTRY} products from {path}", flush=True)
        meta.update(populate(db, path))
        if not meta["cursor"] or meta["cursor"] > datetime.now(UTC).timestamp():
            raise ValueError("Invalid modification time in full export.")
        if previous is not None:
            meta.update(compare_full(db, previous.resolve(), path, meta))
    return meta
