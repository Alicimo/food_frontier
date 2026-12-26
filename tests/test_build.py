import csv
import json
import sqlite3
from contextlib import closing

import duckdb
import pytest

from food_frontier.build import assemble, build, nutrition

AT = "en:austria"
DE = "en:germany"
Y = "en:yogurts"
M = "en:milks"


def product(code, name, kcal, protein, categories=(Y,), countries=(AT,), time=1, obsolete=False):
    return {
        "code": code,
        "product_name": [
            {"lang": "main", "text": "Original " + code},
            {"lang": "de", "text": name},
        ],
        "brands": "Alm" if code != "005" else "Mühle",
        "quantity": "200 g",
        "stores": "Spar",
        "countries_tags": list(countries),
        "categories_tags": list(categories),
        "nutriments": [
            {"name": "energy-kcal", "100g": kcal},
            {"name": "proteins", "100g": protein},
        ],
        "obsolete": obsolete,
        "last_modified_t": time,
        "data_quality_errors_tags": [],
        "data_quality_warnings_tags": ["en:sample"],
    }


def fixture(raw, rows):
    raw.mkdir(exist_ok=True)
    with duckdb.connect() as conn:
        conn.execute("CREATE TABLE sample AS SELECT unnest(?, recursive := true)", [rows])
        conn.table("sample").write_parquet(str(raw / "food.parquet"))


def sample(raw, dest, *, extra_products=()):
    fixture(
        raw,
        [
            product("001", "Alt", 40, 3),
            product("001", "Naturjoghurt", 50, 4, (Y, "en:plain-yogurts", Y), (AT, DE), 2),
            product("002", "Skyr", 60, 10),
            product("003", "Frucht", 80, 5),
            product("004", "Skyr 2", 60, 10),
            product("005", "Joghurt", 60, 7),
            product("006", "Unvollständig", None, 6),
            product("007", "Milch", 48, 3.5, (M,)),
            product("008", "Ausland", 45, 8, (Y,), (DE,)),
            product("009", "Früher", 40, 8, obsolete=True),
            product("010", "Fehler", 5, 15),
            product("011", "", 92, 4, ()),
            *extra_products,
        ],
    )
    return build(raw, dest)


