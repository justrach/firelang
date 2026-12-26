"""Write a self-contained, offline view of a resident compiler search."""
import json
from pathlib import Path


def write_report(report: Path, data: dict):
    # Even host names go through JSON and textContent. Keep end tags out of
    # the script's raw text, and reject non-finite measurements.
    payload = json.dumps(data, allow_nan=False).replace('<', r'\u003c')
    (report / 'index.html').write_text(PAGE.replace('__DATA__', payload), encoding='utf-8')


PAGE = r'''<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fire · Compiler settings</title>
<style>
:root { --ink:#142837; --note:#486173; --line:#d2dfe2; --up:#00624c; --down:#a03720; }
* { box-sizing:border-box }
body { margin:0; background:#f6f8f7; color:var(--ink); font:15px/1.48 system-ui,sans-serif;
       font-variant-numeric:tabular-nums }
main { max-width:1120px; margin:auto; padding:32px 4vw 56px }
header, .line { display:flex; gap:8px 20px; align-items:baseline; justify-content:space-between; flex-wrap:wrap }
h1,h2,h3,p { margin:0 }
h1 { font-size:clamp(24px,4vw,36px); letter-spacing:-.04em }
h2 { font-size:21px; letter-spacing:-.025em }
h3 { font-size:17px }
p,details,small { color:var(--note); font-size:14px }
.tag { color:var(--note); font-size:12px; font-weight:700; letter-spacing:.065em; text-transform:uppercase }
section { margin-top:28px }
.box { border:1px solid var(--line); border-radius:12px; padding:18px; background:white }
#validation { border-top:4px solid var(--ink) }
#validation p,details { margin-top:8px }
summary { cursor:pointer; font-weight:600 }
strong { display:block; font-size:23px; letter-spacing:-.025em }
.stats { display:flex; gap:10px 20px; margin:14px 0 4px; flex-wrap:wrap }
.stats > div { flex:1 0 112px }
.up { color:var(--up) }
.down { color:var(--down) }
.scroll { overflow:auto; margin-top:12px }
table { text-align:right; width:100%; border-collapse:collapse; font-size:14px }
th { color:var(--note); font-weight:600 }
td,th { padding:8px; white-space:nowrap; border-bottom:1px solid var(--line) }
td:first-child,th:first-child { text-align:left }
button { appearance:none; border:0; color:inherit; background:none; font:inherit; cursor:pointer;
         padding:4px 0; font-weight:600 }
button:hover { text-decoration:underline }
button:focus-visible,summary:focus-visible { outline:3px solid #2466ba; outline-offset:1px }
#grid { border-collapse:separate; border-spacing:5px; text-align:center; table-layout:fixed }
#grid td,#grid th { padding:0; white-space:normal; overflow-wrap:anywhere; border-bottom:0 }
#grid td { background:#eef1f1; border-radius:7px }
#grid button { width:100%; height:100%; padding:10px 4px; border-radius:7px }
#grid span { display:block; font-size:19px }
#grid .up { background:#d7f2e9 }
#grid .down { background:#ffe7df }
#compare { margin-top:14px }
#compare strong { font-size:19px }
#compare p { overflow-wrap:anywhere }
#policies tr.selected { background:#e1ecfa }
#policies td:first-child button { color:#154c7e }
#grid button[aria-pressed=true] { box-shadow:inset 0 0 0 2px #154c7e }
#policies th[aria-sort] { color:#154c7e }
#policies .scroll { max-height:420px; border:1px solid var(--line); border-radius:10px; background:white }
#policies th { position:sticky; top:0; background:#f4f8fc }
#policies + p { margin-top:10px }
@media(max-width:620px) {
  main { padding:20px 12px 36px }
  .box { padding:13px }
  #grid { border-spacing:3px; font-size:12px }
  #grid span { font-size:15px }
  #grid button { padding:8px 2px }
  .stats > div { flex-basis:108px }
}
</style>
<main>
<header><h1>Fire · Compiler settings</h1><p id="host"></p></header>
<noscript>Enable JavaScript to explore this offline report.</noscript>
<section id="validation" class="box">
  <div class="line"><div class="tag">Held-out edits</div><b id="status"></b></div>
  <h2 id="match"></h2><div class="stats" id="scores"></div>
  <p id="tools"></p><p id="reason"></p>
  <details id="byedit" hidden><summary>Compare individual edits</summary>
    <p>Median time to publish the executable for each revision. Savings compare the finalist with the incumbent.</p>
    <div class="scroll"><table><thead><tr><th>Source</th><th>Revision</th><th>Fresh</th>
    <th>Incumbent</th><th>Finalist</th><th>Time saved</th></tr></thead><tbody id="edits"></tbody></table></div>
  </details>
  <details><summary>How a setting qualifies</summary>
    <p>Only one finalist advances. It must beat the incumbent in development, then save at least 3%
    across held-out edits. Neither project can slow down by more than 1%. The finalist must win
    a majority of edits and rounds. Median time saved per round must exceed twice the median
    absolute deviation. Totals sum the median duration for each edit.</p>
  </details>
</section>
<section>
  <div class="line"><h2>Development archive</h2><p id="coverage"></p></div>
  <p>Each cell shows its best overall edit time, with equal weight per project.
  Positive percentages mean less time. Select a setting to inspect its trade-offs.</p>
  <details><summary>How to read the grid</summary>
    <p>For each project, we rank edits by the incumbent’s proof cache misses. The lower half are light.
    Each ratio divides incumbent time by candidate time. Overall scores use the geometric mean of
    project ratios. A setting favors one group if its speedup there exceeds the other group’s by more
    than 3%. Otherwise it goes in the balanced column. Empty cells have no measured setting.</p>
  </details>
  <div class="scroll"><table id="grid" aria-label="Best development settings by worker cap and edit behavior"></table></div>
  <div class="box" id="compare" aria-live="polite">
    <div class="tag">Development comparison</div>
    <h3 id="pair"></h3><p id="settings"></p>
    <div class="stats" id="deltas"></div><p id="basis"></p>
  </div>
</section>
<section id="policies">
  <h2>All measured settings</h2>
  <p id="legend"></p>
  <div class="scroll"><table aria-label="Development results"><thead><tr id="columns"></tr></thead>
  <tbody id="body"></tbody></table></div>
</section>
<p>Cold start includes building the private
resident host and linking the first program. Worker counts are configured caps. Auto lets the
compiler decide. Lower thresholds start proof workers sooner when cache misses accumulate.
Batch digits writes decimal numerals together. Scan spans skips runs of irrelevant characters
when processing proof text. Name cache reuses built-in lookups within a single build.
Integer spans copies runs of unchanged proof text when constructing integer queries.
The key cache reuses shared query prefixes. The solver can defer unused definitions and retain
a witness for each equivalent group of unobserved values. The front end can batch token scans
and check names in the current scope. Arena access inlines checked compiler operations.
Solver reuse keeps a separate solver process alive. Parallel proofs lets workers start with a checked prefix.
Link reuse checks prior link inputs before doing additional work on macOS.
Compact SDK links use a verified list of imports. Workers can share completed proof results and
use a different integer solver. The parser can replay moved declarations. Proof text can
be written in batches and reused within an edit.</p>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
'use strict';
const el = id => document.getElementById(id);
const data = JSON.parse(el('data').textContent);
const {rows, decision, incumbent, challenger, cpu_bands, behavior_bands} = data;
const named = new Map(rows.map(r => [r.name, r]));
const elites = rows.filter(r => r.elite);
const fmt = ms => (ms / 1000).toFixed(2) + ' s';
const saved = ratio => (1 - 1 / ratio) * 100;
const pct = ratio => {
  const n = saved(ratio);
  return Math.abs(n) < .005 ? '0.00%' : (n > 0 ? '+' : '−') + Math.abs(n).toFixed(2) + '%';
};
const tone = ratio => Math.abs(saved(ratio)) < .005 ? '' : ratio > 1 ? 'up' : 'down';
function add(parent, tag, text = '', cls = '') {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  parent.append(node);
  return node;
}
function metric(where, title, value, cls = '') {
  const block = add(el(where), 'div');
  add(block, 'small', title);
  add(block, 'strong', value, cls);
}
el('host').textContent = data.host;
el('status').textContent = 'Kept · ' + data.kept;
el('match').textContent = challenger ? challenger + ' vs ' + incumbent : 'Current setting · ' + incumbent;
if (decision) {
  const d = decision;
  if (data.validation) {
    el('byedit').hidden = false;
    for (const edit of data.validation) {
      const tr = el('edits').insertRow();
      const ratio = edit.default / edit.challenger;
      for (const value of [edit.tool, edit.revision, ...[edit.clean, edit.default, edit.challenger]
                          .map(ms => Math.round(ms).toLocaleString('en-US') + ' ms')]) add(tr, 'td', value);
      add(tr, 'td', pct(ratio), tone(ratio));
    }
  }
  metric('scores', 'Time saved', pct(d.speedup), tone(d.speedup));
  metric('scores', 'Incumbent', fmt(d.default_ms));
  metric('scores', 'Finalist', fmt(d.candidate_ms));
  metric('scores', 'Edits won', d.edit_wins + ' / ' + d.edit_count);
  metric('scores', 'Rounds won', d.round_wins + ' / ' + data.rounds);
  el('tools').textContent = Object.entries(d.per_tool).map(([key, value]) =>
    key + ' ' + pct(value.speedup)).join('   ·   ') + '   ·   ' + d.clean_speedup.toFixed(2) + '× vs fresh builds';
  el('reason').textContent = d.accepted ? 'The finalist passed the performance checks.' :
    'The finalist fell short. ' + d.reasons.map(s => s[0].toUpperCase() + s.slice(1) + '.').join(' ');
} else {
  el('reason').textContent = 'No completed validation. Development scores alone cannot qualify a setting.';
}
el('coverage').textContent = elites.length + ' of ' + cpu_bands.length * behavior_bands.length + ' cells filled';
el('legend').textContent = rows.length + ' settings compared with the matching ' + incumbent +
  ' run in each batch. Select a column to sort. Select a name to compare it with its parent.';
const metrics = {quality:'Overall', light:'Light', heavy:'Heavy', cold:'Cold start', worst:'Worst edit'};
const labeled = {jobs:'Workers', threshold:'Threshold', emit:'Batch digits', scan:'Scan spans',
                 names:'Name cache', span:'Integer spans', solver:'Solver reuse',
                 proofs:'Parallel proofs', link:'Link reuse', keys:'Proof keys',
                 slice:'Solver dependencies', share:'Worker reuse', terms:'Proof text',
                 reparse:'Moved declarations', quick:'Worker arithmetic', fastlink:'Compact SDK', batch:'Proof batches',
                 bind:'Runtime bindings', overlap:'Concurrent linking', owner:'Requirement checks', sites:'Moved proof sites', tokens:'Token groups',
                 front:'Lexer and lookups', arena:'Arena access'};
function setting(row, key) {
  if (key === 'jobs') return row.jobs || (row.limit ? 'auto (' + row.limit + ')' : 'auto');
  if (typeof row[key] === 'boolean') return row[key] ? 'on' : 'off';
  return row[key];
}
const choices = [];
function picker(cell, r) {
  const b = add(cell, 'button', r.name);
  b.onclick = () => {
    select(r);
    const panel = el('compare');
    if (panel.getBoundingClientRect().top < 0 || panel.getBoundingClientRect().bottom > innerHeight)
      panel.scrollIntoView({block:'nearest'});
  };
  choices.push([b,r]);
  return b;
}
function select(r) {
  const parent = named.get(r.parent);
  const ref = parent || named.get(incumbent);
  for (const [button, row] of choices) {
    button.setAttribute('aria-pressed', String(row === r));
    if (button.closest('tbody#body')) button.closest('tr').classList.toggle('selected', row === r);
  }
  el('pair').textContent = r.name === incumbent ? incumbent + ' · incumbent' :
    r.name + (parent ? ' vs parent ' + parent.name : ' vs ' + incumbent);
  el('settings').textContent = Object.entries(labeled).map(([key,title]) => {
    const from = ref && ref[key] !== r[key] ? setting(ref,key) + ' → ' : '';
    return title + ' ' + from + setting(r,key);
  }).join('   ·   ');
  el('deltas').replaceChildren();
  for (const [key,title] of Object.entries(metrics)) {
    const ratio = r.vs_parent ? r.vs_parent[key] : r[key] / (ref ? ref[key] : 1);
    metric('deltas', title, pct(ratio), tone(ratio));
  }
  el('basis').textContent = r.vs_parent ?
    'The parent ran again in the same batch. Worst edit shows the largest slowdown or smallest gain on any paired edit.' :
    'Values are relative to the incumbent in this batch. These development measurements can include timing noise.';
}

const grid = el('grid');
const topRow = grid.insertRow();
add(topRow, 'th', 'Worker cap');
for (const name of behavior_bands) add(topRow, 'th', name).scope = 'col';
for (const cpu of cpu_bands) {
  const tr = grid.insertRow();
  add(tr, 'th', cpu).scope = 'row';
  for (const band of behavior_bands) {
    const td = tr.insertCell();
    const r = elites.find(row => row.cpu_band === cpu && row.behavior_band === band);
    if (!r) { td.textContent = '—'; continue; }
    const b = picker(td, r);
    b.className = tone(r.quality);
    add(b, 'span', pct(r.quality));
  }
}
const columns = {name:'Setting', ...metrics, ...labeled, generation:'Generation', elite:'Cell winner'};
let sortKey, ascending;
function sort(key) {
  ascending = sortKey === key ? !ascending : !(key in metrics || key === 'elite');
  sortKey = key;
  for (const th of el('columns').children) {
    th.removeAttribute('aria-sort');
    const active = th.dataset.key === key;
    if (active) th.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
    th.firstChild.textContent = columns[th.dataset.key] + (active ? ascending ? ' ↑' : ' ↓' : '');
  }
  const ordered = [...el('body').rows].sort((a,b) => {
    const x = named.get(a.dataset.name)[key], y = named.get(b.dataset.name)[key];
    return (ascending ? 1 : -1) * (x < y ? -1 : x > y ? 1 : 0);
  });
  el('body').replaceChildren(...ordered);
}
for (const [key,title] of Object.entries(columns)) {
  const th = add(el('columns'), 'th');
  th.scope = 'col';
  th.dataset.key = key;
  add(th, 'button', title).onclick = () => sort(key);
}
for (const row of rows) {
  const tr = el('body').insertRow();
  tr.dataset.name = row.name;
  picker(tr.insertCell(), row);
  for (const key of Object.keys(metrics)) add(tr, 'td', pct(row[key]), tone(row[key]));
  for (const key of Object.keys(labeled)) add(tr, 'td', setting(row,key));
  add(tr, 'td', row.generation);
  add(tr, 'td', row.elite ? 'Yes' : '—');
}
sort('quality');
if (rows.length) select(named.get(challenger) || named.get(incumbent) || rows[0]);
</script>
</html>
'''
