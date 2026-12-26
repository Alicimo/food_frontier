import gzip
import io
import json
import sqlite3
from contextlib import closing

import pytest
from test_build import AT, DE, fixture, product, sample

from food_frontier import refresh
from food_frontier.build import nutrition


def change(code, modified, *, countries=(AT,), category="en:other"):
    return {
        "code": code,
        "product_name": "Default",
        "product_name_de": "Milch",
        "categories_tags": [category],
        "countries_tags": list(countries),
        "last_modified_t": modified,
        "schema_version": 1004,
        "nutrition": {
            "aggregated_set": {
                "preparation": "as_sold",
                "per": "100ml",
                "nutrients": {"energy-kcal": {"value": 44}, "proteins": {"value": 3.2}},
            },
        },
    }


def feed(monkeypatch, windows):
    files = {}
    fetched = []
    for (start, end), rows in windows.items():
        name = f"openfoodfacts_products_{start}_{end}.json.gz"
        files[name] = gzip.compress(b"".join(json.dumps(row).encode() + b"\n" for row in rows))
    files["index.txt"] = "\n".join(reversed(files)).encode()

    def fetch(name):
        fetched.append(name)
        return io.BytesIO(files[name])

    monkeypatch.setattr(refresh, "fetch", fetch)
    return fetched


def test_increment_and_replay(tmp_path, monkeypatch):
    raw, site = tmp_path / "raw", tmp_path / "dist"
    sample(raw, site)
    previous = site / "food.sqlite"
    fetched = feed(
        monkeypatch,
        {
            (0, 3): [change("001", 2), change("002", 3, countries=[DE])],
            (3, 5): [change("001", 4), change("012", 5)],
        },
    )
    meta = refresh.refresh(raw, site, previous, parent_run="42")
    assert (meta["added"], meta["updated"], meta["removed"]) == (1, 1, 1)
    assert meta["cursor"] == 5 and meta["parent_run"] == "42"
    assert fetched == [
        "index.txt",
        "openfoodfacts_products_0_3.json.gz",
        "openfoodfacts_products_3_5.json.gz",
    ]
    with closing(sqlite3.connect(previous)) as db:
        assert db.execute(
            "SELECT barcode, name, kcal_100, protein_g_100 FROM products "
            "WHERE barcode IN ('001','002','012') ORDER BY barcode"
        ).fetchall() == [("001", "Milch", 44, 3.2), ("012", "Milch", 44, 3.2)]
        assert db.execute("SELECT tag FROM product_categories WHERE barcode='001'").fetchall() == [
            ("en:other",)
        ]
        assert not db.execute("SELECT 1 FROM categories WHERE tag='en:plain-yogurts'").fetchone()
        assert db.execute("SELECT end FROM applied_deltas ORDER BY end").fetchall() == [(3,), (5,)]
        assert db.execute("SELECT 1 FROM full_barcodes WHERE barcode='002'").fetchone()
    assert "012" in (site / "products.csv").read_text()
    assert '"012","Milch"' in (site / "products.js").read_text()
    fetched.clear()
    assert refresh.refresh(raw, site, previous)["refresh_type"] == "unchanged"
    assert fetched == ["index.txt"]


def test_nutrient_bases():
    row = change("001", 3)
    agg = row["nutrition"]["aggregated_set"]
    row["nutriments"] = {"energy-kcal_100g": 500, "proteins_prepared_100g": 99}
    assert nutrition(refresh.nutrients(row))[:2] == (44, 3.2)
    agg["preparation"] = "prepared"
    assert not refresh.nutrients(row)
    agg.update(preparation="as_sold", per="serving")
    assert not refresh.nutrients(row)
    row["schema_version"] = 1002
    assert nutrition(refresh.nutrients(row))[:2] == (500, None)


