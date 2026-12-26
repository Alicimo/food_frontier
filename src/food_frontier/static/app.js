"use strict";

const $ = (id) => document.getElementById(id);
const fmt = (n) => n.toLocaleString("en-GB", { maximumFractionDigits: 2 });
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
function button(text, fn, cls) {
  const el = node("button", text, cls);
  el.onclick = fn;
  return el;
}
function link(text, url, cls) {
  const el = node("a", text + " ↗", cls);
  el.href = url;
  el.target = "_blank";
  el.rel = "noopener";
  return el;
}
const escapeText = (text) =>
  String(text).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const normalized = (text) =>
  text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
const offered = new Map([
  ["en:yogurts", ["Yogurt", "Joghurt"]],
  ["en:milks", ["Milk", "Milch"]],
  ["en:skyrs", ["Skyr", ""]],
  ["en:quarks", ["Topfen", "Quark"]],
  ["en:plain-yogurts", ["Plain yogurt", "Naturjoghurt"]],
  ["en:cheeses", ["Cheese", "Käse"]],
]);

// Visit equal-calorie points in descending protein order. Only exact ties
// with the latest improvement may share its place on the frontier.
function frontier(products) {
  const result = [];
  const candidates = products.filter((p) => p.protein > 0);
  for (const p of candidates.sort((a, b) => a.kcal - b.kcal || b.protein - a.protein)) {
    const last = result.at(-1);
    if (!last || p.protein > last.protein || (p.kcal === last.kcal && p.protein === last.protein))
      result.push(p);
  }
  return result;
}

let categories,
  category,
  products,
  shown = [],
  best = new Set(),
  only = false;

function init(data) {
  const meta = data.metadata;
  categories = data.categories.map(([tag, label], id) => ({
    id,
    tag,
    label: offered.get(tag)?.[0] || label,
    match: normalized([label, tag, ...(offered.get(tag) || [])].join(" ")),
    count: 0,
  }));
  products = data.products
    .map(([code, name, brand, quantity, kcal, protein, stores, obsolete, issues, tags, warning]) => {
      // Older snapshots stored consistency issues separately after the category IDs.
      issues ||= warning;
      if (!obsolete && !issues) for (const id of tags) categories[id].count++;
      return {
        code,
        name,
        brand,
        quantity,
        kcal,
        protein,
        stores,
        obsolete,
        issues,
        tags,
        ratio: kcal > 0 && protein != null ? (protein * 100) / kcal : null,
        match: normalized([name, brand, code].join(" ")),
      };
    })
    .filter((p) => !p.obsolete);
  const comparableCount = products.filter((p) => !p.issues).length;
  categories = categories.filter((c) => c.count > 0);
  categories.sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  categories.unshift({
    id: -1,
    tag: "all",
    label: "All categories",
    match: "all categories",
    count: comparableCount,
  });
  $("quick").append(node("span", "Quick picks"));
  for (const key of offered.keys()) {
    const cat = categories.find((c) => c.tag === key);
    if (!cat) continue;
    const el = button(cat.label, () => choose(cat));
    el.dataset.id = cat.id;
    $("quick").append(el);
  }
  $("stamp").textContent =
    fmt(comparableCount) + " products · " + (meta.snapshot || meta.built).slice(0, 10);
  $("category").disabled = false;
  $("loading").hidden = true;
  $("explorer").hidden = false;
  choose(categories.find((c) => c.tag === "en:yogurts") || categories[0]);
}

function choose(cat) {
  category = cat;
  $("chosen").textContent = cat.label;
  for (const el of $("quick").querySelectorAll("button")) {
    el.classList.toggle("active", Number(el.dataset.id) === cat.id);
  }
  closePicker();
  update();
}
function choices() {
  const query = normalized($("find").value.trim());
  $("choices").replaceChildren();
  const matches = categories.filter((c) => c.match.includes(query));
  let offset = 0;
  function more() {
    for (const cat of matches.slice(offset, offset + 100)) {
      const el = button(cat.label, () => {
        choose(cat);
        $("category").focus();
      });
      el.title = cat.tag;
      el.append(node("span", fmt(cat.count)));
      $("choices").append(el);
    }
    offset += 100;
    if (offset < matches.length) {
      const next = button("Show more categories", () => {
        next.remove();
        more();
      });
      $("choices").append(next);
    }
  }
  more();
  if (!$("choices").childElementCount) $("choices").textContent = "No matching categories";
  $("choices").scrollTop = 0;
}
function closePicker() {
  $("picker").hidden = true;
  $("category").setAttribute("aria-expanded", "false");
}
$("category").onclick = () => {
  if (!$("picker").hidden) return closePicker();
  $("picker").hidden = false;
  $("category").setAttribute("aria-expanded", "true");
  $("find").value = "";
  choices();
  $("find").focus();
};
$("find").oninput = choices;
$("find").onkeydown = (event) => {
  if (event.key === "Enter") $("choices").querySelector("button")?.click();
};
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("picker").hidden) {
    closePicker();
    $("category").focus();
  }
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".category")) closePicker();
});
$("query").oninput = update;
$("all").onclick = () => {
  only = false;
  update();
};
$("only").onclick = () => {
  only = true;
  update();
};

