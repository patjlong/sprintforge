"""The setup page: one self-contained HTML document (inline CSS and JS, no CDN, no web fonts), served by
uiserver.py with the run's key and a per-response nonce filled in. It reads the event history from
/events (Server-Sent Events, full replay) or /state (polling) and draws the seven steps.

render_replay() makes the same page as a file that needs no server (contract 10f): the events are embedded
as window.__SF_REPLAY__ before the page script, which then skips SSE and polling, draws the final state and
shows a small "Replay of the setup page" banner. diag.py writes it into every diagnostic bundle."""
import json

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:,">
<title>SprintForge Setup</title>
<style nonce="__SF_NONCE__">
:root {
  --bg: #120e24; --panel: #1d1740; --panel2: #251e50; --line: #3d3470;
  --text: #f4f1fc; --soft: #cfc7e8; --purple: #450084; --lilac: #a684f0;
  --gold: #cbb677; --gold2: #e3d2a0; --ok: #4ade80; --fail: #fb7f96; --amber: #f5c26b;
  --mono: "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono", Menlo, Consolas, monospace;
}
* { box-sizing: border-box; }
html { font-size: 18px; background: var(--bg); color: var(--text); }
body { margin: 0; background: var(--bg); color: var(--text);
  font-family: "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans", "Segoe UI", system-ui, sans-serif;
  line-height: 1.45; -webkit-font-smoothing: antialiased; }
button { font: inherit; }
a.btn { font-family: inherit; line-height: 1.45; }
.wrap { max-width: 1720px; margin: 0 auto; padding: 22px 28px 40px; }
[hidden] { display: none !important; }
.num-t { font-variant-numeric: tabular-nums; }

/* header */
.top { display: grid; grid-template-columns: 1fr auto; gap: 8px 28px; align-items: start; }
h1 { font-size: 2.05rem; line-height: 1.15; margin: 0; letter-spacing: 0.005em; }
h1 .mark { display: inline-block; width: 14px; height: 14px; border-radius: 3px; background: var(--gold);
  margin-right: 12px; vertical-align: 0.18em; }
.meta { color: var(--soft); font-size: 1rem; margin-top: 4px; }
.meta b { color: var(--text); font-weight: 600; }
.what { grid-column: 1 / -1; margin: 6px 0 0; color: var(--soft); font-size: 1.02rem; max-width: 80ch; }
.overall { text-align: right; }
.pct { font-size: 2.6rem; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums; }
.pill { display: inline-flex; align-items: center; gap: 8px; margin-top: 8px; padding: 4px 12px; border-radius: 999px;
  border: 1px solid var(--line); background: var(--panel); font-size: 0.86rem; color: var(--soft); white-space: nowrap; }