def test_delta_updates_comparability(tmp_path, monkeypatch):
    raw, site = tmp_path / "raw", tmp_path / "dist"
    sample(raw, site)
    previous = site / "food.sqlite"
    suspect = change("001", 3)
    suspect["nutrition"]["aggregated_set"]["nutrients"]["energy-kj"] = {"value": 500}
    for window, row, flagged in [((2, 3), suspect, True), ((3, 4), change("001", 4), False)]:
        feed(monkeypatch, {window: [row]})
        refresh.refresh(raw, site, previous)
        with closing(sqlite3.connect(previous)) as db:
            comparable, issues = db.execute(
                "SELECT comparable, issues FROM products WHERE barcode='001'"
            ).fetchone()
            assert comparable == (not flagged)
            assert ("kcal and kJ" in issues) == flagged


@pytest.mark.parametrize("reason", ["month", "forced", "gap", "1", "2"])
def test_full_reconciliation(tmp_path, monkeypatch, reason):
    raw, site = tmp_path / "raw", tmp_path / "dist"
    sample(raw, site)
    previous = site / "food.sqlite"
    if reason == "month":
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("UPDATE metadata SET value='2020-01-01' WHERE key='last_full'")
    if reason in {"1", "2"}:
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("UPDATE metadata SET value=? WHERE key='schema_version'", (reason,))
            if reason == "2":
                db.execute("ALTER TABLE products ADD COLUMN frontier_warning TEXT DEFAULT ''")
    fetched = feed(monkeypatch, {(2, 4): [change("004", 3)], (5, 7): [change("012", 7)]})

    def download(directory):
        fixture(
            directory,
            [
                product("001", "A", 40, 4, time=8),
                product("002", "B", 40, 4, countries=(DE,), time=9),
                product("012", "C", 40, 4, time=8),
            ],
        )

    monkeypatch.setattr(refresh, "download", download)
    meta = refresh.refresh(raw, site, previous, full=reason == "forced")
    assert fetched == (["index.txt"] if reason == "gap" else [])
    assert meta["refresh_type"] == "full" and meta["cursor"] == 9
    assert meta["baseline_products"] == 10 and meta["new_since_full"] == 1
    assert meta["left_austria"] == 1 and meta["absent_globally"] == 8
    assert meta["removed_at_refresh"] == 9


def test_bootstrap(tmp_path, monkeypatch):
    site = tmp_path / "site"

    def download(directory):
        fixture(directory, [product("001", "Test", 50, 4)])

    monkeypatch.setattr(refresh, "download", download)
    assert refresh.refresh(tmp_path / "raw", site, site / "food.sqlite")["refresh_type"] == "full"


@pytest.mark.parametrize("bad_rows", [[], [change("002", 9)]])
def test_bad_delta_leaves_previous_intact(tmp_path, monkeypatch, bad_rows):
    raw, site = tmp_path / "raw", tmp_path / "dist"
    sample(raw, site)
    before = {p.name: p.read_bytes() for p in site.iterdir()}
    feed(monkeypatch, {(2, 4): [change("001", 3)], (4, 6): bad_rows})
    with pytest.raises(ValueError):
        refresh.refresh(raw, site, site / "food.sqlite")
    assert before == {p.name: p.read_bytes() for p in site.iterdir()}


def test_compare_original_cohort_across_refreshes(tmp_path, monkeypatch):
    raw, site = tmp_path / "raw", tmp_path / "dist"
    sample(raw, site)
    previous = site / "food.sqlite"
    feed(monkeypatch, {(2, 4): [change("002", 3, countries=[DE])]})
    refresh.refresh(raw, site, previous)
    monkeypatch.setattr(refresh, "download", lambda path: None)
    with pytest.raises(ValueError, match="predates"):
        refresh.refresh(raw, site, previous, full=True)
    fixture(
        raw,
        [
            product("001", "A", 50, 4, time=5),
            product("002", "B", 50, 4, countries=(DE,), time=5),
        ],
    )
    refresh.refresh(raw, site, previous, full=True)
    feed(monkeypatch, {(5, 6): [change("001", 6)]})
    refresh.refresh(raw, site, previous)
    fixture(raw, [product("001", "A", 50, 4, time=7)])
    refresh.refresh(raw, site, previous, full=True)
    with closing(sqlite3.connect(previous)) as db:
        assert db.execute(
            "SELECT baseline_products, left_austria, absent_globally, removed_at_refresh "
            "FROM coverage_history ORDER BY rowid"
        ).fetchall() == [(10, 1, 8, 8), (1, 0, 0, 0)]