function update() {
  if (!category) return;
  const terms = normalized($("query").value.trim()).split(/\s+/);
  const selected = products.filter(
    (p) =>
      (category.id < 0 || p.tags.includes(category.id)) && terms.every((t) => p.match.includes(t)),
  );
  const valid = selected.filter((p) => !p.issues);
  const line = frontier(valid);
  best = new Set(line);
  shown = only ? line : valid;
  $("all").setAttribute("aria-pressed", String(!only));
  $("only").setAttribute("aria-pressed", String(only));
  $("coverage").textContent =
    fmt(valid.length) +
    " comparable · " +
    fmt(selected.length - valid.length) +
    " excluded for data quality";
  $("chartTitle").textContent = category.label;
  $("plotCount").textContent = fmt(shown.length);
  $("total").textContent = fmt(line.length);
  $("export").disabled = !shown.length;
  $("best").replaceChildren(...line.map(productRow));
  $("best").scrollTop = 0;
  plot(shown, line, valid.length);
}

function productRow(p) {
  const row = button(null, () => details(p), "item");
  const title = node("span");
  title.append(
    node("b", p.name),
    node("small", [p.brand, p.quantity].filter(Boolean).join(" · ") || p.code),
  );
  row.title = p.name;
  row.append(
    title,
    node("strong", fmt(p.protein) + " g"),
    node("span", fmt(p.kcal)),
    node("span", p.ratio == null ? "—" : fmt(p.ratio) + " g", "ratio"),
  );
  return row;
}

function plot(points, line, comparableCount) {
  const chart = $("chart");
  if (!points.length) {
    Plotly.purge(chart);
    chart.textContent = comparableCount
      ? "All matching products have 0 g of protein. Choose All products to see them."
      : "No comparable products. Try another category or search.";
    $("reset").disabled = true;
    return;
  }
  $("reset").disabled = false;
  chart.textContent = "";
  const groups = new Map();
  for (const p of points) {
    const key = p.kcal + "/" + p.protein;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }
  const unique = [...groups.values()].map((g) => g[0]);
  function trace(list, optimal) {
    return {
      type: "scatter",
      mode: optimal ? "lines+markers" : "markers",
      x: list.map((p) => p.kcal),
      y: list.map((p) => p.protein),
      line: { color: "#dc5726", width: 2 },
      marker: optimal
        ? { size: 11, color: "#e9602c", line: { width: 1.6, color: "white" } }
        : { size: 9, color: "rgba(41,143,122,.66)", line: { width: 0.6, color: "white" } },
      customdata: list.map((p) => p.kcal + "/" + p.protein),
      text: list.map((p) => {
        const n = groups.get(p.kcal + "/" + p.protein).length;
        return (
          "<b>" +
          escapeText(p.name.slice(0, 50)) +
          "</b><br>" +
          escapeText([p.brand, p.quantity].filter(Boolean).join(" · ")) +
          "<br>" +
          fmt(p.kcal) +
          " kcal · " +
          fmt(p.protein) +
          " g protein" +
          (p.ratio == null ? "" : "<br>" + fmt(p.ratio) + " g / 100 kcal") +
          (n > 1 ? "<br>Click to see all " + n + " products here" : "")
        );
      }),
      hovertemplate: "%{text}<extra></extra>",
    };
  }
  const axis = {
    gridcolor: "#e5ebe6",
    zeroline: false,
    tickfont: { size: 12 },
    rangemode: "tozero",
    automargin: true,
  };
  const layout = {
    showlegend: false,
    margin: { l: 55, r: 20, t: 14, b: 54 },
    hovermode: "closest",
    hoverdistance: 14,
    font: { family: "Arial, sans-serif", color: "#536862", size: 13 },
    hoverlabel: {
      bgcolor: "#153c34",
      font: { color: "white", size: 13 },
      bordercolor: "#153c34",
      align: "left",
    },
    xaxis: { ...axis, title: { text: "Calories (kcal)", standoff: 12 }, nticks: 8 },
    yaxis: { ...axis, title: { text: "Protein (g)", standoff: 9 }, nticks: 7 },
  };
  Plotly.newPlot(
    chart,
    [
      trace(
        unique.filter((p) => !best.has(p)),
        false,
      ),
      trace(
        line.filter((p, i) => !i || p.kcal !== line[i - 1].kcal),
        true,
      ),
    ],
    layout,
    { responsive: true, displayModeBar: false, scrollZoom: false },
  );
  chart.on("plotly_click", (event) => {
    const group = groups.get(event.points[0].customdata);
    if (!group) return;
    if (group.length === 1) return details(group[0]);
    const headings = document.querySelector("aside .rank").cloneNode(true);
    modal("Products at this point", headings, ...group.map(productRow));
  });
}
$("reset").onclick = () =>
  Plotly.relayout($("chart"), { "xaxis.autorange": true, "yaxis.autorange": true });

