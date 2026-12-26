# Food Frontier

[Explore the live site](https://alicimo.github.io/food_frontier/)

Explore protein and calories in products reported for sale in Austria. Pick a category,
search a product, brand or barcode, then select a dot to inspect the product and its
Open Food Facts entry. The category picker counts only comparable products and
hides empty categories. The orange line connects the Pareto frontier. Only products
with more than 0 g of protein qualify. Zero-protein products remain visible in
**All products** and appear in its CSV export with `frontier=false`.
A product drops off the frontier if another eligible product has at least
as much protein and at most as many calories,
with a strict improvement in at least one measure. Exact ties share a dot and remain
separate products in the list. Each frontier row highlights protein per 100 g
of food or 100 ml of liquid. The last column shows protein per 100 kcal.

## Find a product in stores

Select a dot or a frontier row to search [Preisrunter](https://preisrunter.at/suche/)
by brand and product name or by barcode. If the name is missing, only the barcode
search appears. The Google fallback includes the pack size when known and
“Österreich” to help find Austrian listings.

The dialog shows reported stores when available. Otherwise, a recognized
private label offers a store-specific Preisrunter search. These suggestions
come from the brand list in `src/food_frontier/static/app.js`. All product links
are generated locally and open in a new tab. Search results can include other
variants and do not confirm local stock.

## Run locally

With [uv](https://docs.astral.sh/uv/) installed, run from the project root.

```sh
uv sync --locked
uv run food-frontier download
uv run food-frontier build
uv run food-frontier serve
```

Open <http://127.0.0.1:8000/> or double-click `dist/index.html`. Use
`serve --port 8080` for another local port. All chart assets are included in the
build. To host it statically, copy the contents of `dist/` except `food.sqlite`
and `products.csv`.
The output directory is generated and replaced on each successful build.

The first download caches the [official Parquet snapshot](https://huggingface.co/datasets/openfoodfacts/product-database)
(about 8 GB) under `data/raw/`. Allow extra space for downloads and temporary files.
Run download again to refresh, then build. The build runs offline with the cached
Parquet file and installed packages. Keep snapshot.json alongside the cached file
to reproduce a particular revision. No scheduled refresh is required.

## GitHub Pages

[Refresh Austrian data](.github/workflows/refresh.yml) runs on Mondays at
14:17 UTC or manually on `main`. The first successful refresh each UTC month
builds from the global Parquet file. Other Mondays apply daily changes to
the previous successful run's SQLite database. Each run tests and stores a
complete `food.sqlite`, `products.csv` and `products.js` together in the
`austrian-data` artifact for 90 days.

[Test and deploy Food Frontier](.github/workflows/pages.yml) runs after a
successful refresh, on pushes to `main`, and on manual dispatch. On `main`
it combines the latest successful refresh with the current frontend, runs
browser checks, and publishes only the browser assets. Pull requests and manual runs on
other branches use the offline fixture and never deploy. Code pushes never
download the global file. After changing extraction rules, select **Force a
full Parquet refresh** to reprocess all products. Bump `SCHEMA_VERSION` in
`build.py` for incompatible database changes.

Before the first successful refresh, pushes run fixture checks and leave the
live site in place. To seed the artifact immediately or recover an expired
artifact, run **Refresh Austrian data** on `main` in Actions. A failed
refresh leaves the previous successful snapshot available until it expires.
To reproduce a deployment locally, extract the data artifact into `snapshot/`
and run `uv run --locked food-frontier site snapshot`.

### Incremental refreshes and removals

Run `uv run --locked food-frontier refresh` locally to update from
`dist/food.sqlite`. Pass `--previous snapshot/food.sqlite` to use a downloaded
artifact or `--full` to force a new baseline. A missing or incompatible
database triggers a full download. The separate `build` command remains offline.

Open Food Facts [exports Parquet daily](https://github.com/openfoodfacts/openfoodfacts-exports).
The [food file](https://huggingface.co/datasets/openfoodfacts/product-database/commits/main)
typically changed near 11:30 UTC in December 2026. Its latest global product
modification time seeds the first update, since repository publication can
occur hours later. Each subsequent update starts at the end of the last
processed window.

The importer streams [daily gzip files](https://static.openfoodfacts.org/data/delta/index.txt)
in order, skips previously covered timestamps, and removes products that
lose their Austrian country tag. It uses the same as-sold nutrition basis
as the [Parquet exporter](https://github.com/openfoodfacts/openfoodfacts-exports/blob/main/openfoodfacts_exports/exports/parquet/common.py).
The feed retains about two weeks. A gap triggers a full download. A corrupt
file or failed transfer stops publication and leaves the prior snapshot intact.

The [daily export](https://github.com/openfoodfacts/openfoodfacts-server/blob/main/scripts/mongodb_dump.sh#L44-L64)
only queries the active collection. Deleted products and those moved to
the obsolete collection can disappear without an update. Each full rebuild
compares the original Austrian barcodes from the previous full snapshot
against the new global export. The Actions summary reports two groups.

- `left_austria` counts barcodes still listed globally without the Austrian tag.
- `absent_globally` counts barcodes missing from the active global export.
  These may include deletions, obsolete products or barcode changes.

These counts measure differences between snapshots. They cannot detect a
product added and removed within the interval. `removed_at_refresh` counts
rows from the immediately preceding database that the full rebuild removed,
including changes during the final week. The SQLite `metadata` table records
the source revision, full refresh date, update cursor and parent Actions run.
`full_barcodes` preserves the baseline across increments and `applied_deltas`
lists the processed windows since the last full refresh. Each new database
carries forward the `coverage_history` table while the artifact chain is
intact. To review whether a longer refresh interval would be reasonable, run
this query on `food.sqlite`.

```sql
SELECT comparison_start, comparison_end, baseline_products,
       left_austria, absent_globally,
       round(100.0 * absent_globally / baseline_products, 3) AS absent_percent
FROM coverage_history ORDER BY comparison_end DESC;
```

For an initial comparison, the [November 23, 2026 export](https://huggingface.co/datasets/openfoodfacts/product-database/commit/e49264ae39d1fb35f7abbc4915dbe715af06345b)
had 22,782 Austrian barcodes. By the [December 25 export](https://huggingface.co/datasets/openfoodfacts/product-database/commit/a03ccdad44239d73e4d33f97c5fc3eef3d0372c3),
591 barcodes had joined and five had left. Two of the five remained in
the global food export and three (0.013% of the baseline) were absent.

## Data and coverage

DuckDB filters the global export to products whose countries of sale include
`en:austria`. The app includes imports. This is community-reported coverage and
cannot confirm current availability, prices or stock at a particular shop.
Store names may refer to other countries. Category tags overlap and can be incorrect.
German names take priority, followed by the main name, English, another listed
name and finally the barcode. The newest matching record wins for duplicate
barcodes. Missing barcodes cannot be linked and are counted separately.

The comparison uses [as-sold nutrition](https://openfoodfacts.github.io/documentation/docs/Product-Opener/schemas/schemas/product_nutrition/)
per 100 g or 100 ml for liquids. Use similar products for meaningful comparisons.
The export uses a common 100g field for both bases. Package size is descriptive,
and the pipeline does not convert volume to weight. Calories use energy-kcal, with
kJ divided by 4.184 as a fallback. Protein per 100 kcal is blank for zero energy.

The chart omits obsolete records and products with the following issues.

- Missing or nonfinite values, calories outside 0–900 or protein outside 0–100 g.
- Protein at zero calories or estimated protein energy (4 kcal/g) exceeding total
  energy by more than the larger of 3 kcal and 5%.
- Source errors about as-sold energy values or protein.
- The observed conflicting classification as both milk and pickled cucumbers.

Three consistency checks also exclude products from the chart, search results
and selection CSV. Each check uses the as-sold values and skips missing inputs.
The thresholds allow for rounding and are heuristics.

- When both kcal and kJ are reported, convert kJ to kcal by dividing by 4.184.
  Flag differences greater than both 10 kcal and 20% of the larger value.
- Flag estimated protein energy (4 kcal/g) above 125% of reported calories.
  This catches low-calorie products within the chart's 3 kcal allowance.
- Flag estimated energy from protein and fat (4 and 9 kcal/g respectively)
  exceeding total calories by more than the larger of 10 kcal and 15% of total calories.

SQLite and the full `products.csv` retain excluded records with `comparable=0`
and the reasons in `issues`. Other source warnings remain available for review.
Verify surprising results at the linked product.

## Export and local data

**Export CSV** saves the current filtered comparison with a frontier flag.
Select **Frontier only** to export just the Pareto subset. Import barcodes as
text to preserve leading zeros.

Local builds and refresh artifacts include three data files.

- `food.sqlite` is the canonical snapshot. It contains products, categories,
  product_categories and metadata, including source revision and build counts.
- `products.csv` includes one row per barcode, pipe-separated category tags,
  comparison issues and original quality flags.
- `products.js` holds just the browser fields and category indices derived from SQLite.

For example, find the highest-protein yogurts with at most 60 kcal per 100 g.

```sql
SELECT name, brand, quantity, kcal_100, protein_g_100
FROM products JOIN product_categories USING (barcode)
WHERE tag = 'en:yogurts' AND comparable AND kcal_100 <= 60
ORDER BY protein_g_100 DESC, kcal_100
LIMIT 10;
```

## Verification

```sh
uv run --locked ruff check src tests
uv run --locked pytest
uv run --locked --group browser playwright install --only-shell chromium
uv run --locked --group browser python tests/browser.py
```

Append `dist` to the last command to exercise the real build as well as the
synthetic fixture. The browser test checks desktop and mobile layouts, hover,
selection, ties, recalculation, downloads and direct file opening.

## Attribution

Data © [Open Food Facts contributors](https://world.openfoodfacts.org/).
The original and derived databases are available under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Individual contents are available under the
[Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
If redistributing the database, retain attribution and follow the applicable
share-alike terms. Chart rendering uses the Plotly.js bundle supplied by Plotly.py.
