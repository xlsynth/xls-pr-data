# SPDX-License-Identifier: Apache-2.0
"""Package the monthly plots and per-PR handoffs in a self-contained HTML file."""

import base64
import json
from pathlib import Path


def write_turn_report(path, reports, rows):
    """Embed the chart PNGs and ordered (side, seconds) segments for offline use."""
    images = {year: base64.b64encode(png).decode("ascii") for year, png in reports.items()}
    data = json.dumps({"images": images, "rows": rows}, allow_nan=False, separators=(",", ":"))
    # Even a non-executable script element can be terminated by a literal closing tag.
    Path(path).write_text(_HTML.replace("__DATA__", data.replace("<", r"\u003c")), encoding="utf-8")


_HTML = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Estimated time waiting on Google · XLSynth PRs</title>
<style>
  body { max-width: 1240px; margin: 1rem auto; color: #122d42; font: 1rem/1.5 system-ui, sans-serif }
  header, section { padding: 0 2.3% }
  header, .controls, #totals, #dates { display: flex; align-items: center; flex-wrap: wrap; gap: .6rem 1.4rem }
  header, #dates { justify-content: space-between }
  h1, h2 { font-size: 1.15rem; font-weight: 600; margin: 0 }
  label, #dates, #summary { color: #485f71; font-size: .9rem }
  #summary { margin-left: auto }
  select { font: inherit; color: #122d42; background: white; border: 1px solid #aabdc9;
           padding: .4rem; margin-left: .35rem; border-radius: .4rem }
  figure { margin: .6rem 0; overflow-x: auto }
  img { display: block; width: 100%; min-width: 840px }
  section { border-top: 1px solid #dce5ea; padding-top: 1rem; font-variant-numeric: tabular-nums }
  #dates { margin-top: 1rem }
  #strip { display: flex; margin: .4rem 0; border-radius: .35rem; overflow: hidden }
  #strip div { container-type: inline-size; line-height: 2.2rem; text-align: center; color: white;
               white-space: nowrap; overflow: hidden }
  @container (width < 90px) { #strip span { visibility: hidden } }
  #totals span::before { content: ""; display: inline-block; width: .75em; height: .75em;
                         border-radius: .15em; background: var(--side); margin-right: .4em }
</style>
<header>
  <h1>XLSynth PRs in google/xls</h1>
  <label>Closure year<select id="year"></select></label>
</header>
<figure><img id="plot" alt="Monthly distributions of time on Google's turn and full-cycle medians"></figure>
<section>
  <div class="controls">
    <h2>Turn history</h2>
    <label>Closure month<select id="month"></select></label>
    <label>PR<select id="pr"></select></label>
    <span id="summary" aria-live="polite"></span>
  </div>
  <div aria-live="polite">
    <div id="dates"></div>
    <div id="strip"></div>
    <div id="totals"></div>
  </div>
</section>
<script type="application/json" id="data">__DATA__</script>
<script>
const get = id => document.getElementById(id);
const {images, rows} = JSON.parse(get("data").textContent);
const year = get("year"), month = get("month"), pr = get("pr");
const sides = {google: ["Google", "#23747b"], xlsynth: ["XLSynth", "#b75026"], unknown: ["Unknown", "#566575"]};
const date = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium", timeZone: "UTC"});
function duration(seconds) {
  if (seconds < 60) return Math.round(seconds) + "s";
  const minutes = Math.round(seconds / 60);
  return [Math.floor(minutes / 1440) + "d", Math.floor(minutes / 60) % 24 + "h", minutes % 60 + "m"]
    .filter(part => !part.startsWith("0")).join(" ");
}
function append(parent, tag, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
function showPR() {
  const row = rows.find(r => r.number === Number(pr.value));
  const dates = get("dates"), strip = get("strip"), totals = get("totals");
  for (const node of [dates, strip, totals]) node.replaceChildren();
  if (!row) return;
  if (row.segments.length) {
    append(dates, "span", date.format(new Date(row.start)) + " · adjusted start");
    append(dates, "span", date.format(new Date(row.end)) + (row.month === "Open" ? " · open" : " · closed"));
  } else {
    append(dates, "span", row.month === "Open" ? "Waiting for the adjusted start" :
           "Closed at or before the adjusted start");
  }
  const sums = {google: 0, xlsynth: 0, unknown: 0};
  for (const [side, seconds] of row.segments) {
    if (!seconds) continue;
    sums[side] += seconds;
    const [name, color] = sides[side];
    const part = append(strip, "div");
    part.style.flex = seconds + " 1 0%";
    part.style.background = color;
    part.title = name + " · " + duration(seconds);
    part.setAttribute("role", "img");
    part.setAttribute("aria-label", part.title);
    append(part, "span", duration(seconds));
  }
  for (const [side, [name, color]] of Object.entries(sides)) {
    if (side === "unknown" && !sums[side]) continue;
    append(totals, "span", name + " " + duration(sums[side])).style.setProperty("--side", color);
  }
  append(totals, "strong", "Total " + duration(sums.google + sums.xlsynth + sums.unknown));
}
function hasHandoffs(row) {
  // Prefer an example with visible stretches of both sides' time.
  return row.segments.length >= 3 && ["google", "xlsynth"].every(s =>
    row.segments.some(([side, seconds]) => side === s && seconds >= row.full_hours * 3600 * 0.08));
}
function median(rows, key) {
  const sorted = rows.map(r => r[key]).sort((a, b) => a - b);
  const i = (sorted.length - 1) / 2;
  return duration((sorted[Math.floor(i)] + sorted[Math.ceil(i)]) * 1800);
}
function showMonth() {
  const choices = rows.filter(r => r.month === month.value);
  get("summary").textContent = choices.length ? choices.length + (choices.length === 1 ? " PR" : " PRs") +
    " · Median on Google’s turn " + median(choices, "google_hours") +
    " · Median full cycle " + median(choices, "full_hours") : "";
  pr.replaceChildren(...choices.map(r => new Option("#" + r.number, r.number)));
  const example = choices.find(hasHandoffs);
  if (example) pr.value = example.number;
  showPR();
}
function showYear() {
  get("plot").src = "data:image/png;base64," + images[year.value];
  const subset = rows.filter(r => year.value === "All years" || r.month.startsWith(year.value) || r.month === "Open");
  const months = [...new Set(subset.map(r => r.month))].sort();
  month.replaceChildren(...months.map(m => new Option(m, m)));
  const example = subset.find(r => r.month !== "Open" && hasHandoffs(r));
  if (example) month.value = example.month;
  showMonth();
}
year.replaceChildren(...Object.keys(images).sort().reverse().map(y => new Option(y, y)));
year.onchange = showYear;
month.onchange = showMonth;
pr.onchange = showPR;
showYear();
</script>
</html>
"""
