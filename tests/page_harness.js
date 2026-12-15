// Runs dashboard/index.html's script in Node with a minimal fake DOM, feeds it
// API responses from a fixture file, clicks each range button, and prints what
// the page drew as JSON. Used by test_dashboard_page.py; needs Node 18+ only.
//
//   node page_harness.js <index.html> <fixture.json>
//
// fixture: {"current": {...}, "history": {"1": {...}, "6": {...}, ...},
//           "extra_current": [{...}, ...]}
"use strict";
const fs = require("fs");
const vm = require("vm");

const [htmlPath, fixturePath] = process.argv.slice(2);
const html = fs.readFileSync(htmlPath, "utf8");
const fx = JSON.parse(fs.readFileSync(fixturePath, "utf8"));
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

class El {
  constructor(tag, attrs = {}) {
    this.tag = tag; this.attrs = { ...attrs }; this.children = []; this.listeners = {};
    this.style = {}; this.innerHTML = ""; this.textContent = ""; this.className = "";
    this.dataset = {}; this.offsetWidth = 100;
    const cls = new Set();
    this.classList = {
      toggle: (c, on) => { (on === undefined ? !cls.has(c) : on) ? cls.add(c) : cls.delete(c); },
      contains: (c) => cls.has(c),
      add: (c) => cls.add(c), remove: (c) => cls.delete(c),
    };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = c; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  querySelector() { return new El("stub"); }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 600, height: 190 }; }
}

const byId = {};
const el = (sel) => (byId[sel] ||= new El("div"));
const buttons = [1, 6, 24, 168].map((h) => { const b = new El("button"); b.dataset.h = String(h); return b; });

const document = {
  documentElement: new El("html"),
  querySelector: (s) => el(s),
  querySelectorAll: (s) => (s === ".ranges button" ? buttons : []),
  createElement: (t) => new El(t),
  createElementNS: (ns, t) => new El(t),
};
const requests = [];
const fetch = async (url) => {
  requests.push(url);
  let body;
  if (url.startsWith("/api/current")) body = fx.current;
  else {
    const h = new URL(url, "http://x").searchParams.get("hours");
    body = fx.history[h];
    if (!body) return { ok: false, statusText: "no fixture for hours=" + h, json: async () => ({}) };
  }
  return { ok: true, statusText: "OK", json: async () => JSON.parse(JSON.stringify(body)) };
};
const ctx = vm.createContext({
  document, fetch, console, URL,
  window: { matchMedia: () => ({ addEventListener() {} }), innerWidth: 1200 },
  getComputedStyle: () => ({ getPropertyValue: () => "#123456" }),
  setInterval: () => 0,
});

const settle = () => new Promise((r) => setTimeout(r, 0));

function charts() {
  return el("#charts").children.map((box) => {
    const svg = box.children[0];
    const title = (box.innerHTML.match(/<h3>(.*?)(<span|<\/h3>)/) || [])[1];
    const paths = [...svg.innerHTML.matchAll(/<path class="line"[^>]* d="([^"]*)"/g)].map((m) => m[1]);
    const refs = [...svg.innerHTML.matchAll(/<line class="ref (\w+)"[^>]* y1="([^"]*)"[^>]*><title>([^<]*)<\/title>/g)]
      .map((m) => ({ kind: m[1], y: Number(m[2]), label: m[3] }));
    return { title, empty: /No data in this range/.test(svg.innerHTML), paths, refs };
  });
}

(async () => {
  vm.runInContext(script, ctx, { filename: "index.html" });
  await settle(); await settle();
  const out = { errors: [], ranges: {}, status: [] };
  for (const b of buttons) {
    el("#err").textContent = "";
    b.listeners.click.forEach((fn) => fn());
    await settle(); await settle();
    if (el("#err").textContent) out.errors.push(el("#err").textContent);
    out.ranges[b.dataset.h] = { bucket: el("#bucket").textContent, charts: charts() };
  }
  for (const c of [fx.current, ...(fx.extra_current || [])]) {
    ctx.__c = c;
    vm.runInContext("renderCurrent(__c)", ctx);
    out.status.push({
      text: el("#status").textContent,
      stale: el("#status").classList.contains("stale"),
      alerts: el("#alerts").innerHTML,
      tiles: el("#tiles").innerHTML,
      cards: el("#cards").innerHTML,
    });
  }
  out.requests = requests;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e.stack || e); process.exit(1); });