def test_build(tmp_path):
    raw, dest = tmp_path / "raw", tmp_path / "site"
    stats = sample(raw, dest)
    assert stats["products"] == 10 and stats["comparable"] == 7
    assert stats["duplicates"] == 1 and stats["excluded_quality"] == 2
    with closing(sqlite3.connect(dest / "food.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM products").fetchone()[0] == 10
        assert (
            db.execute("SELECT count(*) FROM product_categories WHERE barcode='001'").fetchone()[0]
            == 2
        )
        assert (
            db.execute("SELECT name FROM products WHERE barcode='011'").fetchone()[0]
            == "Original 011"
        )
    with (dest / "products.csv").open() as f:
        rows = {r["barcode"]: r for r in csv.DictReader(f)}
    assert rows["001"]["name"] == "Naturjoghurt"
    assert rows["006"]["issues"] == "Missing calories"
    assert rows["009"]["comparable"] == "0"
    assert "en:sample" in rows["005"]["source_flags"]
    assert "008" not in rows
    data = json.loads((dest / "products.js").read_text().removeprefix("const foodSnapshot = "))
    assert len(rows) == len(data["products"]) == 10
    for code, name, _, _, kcal, protein, _, obsolete, issues, categories in data["products"]:
        assert rows[code]["name"] == name
        assert rows[code]["categories"] == "|".join(data["categories"][i][0] for i in categories)
        assert bool(int(rows[code]["comparable"])) == (not obsolete and not issues)
        assert rows[code]["kcal_100"] == ("" if kcal is None else str(float(kcal)))
        assert rows[code]["protein_g_100"] == str(float(protein))
    fixture(raw, [product("008", "Ausland", 45, 8, (Y,), (DE,))])
    with pytest.raises(ValueError):
        build(raw, dest)
    assert (
        json.loads((dest / "products.js").read_text().removeprefix("const foodSnapshot = ")) == data
    )


def test_assemble(tmp_path):
    snapshot, site = tmp_path / "snapshot", tmp_path / "site"
    sample(tmp_path / "raw", snapshot)
    (snapshot / "app.js").write_text("stale frontend")
    (snapshot / "other").touch()
    assemble(snapshot, site)
    for name in ("food.sqlite", "products.csv", "products.js", "index.html", "plotly.js"):
        assert (site / name).read_bytes() == (snapshot / name).read_bytes()
    assert (site / "app.js").read_text() != "stale frontend"
    assert not (site / "other").exists()

    (snapshot / "products.csv").write_bytes(b"")
    with pytest.raises(ValueError, match="products.csv"):
        assemble(snapshot, site)
    assert (site / "products.csv").stat().st_size > 0


def test_nutrition():
    assert nutrition([{"name": "energy", "100g": 418.4}, {"name": "proteins", "100g": 0}])[:2] == (
        100,
        0,
    )
    assert nutrition([{"name": "proteins", "100g": -1}])[-1] == "Missing calories, Invalid protein"
    assert nutrition([{"name": "proteins", "100g": None, "prepared_100g": 10}])[1] is None


@pytest.mark.parametrize(
    "kcal,kj,protein,fat,expected",
    [
        (100, 523, 4, None, ""),  # 125 kcal, exactly 20% of the larger value apart
        (100, 524, 4, None, "kcal and kJ"),
        (100, 330, 4, None, "kcal and kJ"),
        (10, 0, 1, None, ""),
        (11, 0, 1, None, "kcal and kJ"),
        (None, 418.4, 4, None, ""),
        (4, None, 1.25, None, ""),
        (4, None, 1.26, None, "Protein is too high"),
        (100, None, 4, 11, ""),
        (100, None, 4, 11.1, "Protein and fat"),
        (12, None, 1, 2, ""),
        (11, None, 1, 2, "Protein and fat"),
    ],
)
def test_consistency_thresholds(kcal, kj, protein, fat, expected):
    *_, issues = nutrition(
        [
            {"name": "energy-kcal", "100g": kcal},
            {"name": "energy-kj", "100g": kj},
            {"name": "proteins", "100g": protein},
            {"name": "fat", "100g": fat},
        ]
    )
    assert expected in issues if expected else not issues


def test_inconsistent_products_retained_for_audit(tmp_path):
    raw, dest = tmp_path / "raw", tmp_path / "site"
    coffee = product("001", "Coffee", 1, 1)
    coffee["nutriments"].extend(
        [
            {"name": "energy-kj", "100g": 1656.4},
            {"name": "fat", "100g": 15.4},
        ]
    )
    fixture(raw, [coffee, product("002", "Good", 60, 4)])
    stats = build(raw, dest)
    assert stats["comparable"] == stats["excluded_quality"] == 1
    with (dest / "products.csv").open() as f:
        row = next(csv.DictReader(f))
    issues = row["issues"]
    assert row["barcode"] == "001" and row["comparable"] == "0"
    assert (
        "kcal and kJ" in issues and "Protein is too high" in issues and "Protein and fat" in issues
    )
    data = json.loads((dest / "products.js").read_text().removeprefix("const foodSnapshot = "))
    assert data["products"][0][8] == issues


def test_quality_filter(tmp_path):
    raw, dest = tmp_path / "raw", tmp_path / "site"
    flagged = product("002", "Bad kcal", 16, 3.8)
    flagged["data_quality_errors_tags"] = [
        "en:nutrition-packaging-as-sold-100g-energy-value-in-kcal-does-not-match-value-in-kj"
    ]
    fixture(
        raw,
        [
            product("001", "Good", 60, 4),
            flagged,
            product("003", "Pickles", 24, 1.3, (M, "en:pickled-cucumbers")),
        ],
    )
    assert build(raw, dest)["comparable"] == 1
    with closing(sqlite3.connect(dest / "food.sqlite")) as db:
        assert db.execute("SELECT issues FROM products ORDER BY barcode").fetchall() == [
            ("",),
            ("Source nutrition error",),
            ("Conflicting categories",),
        ]