.dot { width: 9px; height: 9px; border-radius: 50%; background: var(--soft); flex: none; }
.pill.live .dot { background: var(--ok); }
.pill.wait .dot { background: var(--amber); }
.pill.gone .dot { background: #8d84b0; }
.preview { grid-column: 1 / -1; margin-top: 10px; padding: 10px 16px; border: 2px solid var(--gold); border-radius: 12px;
  background: #2a2350; color: var(--gold2); font-weight: 600; font-size: 1.05rem; }
.preview span { font-weight: 400; color: var(--soft); }

/* now line and overall bar */
.nowbox { margin-top: 18px; padding: 14px 20px 16px; background: var(--panel); border: 1px solid var(--line); border-radius: 14px; }
.nowline { display: flex; gap: 12px; align-items: baseline; font-size: 1.15rem; min-height: 1.7em; }
.nowline .lbl { color: var(--gold); font-weight: 700; flex: none; }
.nowline .txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; min-width: 0; }
.nowbtns { display: flex; gap: 10px; flex: none; }
.nowbtns:empty { display: none; }
.nowbtns .btn { padding: 7px 18px; }
.bar { position: relative; height: 12px; border-radius: 999px; background: var(--panel2); overflow: hidden;
  border: 1px solid var(--line); }
.bar > i { position: absolute; left: 0; top: 0; bottom: 0; width: 0; background: var(--lilac); border-radius: 999px;
  transition: width 0.35s ease-out; }
.bar.big { height: 16px; margin-top: 10px; }
.bar.ok > i { background: var(--ok); }
.bar.gold > i { background: var(--gold); }
.bar.fail > i { background: var(--fail); }
.bar.ind > i { width: 30% !important; animation: slide 1.6s ease-in-out infinite; }
@keyframes slide { 0% { left: -30%; } 100% { left: 100%; } }
.meter { display: inline-block; width: 160px; height: 10px; border-radius: 999px; background: var(--panel2);
  border: 1px solid var(--line); overflow: hidden; vertical-align: middle; }
.meter > i { display: block; height: 100%; background: var(--gold); }
.nowsub { margin-top: 6px; color: var(--soft); font-size: 0.92rem; }
.nowsub:empty { display: none; }

/* end banner */
.final { margin-top: 18px; padding: 18px 22px; border-radius: 14px; background: var(--panel);
  border: 1px solid var(--line); border-left: 10px solid var(--soft); }
.final.ok { border-left-color: var(--ok); }
.final.pending, .final.partial { border-left-color: var(--amber); }
.final.stopped, .final.failed, .final.selftest-failed { border-left-color: var(--fail); }
.final h2 { margin: 0; font-size: 1.7rem; }
.final.ok h2 { color: var(--ok); }
.final.pending h2, .final.partial h2 { color: var(--amber); }
.final.stopped h2, .final.failed h2, .final.selftest-failed h2 { color: var(--fail); }
.final p { margin: 6px 0 0; }
.final .eject { color: var(--gold2); }
.final .actions { margin-top: 12px; display: flex; gap: 12px; flex-wrap: wrap; }
.final .actions:empty, .final p:empty { display: none; }

/* layout */
.grid { display: grid; grid-template-columns: minmax(340px, 420px) minmax(0, 1fr); gap: 22px; margin-top: 18px; align-items: start; }
.steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.step-btn { width: 100%; display: grid; grid-template-columns: 44px 1fr auto; gap: 14px; align-items: start; text-align: left;
  padding: 12px 14px; border-radius: 12px; border: 1px solid transparent; background: transparent; color: var(--text); cursor: pointer; }
.step-btn:hover { background: #1a1538; }
.step-btn:focus-visible { outline: 3px solid var(--gold); outline-offset: 2px; }
.step.focus .step-btn { background: var(--panel); border-color: var(--line); box-shadow: inset 4px 0 0 var(--lilac); }
.st-title { display: block; font-size: 1.18rem; font-weight: 700; line-height: 1.25; }
.st-why { display: block; font-size: 0.84rem; color: var(--soft); margin-top: 3px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.step.focus .st-why { -webkit-line-clamp: unset; display: block; }
.st-state { display: block; font-size: 0.86rem; margin-top: 4px; color: var(--soft); font-weight: 600; }
.step.working .st-state { color: var(--lilac); }
.step.done .st-state { color: var(--ok); }
.step.attention .st-state { color: var(--amber); }
.step.failed .st-state { color: var(--fail); }
.step.skipped .st-title, .step.skipped .st-why { color: #a39bc4; }
.elapsed { font-size: 0.9rem; color: var(--soft); padding-top: 4px; font-variant-numeric: tabular-nums; white-space: nowrap; }

/* state icon */
.icon { position: relative; width: 40px; height: 40px; border-radius: 50%; border: 2px solid var(--line);
  display: flex; align-items: center; justify-content: center; font-weight: 700; color: var(--soft); background: var(--bg); }
.icon .n { font-size: 1rem; }
.icon svg { display: none; width: 24px; height: 24px; fill: none; stroke-width: 3; stroke-linecap: round; stroke-linejoin: round; }
.icon .spin { display: none; position: absolute; inset: -2px; border-radius: 50%; border: 3px solid transparent;
  border-top-color: var(--lilac); border-right-color: var(--lilac); animation: spin 0.9s linear infinite; }
.working > .step-btn .icon, .icon.working { border-color: var(--line); color: var(--lilac); }
.working > .step-btn .icon .spin, .icon.working .spin { display: block; }
.done > .step-btn .icon, .icon.done { border-color: var(--ok); background: #13301f; }
.done > .step-btn .icon .n, .icon.done .n { display: none; }
.done > .step-btn .icon .ck, .icon.done .ck { display: block; stroke: var(--ok); }
.attention > .step-btn .icon, .icon.attention { border-color: var(--amber); background: #33280f; }
.attention > .step-btn .icon .n, .icon.attention .n { display: none; }
.attention > .step-btn .icon .ex, .icon.attention .ex { display: block; stroke: var(--amber); }
.failed > .step-btn .icon, .icon.failed { border-color: var(--fail); background: #3a1622; }
.failed > .step-btn .icon .n, .icon.failed .n { display: none; }
.failed > .step-btn .icon .x, .icon.failed .x { display: block; stroke: var(--fail); }
.skipped > .step-btn .icon, .icon.skipped { border-style: dashed; }
.skipped > .step-btn .icon .n, .icon.skipped .n { display: none; }
.skipped > .step-btn .icon .dash, .icon.skipped .dash { display: block; stroke: #a39bc4; }
.ck path { stroke-dasharray: 26; stroke-dashoffset: 0; animation: draw 0.5s ease-out both; }
.icon.static .ck path { animation: none; }
.icon.sm { width: 30px; height: 30px; flex: none; }
.icon.sm svg { width: 18px; height: 18px; }
.icon.sm .n { font-size: 0.8rem; }
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes draw { from { stroke-dashoffset: 26; } to { stroke-dashoffset: 0; } }

/* detail panel */
.detail { background: var(--panel); border: 1px solid var(--line); border-radius: 16px; padding: 22px 26px 26px; min-height: 420px; }
.d-head .kicker { color: var(--gold); font-weight: 700; font-size: 0.85rem; letter-spacing: 0.08em; text-transform: uppercase; }
.d-head h2 { margin: 2px 0 6px; font-size: 1.6rem; }
.d-head p { margin: 0; color: var(--soft); max-width: 90ch; }
.follow { float: right; }
.section { margin-top: 20px; }
.section h3 { margin: 0 0 10px; font-size: 1.1rem; color: var(--gold2); }
.muted { color: var(--soft); }
.small { font-size: 0.86rem; }
.callout { margin-top: 16px; padding: 12px 16px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel2); }
.callout.ok { border-color: #2f6d47; }
.callout.ok b { color: var(--ok); }
.callout.amber { border-color: #7a6232; }
.callout.amber b { color: var(--amber); }
.callout.fail { border-color: #7d3446; }
.callout.fail b { color: var(--fail); }
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px; padding: 12px 22px; border-radius: 12px;
  border: 2px solid var(--line); background: var(--panel2); color: var(--text); font-weight: 700; cursor: pointer;
  text-decoration: none; font-size: 1.02rem; }
.btn:hover { border-color: var(--lilac); }
.btn:focus-visible { outline: 3px solid var(--gold); outline-offset: 2px; }
.btn.primary { background: var(--gold); border-color: var(--gold); color: #120e24; }
.btn.primary:hover { background: var(--gold2); border-color: var(--gold2); }
.btn.big { padding: 15px 30px; font-size: 1.2rem; }
.btn.small { padding: 6px 12px; font-size: 0.86rem; border-radius: 9px; }
.btn[disabled] { opacity: 0.55; cursor: default; }
.answerbar { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; margin-top: 16px; }
.answered { font-size: 1.1rem; font-weight: 700; }

/* rows */
.rows { display: flex; flex-direction: column; gap: 8px; }
.row { display: flex; gap: 14px; align-items: flex-start; padding: 10px 14px; border-radius: 12px; background: var(--panel2);
  border: 1px solid transparent; }
.row .body { flex: 1; min-width: 0; }
.row .lbl { font-weight: 700; }
.row .val { color: var(--soft); font-size: 0.94rem; }
.row .detail-line { color: var(--soft); font-size: 0.82rem; font-family: var(--mono); margin-top: 2px; overflow-wrap: anywhere; }
.chip { flex: none; font-size: 0.82rem; font-weight: 700; padding: 3px 10px; border-radius: 999px; border: 1px solid var(--line);
  color: var(--soft); white-space: nowrap; }
.chip.ok { color: var(--ok); border-color: #2f6d47; }
.chip.warn { color: var(--amber); border-color: #7a6232; }
.chip.fail { color: var(--fail); border-color: #7d3446; }
.chip.info, .chip.skip { color: var(--soft); }
.chip.owner { color: var(--amber); border-color: #7a6232; }
.chip.setup { color: var(--lilac); border-color: #5a4a9a; }
.health { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(420px, 100%), 1fr)); gap: 8px; }

/* plan */
.summary { font-size: 1.25rem; font-weight: 600; margin-top: 16px; }
.spacebar { display: flex; height: 36px; border-radius: 10px; overflow: hidden; border: 1px solid var(--line); background: var(--panel2); }
.spacebar > span { display: block; height: 100%; overflow: hidden; white-space: nowrap; text-overflow: clip; font-size: 0.8rem;
  font-weight: 700; line-height: 36px; padding-left: 8px; }
.seg-used { background: var(--lilac); color: #120e24; }
.seg-add { background: var(--gold); color: #120e24; }
.seg-free { background: transparent; color: var(--soft); font-weight: 600; }
.seg-res { background: #3d3470; color: var(--gold2); box-shadow: inset 3px 0 0 var(--gold2); }
.sw.seg-res { box-shadow: none; border: 2px solid var(--gold2); }
.legend { display: flex; flex-wrap: wrap; gap: 8px 22px; margin-top: 10px; font-size: 0.92rem; color: var(--soft); }
.legend b { color: var(--text); font-variant-numeric: tabular-nums; }
.sw { display: inline-block; width: 14px; height: 14px; border-radius: 4px; margin-right: 7px; vertical-align: -2px; }
table.items { width: 100%; border-collapse: collapse; font-size: 0.95rem; }
table.items th { text-align: left; color: var(--soft); font-weight: 600; font-size: 0.84rem; padding: 6px 10px; border-bottom: 1px solid var(--line); }
table.items td { padding: 8px 10px; border-bottom: 1px solid #2c2459; vertical-align: top; }
table.items td.size { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
table.items .what { color: var(--soft); font-size: 0.84rem; }
table.items tr.keep td, table.items tr.skip td { color: #a39bc4; }
.act { font-weight: 700; white-space: nowrap; }
.act.add, .act.update { color: var(--gold2); }
pre.cmd, code.cmd { font-family: var(--mono); background: #0d0a1c; border: 1px solid var(--line); border-radius: 10px;
  color: #e9e4fb; font-size: 0.95rem; }
pre.cmd { margin: 8px 0 0; padding: 10px 14px; white-space: pre-wrap; overflow-wrap: anywhere; }
code.cmd { padding: 3px 8px; }
details.cmds summary { cursor: pointer; color: var(--lilac); font-size: 0.86rem; margin-top: 4px; }

/* copy */
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(400px, 100%), 1fr)); gap: 10px; align-items: start; }
.card { padding: 9px 14px; border-radius: 12px; background: var(--panel2); border: 1px solid transparent; }
.card .more { display: none; }
.card.working .more, .card.failed .more, .card.has-src .more { display: block; }
.card .sz { font-size: 0.82rem; color: var(--soft); font-variant-numeric: tabular-nums; white-space: nowrap; }
.card.working .sz { display: none; }
.card.working { border-color: #5a4a9a; }
.card .top-row { display: flex; gap: 10px; align-items: center; }
.card .name { font-weight: 700; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.card .state { font-size: 0.86rem; font-weight: 700; color: var(--soft); white-space: nowrap; }
.card.done .state, .card.kept .state { color: var(--ok); }
.card.working .state { color: var(--lilac); }
.card.failed .state { color: var(--fail); }
.card .bar { margin-top: 9px; height: 10px; }
.card .nums { display: flex; justify-content: space-between; gap: 10px; margin-top: 5px; font-size: 0.82rem; color: var(--soft); }
.card .nums .src { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.card .nums .b { font-variant-numeric: tabular-nums; white-space: nowrap; }
.overallcopy { display: flex; justify-content: space-between; gap: 14px; font-size: 1.05rem; margin: 14px 0 6px; flex-wrap: wrap; }
.overallcopy b { font-variant-numeric: tabular-nums; }
.links { display: grid; gap: 14px; margin-top: 16px; }
.linkrow { padding: 14px 16px; border-radius: 12px; background: var(--panel2); }
.linkrow .lbl { font-weight: 700; }
.linkrow .url { font-family: var(--mono); font-size: 1rem; margin: 6px 0; overflow-wrap: anywhere; user-select: all; }
.warnnote { color: var(--amber); font-size: 0.9rem; }

/* log */
.logbox { margin-top: 22px; }
pre.log { margin: 10px 0 0; max-height: 420px; overflow: auto; padding: 12px 14px; background: #0d0a1c; border: 1px solid var(--line);
  border-radius: 12px; font-family: var(--mono); font-size: 0.82rem; line-height: 1.4; color: #ddd6f5; white-space: pre-wrap; overflow-wrap: anywhere; }

@media (max-height: 820px) {
  .wrap { padding-top: 14px; }
  h1 { font-size: 1.75rem; }
  .what { font-size: 0.95rem; }
  .preview { margin-top: 6px; padding: 7px 14px; font-size: 0.95rem; }
  .nowbox { margin-top: 10px; padding: 10px 16px 12px; }
  .grid, .final { margin-top: 12px; }
  .detail { padding: 16px 20px 20px; }
  .d-head p { font-size: 0.92rem; }
  .step-btn { padding: 9px 12px; }
}
@media (max-width: 1100px) {
  .grid { grid-template-columns: 1fr; }
  .cards, .health { grid-template-columns: 1fr; }
}
/* narrow windows (a half-screen browser, a phone): one column, a 16 px gutter, no sideways scroll */
@media (max-width: 860px) {
  .wrap { padding: 14px 16px 32px; }
  .top { grid-template-columns: minmax(0, 1fr); }
  .overall { text-align: left; }
  .pill { white-space: normal; }
  .grid { grid-template-columns: minmax(0, 1fr); }
  .step-btn { grid-template-columns: 44px minmax(0, 1fr) auto; }
  .detail { padding: 16px 14px 20px; min-height: 0; }
  .nowline { flex-wrap: wrap; }
  .btn { max-width: 100%; white-space: normal; text-align: center; }
  table.items { display: block; max-width: 100%; overflow-x: auto; }
  .spacebar > span { font-size: 0.7rem; }
}
code.cmd { overflow-wrap: anywhere; }
.replay { grid-column: 1 / -1; margin-top: 10px; padding: 8px 14px; border: 1px solid var(--line); border-radius: 12px;
  background: var(--panel); color: var(--gold2); font-size: 0.95rem; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div>
      <h1><span class="mark" aria-hidden="true"></span>SprintForge Setup</h1>
      <div class="meta">Box <b id="box">this box</b> &nbsp;&middot;&nbsp; App <b id="appver">reading the stick</b>
        <span id="metaextra"></span></div>
    </div>
    <div class="overall">
      <div class="pct" id="pct" aria-live="off">0%</div>
      <div class="pill" id="pill"><span class="dot"></span><span id="pilltxt">Connecting</span></div>
    </div>
    <p class="what">This checks this box, installs SprintForge into the team's own folder from this USB stick, and
      starts it. Nothing outside the team folder changes without asking.</p>
    <div class="preview" id="preview" hidden>Preview, nothing is being installed. <span id="previewtxt">This replays a
      sample run so you can see each step.</span></div>
    <div class="replay" id="replay" hidden></div>
  </header>

  <section class="nowbox" id="nowbox" aria-label="Progress">
    <div class="nowline"><span class="lbl">Now:</span><span class="txt" id="now" aria-live="polite">Starting</span>
      <span class="nowbtns" id="nowbtns"></span></div>
    <div class="bar big"><i id="overallfill"></i></div>
    <div class="nowsub" id="nowsub"></div>
  </section>

  <section class="final" id="final" hidden aria-live="polite">
    <h2 id="finaltitle"></h2>
    <p id="finalreason"></p>
    <p id="finalreport" class="muted"></p>
    <p id="finaleject" class="eject"></p>
    <div class="actions" id="finalactions"></div>
  </section>

  <main class="grid">
    <ol class="steps" id="steps" aria-label="Setup steps"></ol>
    <section class="detail" id="detail" aria-live="off"></section>
  </main>

  <section class="logbox">
    <button class="btn small" id="logtoggle" aria-expanded="false">Show details</button>
    <span class="muted small" id="logcount"></span>
    <pre class="log" id="log" hidden></pre>
  </section>
</div>
<script nonce="__SF_NONCE__">
(function () {
"use strict";
var KEY = "__SF_KEY__";
var FORCE_POLL = /[?&]poll=1(&|$)/.test(location.search);
/* a diagnostic bundle's setup-page.html: the events are embedded, there is no server to ask */
var REPLAY = window.__SF_REPLAY__ || null;
try {
  if (REPLAY === null && location.search.indexOf("k=") < 0) { history.replaceState(null, "", "/?k=" + encodeURIComponent(KEY)); }
} catch (e) { /* the page still works */ }

var STEPS = [
  {id: "check", title: "Check this box",
   why: "Reads the graphics card, Ubuntu version, disk space and network. Changes nothing.",
   long: "Setup looks at this box first. It only reads: the graphics card (GPU) and its driver, the Ubuntu version, the team's disk space and quota (the team's share of the disk), and the network."},
  {id: "plan", title: "Review the plan",
   why: "Shows what is added and the space it takes. Nothing is written before Install.",
   long: "Everything setup will add to the team's folder, the space it takes out of the team's 80 GB, and anything that needs the box owner. Nothing is written until someone clicks Install here or types y in the terminal."},
  {id: "copy", title: "Copy and check every file",
   why: "Copies each part from the stick and checks its fingerprint.",
   long: "Each part is copied from the stick into the team folder and checked against its fingerprint (SHA-256: a long number computed from every byte of a file; if a single byte differs, it does not match and the copy is not used)."},
  {id: "setup", title: "Set up the software",
   why: "Python environments, Ollama, the avatar and voice data, the services.",
   long: "A Python environment is a private folder with the exact code libraries one part of SprintForge needs. Ollama is the program that runs the language model on this box. Background services are the programs that run SprintForge behind the scenes; they start when SprintForge is started, not at boot."},
  {id: "owner", title: "Ask the box owner",
   why: "Only if a system step is missing. Lists the exact commands.",
   long: "A few steps change the box itself and need an administrator (sudo). Setup does everything else first, then lists the exact commands for the server administrator or IT. Waiting here is not a failure."},
  {id: "health", title: "Health check",
   why: "Tests the graphics card, language model, voice, speech recognition and web page.",
   long: "SprintForge's own doctor tests each part and gives every check a one-line reason. Green is good, amber is worth a look, red needs a fix."},
  {id: "selftest", title: "Self-test",
   why: "A short exam runs by itself: the avatar speaks, answers are typed in, voice and video are measured.",
   long: "A short exam runs by itself with no one watching: the avatar speaks, answers are typed in, the voice and video are measured. The step turns green only when every check passed."},
  {id: "launch", title: "Start SprintForge",
   why: "Starts the exam and shows the links.",
   long: "SprintForge is started and the links appear: one for student laptops on the room network, one for this screen (the kiosk), and the professor's private link."}
];
var STATE_WORDS = {waiting: "Waiting", working: "Working", done: "Done", attention: "Needs attention",
  skipped: "Skipped", failed: "Stopped here"};
/* fixed weights for the overall percent (the same as viewmodel.py): bytes for copying, counts for the rest */
var WEIGHTS = {check: 3, plan: 3, copy: 48, setup: 20, owner: 2, health: 10, selftest: 9, launch: 5};

var S = {
  meta: {}, steps: {}, now: "Starting", items: {}, itemOrder: [], subs: {}, subOrder: [], probe: {}, probeRows: null,
  plan: null, ask: null, answer: null, owner: null, checks: {}, checkOrder: [], space: null, launch: null,
  final: null, linger: false, log: [], lastSeq: 0, serverNow: 0, clientAt: 0, copyDone: 0, samples: [],
  conn: "connecting", ended: false, selected: null, animated: {}, logDirty: true, sending: false, prof: null,
  counts: {}, waiting: null, services: {}, serviceOrder: [], selftest: null, lastT: 0
};
STEPS.forEach(function (s) { S.steps[s.id] = {state: "waiting", note: null, start: null, end: null}; });

function $(id) { return document.getElementById(id); }
function esc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function api(path) { return path + (path.indexOf("?") < 0 ? "?" : "&") + "k=" + encodeURIComponent(KEY); }
function gb(n) {
  n = Number(n) || 0;
  if (n >= 1e9) { return (n / 1e9).toFixed(1) + " GB"; }
  if (n >= 1e6) { return Math.round(n / 1e6) + " MB"; }
  if (n >= 1e3) { return Math.round(n / 1e3) + " KB"; }
  return n + " B";
}
function clock(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  var ss = (s < 10 ? "0" : "") + s;
  return h ? h + ":" + (m < 10 ? "0" : "") + m + ":" + ss : m + ":" + ss;
}
function serverTime() {
  if (S.final && S.finalT != null) { return S.finalT; }
  if (REPLAY) { return S.serverNow; }
  return S.serverNow + (performance.now() / 1000 - S.clientAt);
}
function svgIcons() {
  return '<span class="n"></span><span class="spin"></span>' +
    '<svg class="ck" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.2 4.2L19 7"/></svg>' +
    '<svg class="ex" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6v8M12 18.5v.5"/></svg>' +
    '<svg class="x" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7L7 17"/></svg>' +
    '<svg class="dash" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 12h10"/></svg>';
}
function iconHtml(state, key, label) {
  var anim = "";
  if (state === "done" && key) { if (S.animated[key]) { anim = " static"; } else { S.animated[key] = 1; } }
  return '<span class="icon sm ' + esc(state) + anim + '">' + svgIcons().replace('<span class="n"></span>',
    '<span class="n">' + esc(label || "") + '</span>') + '</span>';
}

/* ------------------------------------------------------------------ events */
function apply(ev) {
  if (!ev || typeof ev.seq !== "number" || ev.seq <= S.lastSeq) { return; }
  S.lastSeq = ev.seq;
  if (typeof ev.t === "number") { S.lastT = ev.t; }
  var it, st;
  switch (ev.type) {
    case "count": S.counts[ev.step] = ev; if (S.waiting && S.waiting.step === ev.step) { S.waiting = null; } break;
    case "waiting": S.waiting = ev; break;
    case "service":
      if (!S.services[ev.name]) { S.serviceOrder.push(ev.name); }
      S.services[ev.name] = ev;
      break;
    case "selftest": applySelftest(ev); break;
    case "meta": Object.keys(ev).forEach(function (k) { S.meta[k] = ev[k]; }); break;
    case "step":
      st = S.steps[ev.id];
      if (!st) { break; }
      if (ev.state === "working") { if (st.start == null) { st.start = ev.t; } st.end = null; }
      if (ev.state === "done" || ev.state === "failed" || ev.state === "skipped" || ev.state === "attention") {
        if (st.start == null) { st.start = ev.t; }
        st.end = ev.t;
        if (S.waiting && S.waiting.step === ev.id) { S.waiting = null; }
      }
      st.state = ev.state;
      if (ev.note != null) { st.note = ev.note; }
      break;
    case "activity": S.now = ev.text; break;
    case "log":
      S.log.push(ev.line);
      if (S.log.length > 300) { S.log.splice(0, S.log.length - 300); }
      S.logDirty = true;
      break;
    case "probe": S.probe[ev.key] = ev.state; break;
    case "probe_rows": S.probeRows = ev.rows; break;
    case "plan":
      S.plan = ev;
      (ev.items || []).forEach(function (row) {
        if (row.action !== "add" && row.action !== "update") { return; }
        if (!S.items[row.id]) { S.items[row.id] = {id: row.id, done: 0, state: "waiting"}; S.itemOrder.push(row.id); }
        it = S.items[row.id];
        it.name = it.name || row.name; it.what = row.what; it.total = it.total || row.bytes;
        it.srcCode = row.source; it.sourceText = row.source_text;
      });
      (ev.setup_steps || []).forEach(function (s) {
        if (!S.subs[s.id]) { S.subs[s.id] = {id: s.id, state: "waiting"}; S.subOrder.push(s.id); }
        S.subs[s.id].label = S.subs[s.id].label || s.label;
      });
      break;
    case "ask": S.ask = ev; S.answer = null; S.sending = false; break;
    case "answer": S.answer = ev; S.ask = null; S.sending = false; break;
    case "item":
      if (!S.items[ev.id]) { S.items[ev.id] = {id: ev.id, done: 0, state: "waiting"}; S.itemOrder.push(ev.id); }
      it = S.items[ev.id];
      ["name", "what", "total", "state", "note", "source"].forEach(function (k) { if (ev[k] != null) { it[k] = ev[k]; } });
      if (ev.state === "working" && it.startT == null) { it.startT = ev.t; }
      break;
    case "progress":
      if (!S.items[ev.id]) { S.items[ev.id] = {id: ev.id, done: 0, state: "working"}; S.itemOrder.push(ev.id); }
      it = S.items[ev.id];
      var before = Math.min(it.done || 0, it.total || Infinity);
      it.done = ev.done; if (ev.total) { it.total = ev.total; }
      S.copyDone += Math.min(it.done, it.total || Infinity) - before;
      S.samples.push([ev.t, S.copyDone]);
      while (S.samples.length > 2 && ev.t - S.samples[0][0] > 30) { S.samples.shift(); }
      break;
    case "sub":
      if (!S.subs[ev.id]) { S.subs[ev.id] = {id: ev.id, state: "waiting"}; S.subOrder.push(ev.id); }
      ["label", "state", "note"].forEach(function (k) { if (ev[k] != null) { S.subs[ev.id][k] = ev[k]; } });
      break;
    case "owner": S.owner = ev; break;
    case "check":
      if (!S.checks[ev.name]) { S.checkOrder.push(ev.name); }
      S.checks[ev.name] = ev;
      break;
    case "space": S.space = ev; break;
    case "launch": S.launch = ev; break;
    case "linger": S.linger = true; break;
    case "final": S.final = ev; S.finalT = ev.t; break;
  }
}

function applySelftest(raw) {
  /* selftest.py --progress lines arrive unchanged in ev.line (a JSON object per line) */
  var ev = raw;
  if (typeof raw.line === "string" && raw.line.charAt(0) === "{") {
    try { ev = JSON.parse(raw.line); } catch (e) { return; }
    if (!ev || typeof ev !== "object") { return; }
  }
  var t = S.selftest || (S.selftest = {done: null, total: null, frames: null, fps: null, level: null, rows: [], idx: {}});
  if (ev.done != null) { t.done = ev.done; }
  if (ev.total != null) { t.total = ev.total; }
  if (ev.frames != null) { t.frames = ev.frames; }
  if (ev.fps != null) { t.fps = ev.fps; }
  if (ev.audio_level != null) { t.level = ev.audio_level; }
  var name = ev.check || ev.name;
  if (name != null) {
    if (t.idx[name] == null) { t.idx[name] = t.rows.length; t.rows.push({name: name, state: "running", detail: null}); }
    var r = t.rows[t.idx[name]];
    if (ev.state != null) { r.state = ev.state; }
    if (ev.detail != null) { r.detail = ev.detail; }
  }
}
function countText(c) {
  if (!c) { return ""; }
  return (c.label || "Working") + ": " + (c.done || 0) + (c.total ? " of " + c.total : "") + (c.current ? " (" + c.current + ")" : "");
}
function waitText(w) {
  if (!w) { return ""; }
  var secs = Math.max(0, Math.floor(serverTime() - (w.t || 0)));
  return w.text + ": " + secs + " s so far.";
}

/* ------------------------------------------------------------------ the step tracker */
function buildSteps() {
  var ol = $("steps");
  STEPS.forEach(function (s, i) {
    var li = document.createElement("li");
    li.className = "step waiting";
    li.id = "step-" + s.id;
    li.innerHTML = '<button class="step-btn" type="button"><span class="icon">' +
      svgIcons().replace('<span class="n"></span>', '<span class="n">' + (i + 1) + '</span>') + '</span>' +
      '<span class="text"><span class="st-title">' + esc(s.title) + '</span><span class="st-why">' + esc(s.why) +
      '</span><span class="st-state">Waiting</span></span><span class="elapsed"></span></button>';
    li.querySelector("button").addEventListener("click", function () {
      S.selected = (S.selected === s.id && focusAuto() === s.id) ? null : s.id;
      render(true);
    });
    ol.appendChild(li);
  });
}

function focusAuto() {
  if (S.ask) { return "plan"; }
  if (S.final) {
    if (S.final.focus && S.steps[S.final.focus]) { return S.final.focus; }
    if (S.launch) { return "launch"; }
    for (var j = STEPS.length - 1; j >= 0; j--) { if (S.steps[STEPS[j].id].state === "failed") { return STEPS[j].id; } }
  }
  for (var i = 0; i < STEPS.length; i++) {
    var stt = S.steps[STEPS[i].id].state;
    if (stt === "working") { return STEPS[i].id; }
  }
  var last = "check";
  STEPS.forEach(function (s) { if (S.steps[s.id].state !== "waiting") { last = s.id; } });
  return last;
}
function focusStep() { return S.selected || focusAuto(); }

function stepStateText(id) {
  var st = S.steps[id];
  var t = STATE_WORDS[st.state] || st.state;
  if (id === "owner" && st.state === "attention") { t = "Waiting on the box owner"; }
  if (id === "plan" && S.ask) { t = "Waiting for Install or Cancel"; }
  if (st.state === "skipped" && st.note) { t = "Skipped: " + st.note; }
  return t;
}
function renderSteps(focus) {
  STEPS.forEach(function (s) {
    var st = S.steps[s.id], li = $("step-" + s.id);
    var shown = (s.id === "plan" && S.ask) ? "attention" : st.state;     /* waiting for a person: amber */
    var cls = "step " + shown + (focus === s.id ? " focus" : "");
    if (li.className !== cls) { li.className = cls; }
    var stTxt = stepStateText(s.id);
    var el = li.querySelector(".st-state");
    if (el.textContent !== stTxt) { el.textContent = stTxt; }
    var e = "";
    if (st.start != null) {
      var end = st.end != null ? st.end : (st.state === "working" || (s.id === "plan" && S.ask) ? serverTime() : null);
      if (end != null) { e = clock(end - st.start); }
    }
    var elx = li.querySelector(".elapsed");
    if (elx.textContent !== e) { elx.textContent = e; }
  });
}

/* ------------------------------------------------------------------ overall progress */
function copyTotals() {
  var done = 0, total = 0;
  S.itemOrder.forEach(function (id) {
    var it = S.items[id];
    var t = Number(it.total) || 0;
    total += t;
    done += (it.state === "done" || it.state === "kept") ? t : Math.min(Number(it.done) || 0, t);
  });
  return {done: done, total: total};
}
function overallPct() {
  if (S.final && (S.final.state === "ok" || S.final.state === "dry" || (S.final.state === "pending" && S.launch))) { return 100; }
  var sum = 0;
  STEPS.forEach(function (s) {
    var w = WEIGHTS[s.id], st = S.steps[s.id].state;
    if (st === "done" || st === "skipped" || st === "attention") { sum += w; return; }
    if (st !== "working") { return; }
    if (s.id === "copy") {
      var c = copyTotals();
      sum += c.total ? w * Math.min(1, c.done / c.total) : 0;
    } else if (s.id === "setup") {
      var n = S.subOrder.length, d = 0;
      S.subOrder.forEach(function (id) { if (S.subs[id].state === "done") { d++; } });
      sum += n ? w * d / n : 0;
    } else if (s.id === "health") {
      var hc = S.counts.health;
      sum += w * Math.min(0.9, hc && hc.total ? hc.done / hc.total : S.checkOrder.length / 13);
    } else if (s.id === "selftest") {
      var tt = S.selftest;
      sum += w * Math.min(0.95, tt && tt.total ? (tt.done || 0) / tt.total : 0);

    } else {
      sum += w * 0.3;
    }
  });
  return Math.max(0, Math.min(99, Math.floor(sum)));
}
function etaText() {
  if (S.steps.copy.state !== "working" || S.samples.length < 2) { return ""; }
  var a = S.samples[0], b = S.samples[S.samples.length - 1];
  var dt = b[0] - a[0], db = b[1] - a[1];
  var c = copyTotals();
  if (dt < 4 || db <= 0 || !c.total) { return ""; }
  var rate = db / dt, left = (c.total - c.done) / rate;
  var mins = Math.ceil(left / 60);
  var lt = left < 50 ? "under a minute" : (mins <= 1 ? "about a minute" : "about " + mins + " minutes");
  return "Copying: " + gb(c.done) + " of " + gb(c.total) + " checked, " + lt + " left for the files (" +
    gb(rate) + " per second).";
}

/* ------------------------------------------------------------------ detail panels */
function panelHead(id) {
  var i = 0;
  for (; i < STEPS.length; i++) { if (STEPS[i].id === id) { break; } }
  var s = STEPS[i];
  var follow = S.selected ? '<button class="btn small follow" type="button" data-act="follow">Follow live</button>' : "";
  return '<div class="d-head">' + follow + '<div class="kicker">Step ' + (i + 1) + ' of ' + STEPS.length + '</div><h2>' + esc(s.title) +
    '</h2><p>' + esc(s.long) + '</p></div>';
}

function panelCheck() {
  var rowsHtml = "";
  var keys = ["gpu", "os", "disk", "network", "desktop"];
  var labels = {gpu: "Graphics card (GPU) and its driver", os: "Ubuntu version", disk: "Disk space and the team's quota",
    network: "Network", desktop: "Desktop and browser"};
  var rows = {};
  (S.probeRows || []).forEach(function (r) { rows[r.key] = r; });
  keys.forEach(function (k) {
    var r = rows[k], p = S.probe[k];
    var state = r ? (r.state === "ok" ? "done" : (r.state === "warn" ? "attention" : "skipped")) : (p === "working" ? "working" : (p === "done" ? "done" : "waiting"));
    var chip = r ? '<span class="chip ' + esc(r.state) + '">' + (r.state === "ok" ? "OK" : (r.state === "warn" ? "Look" : "Note")) + '</span>' : "";
    rowsHtml += '<div class="row">' + iconHtml(state, "probe-" + k, "") + '<div class="body"><div class="lbl">' +
      esc(r ? r.label : labels[k]) + '</div><div class="val">' + esc(r ? r.value : (p === "working" ? "Checking now" : (p === "done" ? "Checked" : "Not yet"))) +
      '</div></div>' + chip + '</div>';
  });
  return panelHead("check") + '<div class="section"><div class="rows">' + rowsHtml + '</div></div>';
}

function spaceHtml(sp) {
  var L = Number(sp.limit) || 80e9, U = Number(sp.used_now) || 0, A = Number(sp.add) || 0, R = Number(sp.reserve) || 25e9;
  var F = Math.max(0, L - U - A - R);
  function pct(x) { return Math.max(0, Math.min(100, x / L * 100)).toFixed(2) + "%"; }
  var resW = Math.max(0, Math.min(R, L - Math.min(L, U + A)));
  var html = '<div class="spacebar" role="img" aria-label="Team space: ' + esc(gb(U)) + ' used, this install ' + esc(gb(A)) +
    ', ' + esc(gb(R)) + ' kept free for recordings, out of ' + esc(gb(L)) + '">' +
    '<span class="seg-used" style="width:' + pct(Math.min(U, L)) + '">' + (U / L > 0.09 ? "Used" : "") + '</span>' +
    '<span class="seg-add" style="width:' + pct(Math.min(A, Math.max(0, L - U))) + '">' + (A / L > 0.12 ? "This install" : "") + '</span>' +
    '<span class="seg-free" style="width:' + pct(F) + '">' + (F / L > 0.08 ? "Free" : "") + '</span>' +
    '<span class="seg-res" style="width:' + pct(resW) + '">' + (resW / L > 0.15 ? "For recordings" : "") + '</span></div>';
  html += '<div class="legend">' +
    '<span><span class="sw seg-used"></span>Already used <b>' + esc(gb(U)) + '</b></span>' +
    '<span><span class="sw seg-add"></span>This install <b>about ' + esc(gb(A)) + '</b></span>' +
    '<span><span class="sw" style="background:transparent;border:1px solid #3d3470"></span>Free after <b>' + esc(gb(F)) + '</b></span>' +
    '<span><span class="sw seg-res"></span>Kept free for recordings <b>' + esc(gb(R)) + '</b></span>' +
    '<span>of the team\'s <b>' + esc(gb(L)) + '</b>' + (sp.has_quota ? "" : " (no quota is set on this box, so setup counts the instructor's 80 GB)") + '</span></div>';
  html += '<p class="muted small" style="margin:8px 0 0">SprintForge will take about ' + esc(gb(sp.footprint_after)) +
    ' in all, inside its ' + esc(gb(sp.budget)) + ' budget.</p>';
  return html;
}

function rootChip(state) {
  var words = {done: ["ok", "Already done"], off: ["info", "Not used"], setup: ["setup", "Setup does it"],
    owner: ["owner", "Needs the server administrator or IT"], optional: ["info", "Optional"]};
  var w = words[state] || ["info", state];
  return '<span class="chip ' + w[0] + '">' + esc(w[1]) + '</span>';
}

function panelPlan() {
  var p = S.plan;
  if (!p) { return panelHead("plan") + '<p class="muted section">Reading the plan from the stick.</p>'; }
  var n = p.counts ? p.counts.add : 0;
  var html = panelHead("plan");
  html += '<div class="summary">' + (n ? "Setup will add " + n + " part" + (n === 1 ? "" : "s") + " to " + esc(p.sf_home) +
    ": about " + esc(gb(p.space.add)) + " once installed." : "Everything is already installed in " + esc(p.sf_home) + ". Nothing to add.") + '</div>';
  html += answerBar(p);
  if (p.counts && (p.counts.keep || p.counts.skip)) {
    html += '<p class="muted small" style="margin:4px 0 0">' + (p.counts.keep ? p.counts.keep + " already there" : "") +
      (p.counts.keep && p.counts.skip ? ", " : "") + (p.counts.skip ? p.counts.skip + " optional upgrade" + (p.counts.skip === 1 ? "" : "s") + " left out" : "") + '.</p>';
  }
  if (!p.outside || !p.outside.length) {
    html += '<div class="callout ok"><b>Nothing outside the team folder will change.</b> Every file goes into ' + esc(p.sf_home) + '.</div>';
  } else {
    html += '<div class="callout amber"><b>Outside the team folder:</b> ' + esc(p.outside.join("; ")) + '. ' +
      (p.owner_needed && p.owner_needed.length ? "Setup lists the commands for the server administrator or IT; it never runs them without an administrator." :
        (p.sudo === "password" ? "Setup asks for the team password in the terminal before it runs them." : "Setup runs these itself and shows each command first.")) + '</div>';
  }
  if (p.space && p.space.problems && p.space.problems.length) {
    html += '<div class="callout fail"><b>This does not fit.</b> ' + esc(p.space.problems.join(" ")) + '</div>';
  }
  html += '<div class="section"><h3>Space in the team\'s ' + esc(gb(p.space.limit)) + '</h3>' + spaceHtml(p.space) + '</div>';
  html += '<div class="section"><h3>What goes into ' + esc(p.sf_home) + '</h3><table class="items"><thead><tr><th>Part</th><th>Action</th>' +
    '<th style="text-align:right">On the stick</th><th>Comes from</th></tr></thead><tbody>';
  (p.items || []).forEach(function (r) {
    html += '<tr class="' + esc(r.action) + '"><td><div>' + esc(r.name) + '</div><div class="what">' + esc(r.what) + '</div></td>' +
      '<td><span class="act ' + esc(r.action) + '">' + esc(r.action_text) + '</span></td><td class="size">' + esc(gb(r.bytes)) + '</td>' +
      '<td>' + esc(r.source_text || "") + '</td></tr>';
  });
  html += '</tbody></table></div>';
  html += '<div class="section"><h3>System steps (outside the team folder)</h3><div class="rows">';
  (p.root || []).forEach(function (r) {
    html += '<div class="row"><div class="body"><div class="lbl">' + esc(r.title) + '</div><div class="val">' + esc(r.reason) + '</div>' +
      (r.commands && r.commands.length && (r.state === "owner" || r.state === "setup") ? '<details class="cmds"><summary>Show the commands</summary><pre class="cmd">' +
        esc(r.commands.join("\n")) + '</pre></details>' : "") + '</div>' + rootChip(r.state) + '</div>';
  });
  html += '</div></div>';
  return html;
}

function answerBar(p) {
  var html = '<div class="answerbar">';
  if (S.ask) {
    var dis = S.sending ? " disabled" : "";
    html += '<button class="btn primary big" type="button" data-act="install"' + dis + '>Install</button>' +
      '<button class="btn big" type="button" data-act="cancel"' + dis + '>Cancel</button>' +
      '<span class="muted">Or answer in the terminal window: type y and press Enter.' +
      (S.ask.auto_after ? " This preview goes on by itself after " + Math.round(S.ask.auto_after) + " seconds." : "") + '</span>';
  } else if (S.answer) {
    var where = {page: "on this page", terminal: "in the terminal", auto: "by the preview, nobody clicked"}[S.answer.source] || S.answer.source;
    html += '<span class="answered" style="color:' + (S.answer.approve ? "var(--ok)" : "var(--fail)") + '">Answered ' + esc(where) + ": " +
      (S.answer.approve ? "Install" : "Cancel") + '</span>';
  } else if (p.dry) {
    html += '<span class="answered" style="color:var(--gold2)">Dry run: this is the plan only. Nothing will be installed.</span>';
  } else if (p.approval === "yes") {
    html += '<span class="answered" style="color:var(--ok)">Approved in advance (--yes).</span>';
  } else if (p.approval === "resume") {
    html += '<span class="answered" style="color:var(--ok)">Approved earlier' + (p.approved_utc ? " (" + esc(p.approved_utc) + ")" : "") + '; continuing.</span>';
  }
  return html + '</div>';
}
function itemStateText(it) {
  if (it.state === "done") { return "Verified"; }
  if (it.state === "kept") { return "Already there"; }
  if (it.state === "failed") { return "Problem"; }
  if (it.state === "dry") { return "Would copy"; }
  if (it.state === "working") {
    var n = it.note || "copying";
    return n.charAt(0).toUpperCase() + n.slice(1);
  }
  return "Waiting";
}
function cardHtml(it) {
  var t = Number(it.total) || 0, d = Math.min(Number(it.done) || 0, t);
  if (it.state === "done" || it.state === "kept") { d = t; }
  var pc = t ? (d / t * 100) : (it.state === "done" || it.state === "kept" ? 100 : 0);
  var srcLine = it.source || it.sourceText || "From the stick";
  var stateCls = it.state || "waiting";
  var hasSrc = it.source && (stateCls === "done" || stateCls === "kept") ? " has-src" : "";
  return '<div class="card ' + esc(stateCls) + hasSrc + '" id="card-' + esc(it.id) + '"><div class="top-row">' +
    iconHtml(stateCls === "kept" ? "done" : (stateCls === "dry" ? "skipped" : stateCls), "item-" + it.id, "") +
    '<span class="name" title="' + esc(it.what || "") + '">' + esc(it.name || it.id) + '</span><span class="sz">' + esc(gb(t)) +
    '</span><span class="state">' + esc(itemStateText(it)) + '</span></div><div class="more">' +
    '<div class="bar' + (stateCls === "done" || stateCls === "kept" ? " ok" : (stateCls === "failed" ? " fail" : "")) + '"><i style="width:' + pc.toFixed(1) + '%"></i></div>' +
    '<div class="nums"><span class="src">' + esc(srcLine) + '</span><span class="b">' + esc(gb(d)) + ' of ' + esc(gb(t)) + '</span></div></div></div>';
}
function panelCopy() {
  var c = copyTotals();
  var html = panelHead("copy");
  if (!S.itemOrder.length) {
    html += '<p class="section muted">' + (S.plan ? "Nothing to copy: every part is already installed." : "Waits for the plan.") + '</p>';
    return html;
  }
  var doneN = 0;
  S.itemOrder.forEach(function (id) { var s = S.items[id].state; if (s === "done" || s === "kept") { doneN++; } });
  html += '<div class="overallcopy"><span><b>' + esc(gb(c.done)) + '</b> of <b>' + esc(gb(c.total)) + '</b> copied and checked</span>' +
    '<span class="muted"><b>' + doneN + '</b> of ' + S.itemOrder.length + ' parts verified</span></div>' +
    '<div class="bar big' + (S.steps.copy.state === "done" ? " ok" : "") + '"><i style="width:' + (c.total ? (c.done / c.total * 100).toFixed(1) : 0) + '%"></i></div>';
  html += '<div class="section cards" id="cards">';
  S.itemOrder.forEach(function (id) { html += cardHtml(S.items[id]); });
  html += '</div>';
  return html;
}
function panelSetup() {
  var html = panelHead("setup") + '<div class="section rows">';
  if (!S.subOrder.length) { html += '<p class="muted">Waits for the plan.</p>'; }
  S.subOrder.forEach(function (id) {
    var s = S.subs[id];
    var words = {waiting: "Waiting", working: "Working", done: "Done", failed: "Problem", skipped: "Skipped", dry: "Would do"};
    html += '<div class="row">' + iconHtml(s.state === "dry" ? "skipped" : s.state, "sub-" + id, "") + '<div class="body"><div class="lbl">' + esc(s.label || id) + '</div>' +
      (s.note ? '<div class="val">' + esc(s.note) + '</div>' : "") + '</div><span class="chip ' +
      (s.state === "done" ? "ok" : (s.state === "failed" ? "fail" : (s.state === "working" ? "setup" : "info"))) + '">' + esc(words[s.state] || s.state) + '</span></div>';
  });
  html += '</div>';
  if (S.space) {
    html += '<div class="callout"><b>Measured after the install:</b> SprintForge takes ' + esc(gb(S.space.footprint)) + ' (budget ' +
      esc(gb(S.space.budget)) + '). The team has ' + esc(gb(S.space.left)) + ' left of its ' + esc(gb(S.space.limit)) + '.</div>';
  }
  return html;
}
function copyBtn(text, label) {
  return '<button class="btn small" type="button" data-copy="' + esc(text) + '">' + esc(label || "Copy") + '</button>';
}
function panelOwner() {
  var html = panelHead("owner");
  var o = S.owner, st = S.steps.owner.state;
  if (!o) {
    html += '<p class="section muted">' + (st === "waiting" ? "Comes after the software is set up." : "Checking the system steps.") + '</p>';
    return html;
  }
  if (!o.pending.length) {
    html += '<div class="callout ok"><b>Nothing needs the box owner.</b> ' +
      (o.sudo_ran && o.sudo_ran.length ? "Setup ran these with the team's sudo: " + esc(o.sudo_ran.join(", ")) + "." : "Every system step was already done or is not needed.") + '</div>';
  } else {
    var all = [];
    html += '<div class="callout amber"><b>Ask ' + esc(o.owner) + ' to run these.</b> Everything this team can do is done. ' +
      (o.pending.some(function (p) { return p.blocks; }) ? "The health check and the start wait for this." : "SprintForge works without them; they are for the full setup.") + '</div>';
    o.pending.forEach(function (p) {
      all = all.concat(["# " + (p.title || p.step)]).concat(p.commands);
      html += '<div class="section"><h3>' + esc(p.title || p.step) + '</h3>' + (p.plain ? '<p style="margin:0">' + esc(p.plain) + '</p>' : "") +
        '<p class="muted small" style="margin:2px 0 0">Setup\'s note: ' + esc(p.why) + '</p>' +
        '<pre class="cmd">' + esc(p.commands.join("\n")) + '</pre></div>';
    });
    html += '<div class="answerbar">' + copyBtn(all.join("\n"), "Copy the commands") + '</div>';
    html += '<div class="section"><h3>Then, logged in as the team, run</h3><code class="cmd">' + esc(o.resume) + '</code> ' + copyBtn(o.resume, "Copy") + '</div>';
  }
  (o.notes || []).forEach(function (n) { html += '<p class="muted small">' + esc(n) + '</p>'; });
  return html;
}
function servicesHtml() {
  if (!S.serviceOrder.length) { return ""; }
  var html = '<div class="section"><h3>The four services</h3><div class="rows">';
  var map = {ready: ["ok", "done", "Ready"], failed: ["fail", "failed", "Failed"], loading: ["warn", "working", "Loading"],
    starting: ["info", "working", "Starting"], stopped: ["info", "skipped", "Stopped"], waiting: ["info", "waiting", "Waiting"]};
  S.serviceOrder.forEach(function (name) {
    var v = S.services[name], m = map[v.state] || ["info", "waiting", v.state];
    html += '<div class="row">' + iconHtml(m[1], "svc-" + name, "") + '<div class="body"><div class="lbl">' + esc(name) + '</div>' +
      (v.detail ? '<div class="val">' + esc(v.detail) + '</div>' : "") + '</div><span class="chip ' + m[0] + '">' + esc(m[2]) + '</span></div>';
  });
  return html + '</div></div>';
}
function panelHealth() {
  var html = panelHead("health") + servicesHtml();
  var st = S.steps.health;
  if (S.counts.health && S.counts.health.total) {
    html += '<p class="muted small" style="margin:12px 0 0">' + esc(countText(S.counts.health)) + '</p>';
  }
  if (!S.checkOrder.length) {
    html += '<p class="section muted">' + (st.state === "working" ? "Starting SprintForge for the checks. The first check can take a minute while the models load." :
      (st.state === "skipped" ? (st.note || "Not run in this mode.") : "Comes after the setup.")) + '</p>';
    return html;
  }
  html += '<div class="section health">';
  S.checkOrder.forEach(function (name) {
    var c = S.checks[name];
    var map = {PASS: ["ok", "done", "OK"], WARN: ["warn", "attention", "Look"], FAIL: ["fail", "failed", "Problem"], SKIP: ["skip", "skipped", "Not needed"]};
    var m = map[c.result] || ["info", "skipped", c.result];
    html += '<div class="row">' + iconHtml(m[1], "check-" + name, "") + '<div class="body"><div class="lbl">' + esc(c.title) + '</div>' +
      '<div class="val">' + esc(c.plain || "") + '</div>' + (c.reason ? '<div class="detail-line">' + esc(c.reason) + '</div>' : "") + '</div>' +
      '<span class="chip ' + m[0] + '">' + esc(m[2]) + '</span></div>';
  });
  html += '</div>';
  return html;
}
function panelLaunch() {
  var html = panelHead("launch");
  var L = S.launch, st = S.steps.launch;
  if (!L) {
    html += '<p class="section muted">' + (st.state === "skipped" ? esc(st.note || "Not started in this run.") : (st.state === "working" ? "Starting SprintForge." : "Comes last.")) + '</p>';
    return html;
  }
  var kiosk = /^http:\/\/127\.0\.0\.1:\d+\//.test(L.kiosk_url || "") ? L.kiosk_url : "";
  html += '<div class="callout ok"><b>SprintForge is running.</b> ' + (L.foreground ? "It runs in the terminal window: keep that window open, closing it stops SprintForge." :
    "Stop it when you are done with ~/sprintforge/bin/sfctl stop, so other teams get the graphics card back.") + (L.note ? " " + esc(L.note) : "") + '</div>';
  html += '<div class="links">';
  if (kiosk) {
    html += '<div class="linkrow"><div class="lbl">On this screen (the kiosk)</div><div class="url">' + esc(kiosk) + '</div>' +
      '<a class="btn primary big" href="' + esc(kiosk) + '" target="_blank" rel="noopener noreferrer">Open the exam on this screen</a></div>';
  }
  html += '<div class="linkrow"><div class="lbl">For student laptops on the room network</div><div class="url">' + esc(L.student_url) + '</div>' +
    copyBtn(L.student_url, "Copy the student link") + '<div class="muted small" style="margin-top:6px">A laptop needs the box\'s certificate once (START-HERE.txt, LAPTOP BROWSER).</div></div>';
  if (L.prof_available) {
    html += '<div class="linkrow"><div class="lbl">For the professor</div>';
    if (REPLAY) {
      html += '<div class="muted small">The professor link is shown only on the box itself, never in a replay.</div>';
    } else if (S.prof) {
      html += '<div class="url">' + esc(S.prof) + '</div>' + copyBtn(S.prof, "Copy") + ' <button class="btn small" type="button" data-act="hideprof">Hide</button>' +
        '<div class="warnnote" style="margin-top:6px">Only for the professor. Do not post it or write it down; it changes at every start.</div>';
    } else {
      html += '<button class="btn" type="button" data-act="showprof">Show professor link</button>' +
        '<div class="warnnote" style="margin-top:6px">Private: do not post it or share it with students.</div>';
    }
    html += '</div>';
  }
  html += '</div>';
  return html;
}
function panelSelftest() {
  var html = panelHead("selftest"), t = S.selftest, st = S.steps.selftest;
  if (!t) {
    html += '<p class="section muted">' + (st.state === "skipped" ? esc(st.note || "Not run in this mode.") :
      (st.state === "working" ? "Starting the self-test." : "Comes after the health check.")) + '</p>';
    return html;
  }
  var lvl = Math.max(0, Math.min(1, Number(t.level) || 0));
  html += '<div class="section"><p style="margin:0">' + (t.total ? "Checks done: <b>" + (t.done || 0) + "</b> of " + t.total : "Checks are starting") +
    '. Video frames received: <b>' + (t.frames || 0) + '</b>' + (t.fps != null ? ", " + esc(t.fps) + " per second" : "") + '.</p>' +
    '<p class="muted small" style="margin:6px 0 0">Audio level (measured, never played) <span class="meter"><i style="width:' +
    (lvl * 100).toFixed(0) + '%"></i></span></p></div><div class="section rows">';
  var map = {ok: ["ok", "done", "OK"], pass: ["ok", "done", "OK"], warn: ["warn", "attention", "Slow"],
    fail: ["fail", "failed", "Problem"], running: ["setup", "working", "Running"]};
  t.rows.forEach(function (r) {
    var m = map[r.state] || ["info", "waiting", r.state];
    html += '<div class="row">' + iconHtml(m[1], "st-" + r.name, "") + '<div class="body"><div class="lbl">' + esc(r.name) + '</div>' +
      (r.detail ? '<div class="val">' + esc(r.detail) + '</div>' : "") + '</div><span class="chip ' + m[0] + '">' + esc(m[2]) + '</span></div>';
  });
  return html + '</div>';
}
var PANELS = {check: panelCheck, plan: panelPlan, copy: panelCopy, setup: panelSetup, owner: panelOwner, health: panelHealth,
  selftest: panelSelftest, launch: panelLaunch};

/* ------------------------------------------------------------------ render */
var lastPanelKey = "", lastFocus = "";
function panelVersion(id) {
  // a cheap signature: rebuild the panel only when its data changed
  switch (id) {
    case "copy": return null;   // updated in place
    default: return JSON.stringify([id, S.steps[id], S.selected ? 1 : 0, id === "plan" ? [S.plan && S.plan.seq, S.ask && S.ask.seq, S.answer && S.answer.seq, S.sending] : 0,
      id === "check" ? [S.probe, S.probeRows] : 0, id === "setup" ? [S.subs, S.space] : 0, id === "owner" ? S.owner && S.owner.seq : 0,
      id === "health" ? [S.checkOrder.length, S.services, S.counts.health] : 0, id === "launch" ? [S.launch && S.launch.seq, S.prof] : 0,
      id === "selftest" ? S.selftest : 0, id === "setup" ? S.counts.setup : 0]);
  }
}
function renderCopyInPlace() {
  var box = $("cards");
  if (!box || box.children.length !== S.itemOrder.length) { return false; }
  S.itemOrder.forEach(function (id) {
    var it = S.items[id], card = document.getElementById("card-" + id);
    if (!card) { return; }
    var key = [it.state, it.note, it.source].join("|");
    if (card.getAttribute("data-k") !== key) {
      var tmp = document.createElement("div");
      tmp.innerHTML = cardHtml(it);
      var fresh = tmp.firstChild;
      fresh.setAttribute("data-k", key);
      card.parentNode.replaceChild(fresh, card);
      card = fresh;
    }
    var t = Number(it.total) || 0, d = Math.min(Number(it.done) || 0, t);
    if (it.state === "done" || it.state === "kept") { d = t; }
    var bar = card.querySelector(".bar > i");
    var w = (t ? d / t * 100 : (it.state === "done" ? 100 : 0)).toFixed(1) + "%";
    if (bar.style.width !== w) { bar.style.width = w; }
    var b = card.querySelector(".nums .b");
    var bt = gb(d) + " of " + gb(t);
    if (b.textContent !== bt) { b.textContent = bt; }
  });
  var c = copyTotals();
  var head = document.querySelector(".overallcopy");
  if (head) {
    var doneN = 0;
    S.itemOrder.forEach(function (id) { var s = S.items[id].state; if (s === "done" || s === "kept") { doneN++; } });
    var h = '<span><b>' + esc(gb(c.done)) + '</b> of <b>' + esc(gb(c.total)) + '</b> copied and checked</span><span class="muted"><b>' + doneN +
      '</b> of ' + S.itemOrder.length + ' parts verified</span>';
    if (head.innerHTML !== h) { head.innerHTML = h; }
    var big = head.nextSibling;
    if (big && big.firstChild) { big.firstChild.style.width = (c.total ? (c.done / c.total * 100).toFixed(1) : 0) + "%"; }
    if (big) { big.className = "bar big" + (S.steps.copy.state === "done" ? " ok" : ""); }
  }
  return true;
}
function renderHeader() {
  $("box").textContent = S.meta.box || "this box";
  $("appver").textContent = S.meta.app_version || (S.plan && S.plan.app_version) || "reading the stick";
  var extra = [];
  if (S.meta.dry_run) { extra.push("dry run, nothing changes"); }
  if (S.meta.resume) { extra.push("resuming"); }
  $("metaextra").textContent = extra.length ? "  " + String.fromCharCode(183) + "  " + extra.join(", ") : "";
  $("preview").hidden = !S.meta.preview;
  if (S.meta.preview && S.meta.preview_note) { $("previewtxt").textContent = S.meta.preview_note; }
  var pc = overallPct() + "%";
  if ($("pct").textContent !== pc) { $("pct").textContent = pc; document.title = pc + " SprintForge Setup"; }
  $("overallfill").style.width = pc;
  var bar = $("overallfill").parentNode;
  var failedEnd = S.final && (S.final.state === "stopped" || S.final.state === "failed" || S.final.state === "selftest-failed");
  bar.className = "bar big" + (S.final ? (S.final.state === "ok" || S.final.state === "dry" ? " ok" : (failedEnd ? " fail" : " gold")) : "");
  $("nowbox").hidden = !!S.final;
  var nowTxt = S.final ? S.final.title : (S.ask ? "Waiting for Install or Cancel (here or in the terminal)" : S.now);
  if ($("now").textContent !== nowTxt) { $("now").textContent = nowTxt; }
  var nb = S.ask ? '<button class="btn primary" type="button" data-act="install"' + (S.sending ? " disabled" : "") + '>Install</button>' +
    '<button class="btn" type="button" data-act="cancel"' + (S.sending ? " disabled" : "") + '>Cancel</button>' : "";
  if ($("nowbtns").innerHTML !== nb) { $("nowbtns").innerHTML = nb; }
  var focusNow = focusAuto();
  var sub = S.final ? "" : (etaText() || (S.waiting && S.waiting.step === focusNow ? waitText(S.waiting) : "") ||
    (S.counts[focusNow] ? countText(S.counts[focusNow]) : ""));
  if (!S.final && S.lastSeq && serverTime() - S.lastT >= 60) {
    sub = (sub ? sub + " " : "") + "No new output for " + Math.floor(serverTime() - S.lastT) + " s, still working on it.";
  }
  $("nowsub").textContent = sub;
  var pill = $("pill"), ptxt;
  if (REPLAY) { pill.className = "pill gone"; ptxt = "Replay, this page does not update"; }
  else if (S.ended || S.conn === "gone") { pill.className = "pill gone"; ptxt = "Setup has closed; this page no longer updates"; }
  else if (S.conn === "live") { pill.className = "pill live"; ptxt = "Live"; }
  else if (S.conn === "poll") { pill.className = "pill live"; ptxt = "Live (polling)"; }
  else { pill.className = "pill wait"; ptxt = S.lastSeq ? "Reconnecting" : "Connecting"; }
  if ($("pilltxt").textContent !== ptxt) { $("pilltxt").textContent = ptxt; }
}
function renderFinal() {
  var f = S.final, box = $("final");
  if (!f) { box.hidden = true; return; }
  box.hidden = false;
  var cls = "final " + (f.state === "dry" ? "ok" : f.state);
  if (box.className !== cls) { box.className = cls; }
  $("finaltitle").textContent = f.title || "";
  $("finalreason").textContent = f.reason || "";
  $("finalreport").textContent = f.report ? "Report: " + f.report : "";
  $("finaleject").textContent = f.eject || "";
  var acts = "";
  var focus = focusStep();
  if (S.owner && S.owner.pending && S.owner.pending.length && focus !== "owner") { acts += '<button class="btn" type="button" data-act="goowner">Show the steps for ' + esc(S.owner.owner) + '</button>'; }
  if (S.launch && focus !== "launch") { acts += '<button class="btn" type="button" data-act="golaunch">Show the links</button>'; }
  if (S.linger && !S.ended) { acts += '<button class="btn" type="button" data-act="close">Close the setup page</button>'; }
  if ($("finalactions").innerHTML !== acts) { $("finalactions").innerHTML = acts; }
}
function renderLog() {
  if (!S.logDirty) { return; }
  S.logDirty = false;
  $("logcount").textContent = S.log.length ? "  the last " + S.log.length + " lines of the terminal" : "";
  var pre = $("log");
  if (pre.hidden) { return; }
  var atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
  pre.textContent = S.log.join("\n");
  if (atBottom) { pre.scrollTop = pre.scrollHeight; }
}
var pending = false;
function render(force) {
  if (!force) { if (pending) { return; } pending = true; requestAnimationFrame(function () { pending = false; render(true); }); return; }
  var focus = focusStep();
  renderHeader();
  renderSteps(focus);
  renderFinal();
  var det = $("detail");
  if (focus === "copy" && lastFocus === "copy" && renderCopyInPlace()) {
    // in place
  } else {
    var key = panelVersion(focus);
    if (focus !== lastFocus || key === null || key !== lastPanelKey) {
      var y = window.scrollY;
      det.innerHTML = PANELS[focus]();
      if (focus === "copy") { S.itemOrder.forEach(function (id) { var c = document.getElementById("card-" + id); if (c) { c.setAttribute("data-k", [S.items[id].state, S.items[id].note, S.items[id].source].join("|")); } }); }
      if (focus === lastFocus) { window.scrollTo(0, y); }
      lastPanelKey = key; lastFocus = focus;
    }
  }
  renderLog();
}

/* ------------------------------------------------------------------ actions */
function post(path, body) {
  return fetch(api(path), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {}),
    cache: "no-store", credentials: "omit"}).then(function (r) { return r.json().catch(function () { return {}; }); });
}
function copyText(text, btn) {
  function done(ok) { if (btn) { var old = btn.textContent; btn.textContent = ok ? "Copied" : "Select and copy it"; setTimeout(function () { btn.textContent = old; }, 1600); } }
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallback()); });
  } else { done(fallback()); }
  function fallback() {
    try {
      var ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      var ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (e) { return false; }
  }
}
document.addEventListener("click", function (e) {
  var t = e.target.closest ? e.target.closest("[data-act],[data-copy]") : null;
  if (!t) { return; }
  var copy = t.getAttribute("data-copy");
  if (copy != null) { copyText(copy, t); return; }
  var act = t.getAttribute("data-act");
  if (REPLAY && (act === "install" || act === "cancel" || act === "close" || act === "showprof")) { return; }
  if (act === "install" || act === "cancel") {
    S.sending = true; render(true);
    post("/answer", {approve: act === "install"}).then(function () { render(); }, function () { S.sending = false; render(); });
  } else if (act === "follow") { S.selected = null; render(true); }
  else if (act === "goowner") { S.selected = "owner"; render(true); }
  else if (act === "golaunch") { S.selected = "launch"; render(true); }
  else if (act === "close") { post("/close", {}); }
  else if (act === "showprof") {
    fetch(api("/prof"), {cache: "no-store", credentials: "omit"}).then(function (r) { return r.json(); }).then(function (j) {
      S.prof = j && j.ok ? j.url : "The professor link is in the terminal window.";
      render(true);
    }, function () { S.prof = "The professor link is in the terminal window."; render(true); });
  } else if (act === "hideprof") { S.prof = null; render(true); }
});
$("logtoggle").addEventListener("click", function () {
  var pre = $("log"), open = pre.hidden;
  pre.hidden = !open;
  this.textContent = open ? "Hide details" : "Show details";
  this.setAttribute("aria-expanded", open ? "true" : "false");
  S.logDirty = true; renderLog();
  if (open) { pre.scrollTop = pre.scrollHeight; }
});

/* ------------------------------------------------------------------ connection: SSE, polling fallback */
function tick(now) { if (typeof now === "number") { S.serverNow = now; S.clientAt = performance.now() / 1000; } }
var es = null, failures = 0, polling = false;
function connect() {
  if (!window.EventSource || FORCE_POLL) { startPolling(); return; }
  es = new EventSource(api("/events"));
  es.onopen = function () { failures = 0; S.conn = "live"; render(); };
  es.onmessage = function (m) {
    try { var ev = JSON.parse(m.data); apply(ev); } catch (e) { return; }
    render();
  };
  es.addEventListener("tick", function (m) { try { tick(JSON.parse(m.data).now); } catch (e) { /* ignore */ } render(); });
  es.addEventListener("end", function () { S.ended = true; S.conn = "gone"; es.close(); render(true); });
  es.onerror = function () {
    failures++;
    if (S.final) { S.conn = "gone"; S.ended = true; es.close(); render(true); return; }
    S.conn = "wait";
    if (failures >= 4 && S.lastSeq === 0) { es.close(); startPolling(); }
    render();
  };
}
function startPolling() {
  if (polling) { return; }
  polling = true;
  var misses = 0;
  (function poll() {
    fetch(api("/state?since=" + S.lastSeq), {cache: "no-store", credentials: "omit"}).then(function (r) {
      if (!r.ok) { throw new Error("status " + r.status); }
      return r.json();
    }).then(function (j) {
      misses = 0; S.conn = "poll"; tick(j.now);
      (j.events || []).forEach(apply);
      render();
      if (!S.ended) { setTimeout(poll, 1000); }
    }, function () {
      misses++;
      S.conn = S.final ? "gone" : "wait";
      if (S.final && misses > 2) { S.ended = true; render(); return; }
      render();
      setTimeout(poll, 2000);
    });
  })();
}
function replay() {
  /* draw the end state of the recorded run: meta first, then every event in order; nothing to connect to */
  var m = REPLAY.meta || {};
  Object.keys(m).forEach(function (k) { S.meta[k] = m[k]; });
  var evs = REPLAY.events || [];
  evs.forEach(apply);
  if (evs.length) { S.serverNow = Number(evs[evs.length - 1].t) || 0; }
  S.ended = true;
  S.conn = "gone";
  var b = $("replay");
  b.textContent = "Replay of the setup page from " + (REPLAY.host || S.meta.box || "the box") + ", " +
    (REPLAY.utc || "time unknown") + (REPLAY.note ? ". " + REPLAY.note : "");
  b.hidden = false;
  render(true);
}
buildSteps();
render(true);
if (REPLAY) { replay(); } else { connect(); }
setInterval(function () { render(); }, 1000);
})();
</script>
</body>
</html>
"""


def render(key, nonce):
    """The page with this run's key and a fresh nonce (the key and nonce are URL-safe base64)."""
    return PAGE.replace("__SF_NONCE__", nonce).replace("__SF_KEY__", key)


def _script_json(obj):
    """JSON that is safe inside a <script> element: no <, > or & can end it or open a comment."""
    text = json.dumps(obj, ensure_ascii=True, sort_keys=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


REPLAY_NONCE = "sf-replay"


def render_replay(events, meta=None, host=None, utc=None, note=None):
    """The same page as a self-contained file: the events (already scrubbed by the caller) are embedded,
    so it opens from a folder with no server, no key and no network, and shows the run's final state."""
    data = {"events": list(events or []), "meta": dict(meta or {}), "host": host, "utc": utc, "note": note}
    page = PAGE.replace("__SF_KEY__", "").replace("<title>SprintForge Setup</title>",
                                                  "<title>SprintForge Setup (replay)</title>")
    inject = '<script nonce="__SF_NONCE__">window.__SF_REPLAY__ = %s;</script>\n' % _script_json(data)
    marker = '<script nonce="__SF_NONCE__">\n(function () {'
    page = page.replace(marker, inject + marker, 1)
    return page.replace("__SF_NONCE__", REPLAY_NONCE)