$("export").onclick = () => {
  const rows = [
    [
      "barcode",
      "name",
      "brand",
      "quantity",
      "kcal_100",
      "protein_g_100",
      "g_per_100kcal",
      "frontier",
      "stores",
      "category",
      "source_url",
    ],
  ];
  // Keep the CSV ordered by protein per 100 kcal, with undefined ratios last.
  for (const p of shown.toSorted((a, b) => (b.ratio ?? -1) - (a.ratio ?? -1)))
    rows.push([
      p.code,
      p.name,
      p.brand,
      p.quantity,
      p.kcal,
      p.protein,
      p.ratio,
      best.has(p),
      p.stores,
      category.tag,
      url(p),
    ]);
  const csv = rows
    .map((row) => row.map((v) => '"' + String(v ?? "").replaceAll('"', '""') + '"').join(","))
    .join("\r\n");
  const a = node("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  a.download = "food-frontier-selection.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};

function modal(title, ...content) {
  $("body").replaceChildren(node("h2", title), ...content);
  $("modal").showModal();
  $("modal").scrollTop = 0;
}
const url = (p) => "https://world.openfoodfacts.org/product/" + encodeURIComponent(p.code);

// Match complete brand names only. A brand suggests a search, never stock.
const brandKey = (name) => normalized(name).replace(/[^\p{L}\p{N}]/gu, "");
const shops = new Map();
for (const [shop, brands] of Object.entries({
  BILLA: ["BILLA Bio", "BILLA Immer Gut", "Clever", "Ja! Natürlich"],
  SPAR: ["SPAR Natur*pur", "SPAR Premium", "SPAR Enjoy", "SPAR Veggie", "S-Budget"],
  HOFER: ["Milfina", "Crane", "Zurück zum Ursprung"],
  Lidl: ["Milbona"],
  PENNY: [],
  dm: ["dmBio"],
})) {
  for (const brand of [shop, ...brands]) shops.set(brandKey(brand), shop);
}

function preisrunter(term, market) {
  const params = new URLSearchParams({ s: term });
  if (market) params.set("markets", market.toLowerCase());
  return "https://preisrunter.at/suche/?" + params;
}

function shopping(p) {
  const brands = (p.brand || "")
    .split(",")
    .map((b) => b.trim())
    .filter(Boolean);
  const brand = brands[0];
  const hasName = p.name !== p.code;
  const addBrand = hasName && brand && !brandKey(p.name).includes(brandKey(brand));
  const query = addBrand ? brand + " " + p.name : p.name;
  const shop = brands.map((b) => shops.get(brandKey(b))).find(Boolean);

  const section = node("section", null, "shopping");
  section.append(node("h3", "Find on Preisrunter"));
  if (p.stores?.trim()) {
    section.append(node("p", "Reported stores · " + p.stores));
  } else if (shop) {
    const suggestion = node("p", "Suggested by brand · ");
    suggestion.append(link(shop, preisrunter(query, shop)));
    section.append(suggestion);
  }
  const actions = node("div", null, "actions");
  if (hasName) actions.append(link("Search by name", preisrunter(query), "link"));
  actions.append(link("Search by barcode", preisrunter(p.code), hasName ? "secondary" : "link"));
  const fallback = node("p", "Local stock may vary. ");
  const q = [query, p.quantity, "Österreich"].filter(Boolean).join(" ");
  fallback.append(link("Search Google", "https://www.google.com/search?" + new URLSearchParams({ q })));
  section.append(actions, fallback);
  return section;
}

function details(p) {
  modal(
    p.name,
    node("p", [p.brand, p.quantity].filter(Boolean).join(" · ")),
    node("strong", fmt(p.kcal) + " kcal · " + fmt(p.protein) + " g protein per 100 g or 100 ml"),
    node("p", p.ratio == null ? "" : fmt(p.ratio) + " g of protein per 100 kcal"),
    shopping(p),
    node("p", "Barcode · " + p.code),
    link("View on Open Food Facts", url(p)),
  );
}
$("about").onclick = () =>
  modal(
    "How it works",
    node(
      "p",
      "Each dot compares calories and protein per 100 g of food or 100 ml of liquid as sold. The upper left favours more protein and fewer calories.",
    ),
    node(
      "p",
      "The orange Pareto frontier shows products you can’t improve on one measure without giving up ground on the other. Ties share a dot. Click a dot for details.",
    ),
    node(
      "p",
      "The bold column shows protein per 100 g of food or 100 ml of liquid. The last column shows protein per 100 kcal. A dash means the product has zero calories.",
    ),
    node(
      "p",
      "Category and search filters recalculate the frontier. Drag to zoom and use Reset zoom to return. Export CSV saves the current selection. Choose Frontier only to export just those products.",
    ),
    node(
      "p",
      "We exclude products with inconsistent calorie, protein or fat values. Category counts include only comparable products. Products with zero protein appear in All products and never qualify for the frontier.",
    ),
    node(
      "p",
      "Community records can include unusual categories or outdated products. We omit entries with missing or invalid comparison data. Check the original label before relying on a result.",
    ),
  );
try {
  init(foodSnapshot);
} catch (error) {
  $("loading").hidden = false;
  $("loading").textContent =
    "Could not load products. Keep all the built files together and refresh.";
  console.error(error);
}
