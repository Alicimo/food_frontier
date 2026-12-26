# Food Frontier

[Explore the live site](https://alicimo.github.io/food_frontier/)

Explore protein and calories in products reported for sale in Austria. Pick a category,
search a product, brand or barcode, then select a dot to inspect the product and its
Open Food Facts entry. The orange line connects the Pareto frontier. A product drops
off the frontier if another has at least as much protein and at most as many calories,
with a strict improvement in at least one measure. Exact ties share a dot and remain
separate products in the list. Each frontier row highlights protein per 100 g
of food or 100 ml of liquid. The last column shows protein per 100 kcal.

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

[The Pages workflow](https://github.com/Alicimo/food_frontier/actions/workflows/pages.yml)
runs on pushes to `main`, every Monday at 04:17 UTC, and on manual dispatch.
It downloads the current snapshot, builds and tests the explorer, and publishes
only the browser assets. Pull requests use the small offline fixture and do not deploy.
A failed build leaves the previous site in place.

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

Other source warnings remain available for review. These checks cannot catch all
incorrect labels or categories. Verify surprising results at the linked product.

## Export and local data

**Export CSV** saves the current filtered comparison with a frontier flag.
Select **Frontier only** to export just the Pareto subset. Import barcodes as
text to preserve leading zeros.

Local builds include three data files.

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
