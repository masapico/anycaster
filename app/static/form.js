// 頼む側: ファイル → 変換 → 設定 → 送信
import { $, bar, btn, el, size, svg, unreadable, upload } from "./api.js";
import { about } from "./help.js";
import * as pages from "./pages.js";
import * as peek from "./peek.js";

const CHEV = '<svg class="dads-select__chevron" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17L3 8L4 7L12 15L20 7L21 8L12 17Z" fill="currentcolor"/></svg>';
const DISC = '<svg class="dads-disclosure__icon" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="11" fill="currentcolor"/><circle class="dads-disclosure__icon-circle" cx="12" cy="12" r="8" fill="currentcolor"/><path class="dads-disclosure__icon-triangle" d="M17 10H7L12 15L17 10Z" fill="Canvas"/></svg>';
const SHOWN = 100;              // 一覧に出す件数。フォルダごと入れると1万件になることがある

let tools = [], limits = {}, onsent = () => {};
let picked = [];                // File の並び。どの変換でも共通
let cur = null;                 // 選んでいる変換
let sending = null;             // {percent, abort}
const vals = {};                // 変換ごとの設定
const sent = new Map();         // 受付番号 → 送ったときの {tool, opts, files}。やり直し用で、このページを開いている間だけ持つ

const ext = name => (/\.[^.]+$/.exec(name.toLowerCase()) || [""])[0];
const fits = (tool, f) => ext(f.name) === ".zip" || tool.accept.includes(ext(f.name));
const count = tool => picked.filter(f => fits(tool, f)).length;
const byName = (a, b) => (a.webkitRelativePath || a.name).localeCompare(b.webkitRelativePath || b.name, "ja", { numeric: true });

/* ---- 設定の記憶。ファイル名と自由に書く欄は、共用のPCに残さないよう保存しない ---- */
const storeKey = t => "anycaster:opts:" + t.id;
const defaults = t => Object.fromEntries(t.fields.map(f => [f.name, structuredClone(f.default)]));
function restore(t) {
  const v = defaults(t);
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(storeKey(t))) || {}; } catch { /* 読めなければ初期値 */ }
  for (const f of t.fields) {
    const x = saved[f.name], known = y => f.options.some(o => o.value === y);
    if (f.type === "bool" ? typeof x === "boolean" : f.type === "select" ? known(x) : f.type === "checks" && Array.isArray(x) && x.every(known)) v[f.name] = x;
  }
  return v;
}
function remember(t) {
  try { localStorage.setItem(storeKey(t), JSON.stringify(Object.fromEntries(t.fields.filter(f => !["text", "pages"].includes(f.type)).map(f => [f.name, vals[t.id][f.name]])))); } catch { /* 保存できなくても使える */ }
}
const visible = (f, v) => !f.when || [f.when].flat().some(w => Object.entries(w).every(([k, want]) => [v[k]].flat().some(x => want.includes(x))));
const pageField = t => t?.fields.find(f => f.type === "pages");
const shownOpts = (t, v) => Object.fromEntries(t.fields.filter(f => visible(f, v)).map(f => [f.name, v[f.name]]));
const usedFiles = t => picked.filter(f => fits(t, f));

/* ---- 自由に書く欄の確かめ。規則はサーバー(app/core.py の CHECKS)から受け取る。tidy と problem はサーバーと同じ働きにする ---- */
const tidy = s => s.normalize("NFKC").replace(/[~〜ー−‐‑‒–—―]/g, "-").replaceAll("、", ",").replace(/\s*([-,])\s*/g, "$1").trim();
function problem(f, v) {
  const s = tidy(v[f.name]), c = f.check;
  if (!s) return f.required && visible({ when: f.required }, v) ? "空欄にはできません。" + c.message : c.empty ? "" : c.message;
  const ok = new RegExp(`^(?:${c.pattern})$`).test(s) && [...s.matchAll(/([0-9]+)-([0-9]+)/g)].every(m => BigInt(m[1]) <= BigInt(m[2]));
  return ok ? "" : c.message;
}
const marks = new Map();        // 欄の名前 → {mark, input}。いま出ている設定欄の分だけ
const told = new Set();         // 記録を頼んだもの。同じ間違いを何度も送らない
function tell(body) {
  const key = JSON.stringify(body);
  if (told.has(key)) return;
  told.add(key);
  fetch("api/blocked", { method: "POST", headers: { "Content-Type": "application/json" }, body: key, keepalive: true }).catch(() => { /* 記録できなくても使える */ });
}
/** 送る前の確かめ。間違いがあれば全部に理由を出し、最初の欄へ移動して false を返す */
function passes() {
  const t = cur, v = vals[t.id], bad = t.fields.filter(f => f.check && visible(f, v) && problem(f, v));
  bad.forEach(f => marks.get(f.name).mark(problem(f, v), true));
  if (bad.length) marks.get(bad[0].name).input.focus();
  return !bad.length;
}
// ボタンを押している途中で理由を出すと、位置がずれて押したことにならない。離すまで待つ
let pressing = false, later = [];
addEventListener("pointerdown", () => { pressing = true; }, true);
for (const type of ["pointerup", "pointercancel", "dragend"]) addEventListener(type, () => setTimeout(() => {
  pressing = false;
  later.splice(0).forEach(fn => fn());
}), true);
const settled = fn => pressing ? later.push(fn) : fn();

/* ---- 1. ファイル ---- */
function add(list, note = "") {
  const all = [...list].sort(byName), good = all.filter(f => ext(f.name) === ".zip" || tools.some(t => fits(t, f)));
  picked = [...picked, ...good];
  const usable = tools.filter(t => !t.unavailable && count(t));
  if (picked.length && (!cur || !count(cur))) choose(usable.length === 1 ? usable[0] : null);
  render(all.length > good.length ? `扱えない形式の${all.length - good.length}件は加えていません。` : "", "", note);
}

function change(fn, key) {      // 並べ替えや削除のあとも、キーボードの位置を保つ
  fn();
  render();
  const keys = [key, key?.replace(/^(up|down)/, m => m === "up" ? "down" : "up"), key?.replace(/\d+$/, n => Math.max(n - 1, 0))];
  const next = keys.map(k => k && document.querySelector(`#files [data-key="${k}"]:not(:disabled)`)).find(Boolean);
  (next || $("#files button")).focus();
}
const swap = (i, j) => { [picked[i], picked[j]] = [picked[j], picked[i]]; };

function renderFiles(msg) {
  const busy = !!sending;
  const pick = el("input", { type: "file", multiple: true, hidden: true, onchange(e) { add(e.target.files); } });
  const dir = el("input", { type: "file", hidden: true, onchange(e) { add(e.target.files); } });
  dir.webkitdirectory = true;
  const drop = el("div", {
    className: "dads-file-upload__drop-area",
    ondragover(e) { e.preventDefault(); drop.dataset.dragover = "true"; },
    ondragleave() { delete drop.dataset.dragover; },
    ondrop(e) { e.preventDefault(); delete drop.dataset.dragover; if (!busy) add(e.dataTransfer.files); },
  }, el("div", { className: "dads-file-upload__button-area" },
    el("div", { className: "pickers" },
      btn("ファイルを選択", "outline", "md", () => pick.click(), { disabled: busy, key: "pick" }),
      btn("フォルダを選択", "outline", "md", () => dir.click(), { disabled: busy })),
    el("span", {}, "または、ここにドラッグ&ドロップ。ZIPにまとめたものも使えます。")), pick, dir);

  const total = picked.reduce((a, f) => a + f.size, 0);
  const list = !picked.length ? null : el("div", { className: "picked" },
    el("div", { className: "picked__top" },
      el("span", {}, el("b", {}, `${picked.length}件`), `(${size(total)})`),
      el("span", { className: "picked__acts" },
        picked.length > 1 ? btn("名前の順に並べる", "text", "xs", () => change(() => picked.sort(byName), "sort"), { disabled: busy, key: "sort" }) : null,
        btn("すべて外す", "text", "xs", () => change(() => { picked = []; }, "pick"), { disabled: busy }))),
    el("ol", { className: "picked__list" }, ...picked.slice(0, SHOWN).map((f, i) => {
      const off = cur && !fits(cur, f);
      return el("li", off ? { className: "off" } : {},
        el("span", { className: "picked__name" }, f.name, el("small", {}, ` ${size(f.size)}${off ? " この変換では使いません" : ""}`)),
        peek.can(f) ? btn(peek.opened(f) ? "閉じる" : "中身を見る", "text", "xs", () => change(() => peek.toggle(f), "peek" + i), { disabled: busy, aria: `${f.name}の中身を${peek.opened(f) ? "閉じる" : "見る"}`, key: "peek" + i, expanded: peek.opened(f) }) : null,
        picked.length > 1 ? btn("↑", "text", "xs", () => change(() => swap(i, i - 1), "up" + (i - 1)), { disabled: busy || !i, aria: `${f.name}を前へ`, key: "up" + i }) : null,
        picked.length > 1 ? btn("↓", "text", "xs", () => change(() => swap(i, i + 1), "down" + (i + 1)), { disabled: busy || i === picked.length - 1, aria: `${f.name}を後ろへ`, key: "down" + i }) : null,
        btn("外す", "text", "xs", () => change(() => picked.splice(i, 1), "del" + i), { disabled: busy, aria: `${f.name}を外す`, key: "del" + i }));
    })),
    picked.length > SHOWN ? el("p", { className: "note" }, `ほか${picked.length - SHOWN}件`) : null, peek.root);
  $("#files").replaceChildren(el("div", { className: "dads-file-upload" }, drop), ...(list ? [list] : []),
    ...(msg ? [el("p", { className: "err", role: "alert" }, msg)] : []));
}

/* ---- 2. 変換 ---- */
function choose(t) {
  cur = t;
  if (t) vals[t.id] ??= restore(t);
}
function card(t) {
  const n = count(t), why = t.unavailable || (picked.length && !n ? "入れたファイルの形式には使えません" : "");
  const part = !why && picked.length && n < picked.length ? `${picked.length}件のうち${n}件に使えます` : "";
  const kinds = t.accept.map(x => x.slice(1)), id = "d_" + t.id;
  return el("label", { className: "card" + (why ? " card--off" : "") },
    el("input", { type: "radio", name: "tool", value: t.id, checked: t === cur, disabled: !!why || !!sending, "aria-describedby": id, onchange() { choose(t); render(); document.querySelector(`#tools input[value="${t.id}"]`).focus(); } }),
    el("span", { className: "card__body" }, el("b", {}, t.name),
      el("span", { className: "card__sum", id }, why || part || t.summary, el("small", {}, kinds.slice(0, 6).join("、") + (kinds.length > 6 ? " など" : "")))));
}
function renderTools(note) {
  const box = (title, list) => list.length ? el("fieldset", { className: "group" }, el("legend", {}, title), el("div", { className: "cards" }, ...list.map(card))) : null;
  let out;
  if (picked.length) {
    const can = tools.filter(t => !t.unavailable && count(t)), rest = tools.filter(t => !can.includes(t));
    out = [box("入れたファイルに使える変換", can), rest.length ? el("details", { className: "dads-disclosure", open: !can.length }, el("summary", { className: "dads-disclosure__summary" }, svg(DISC), `入れたファイルには使えない変換 ${rest.length}件`), box("使えない変換", rest)) : null];
  } else {
    out = [...new Set(tools.map(t => t.group))].map(g => box(g, tools.filter(t => t.group === g)));
  }
  $("#tools").replaceChildren(...(note ? [el("p", { className: "carried", role: "status" }, note)] : []), ...out.filter(Boolean));
}

/* ---- 3. 設定 ---- */
const check = (label, checked, onchange, help) => el("label", { className: "dads-checkbox", "data-size": "sm" },
  el("span", { className: "dads-checkbox__checkbox" }, el("input", { className: "dads-checkbox__input", type: "checkbox", checked, onchange, "aria-describedby": help })),
  el("span", { className: "dads-checkbox__label" }, label));

function input(f, v, changed) {
  const id = "f_" + f.name, help = f.help ? "h_" + f.name : null;
  const note = help ? el("p", { className: "dads-form-control-label__support-text", id: help }, f.help) : null;
  if (f.type === "bool") return el("div", { className: "bool" }, check(f.label, v[f.name], e => { v[f.name] = e.target.checked; changed(); }, help), note);
  if (f.type === "checks") {
    const boxes = f.options.map(o => check(o.label, v[f.name].includes(o.value), e => {
      v[f.name] = e.target.checked ? [...v[f.name], o.value] : v[f.name].filter(x => x !== o.value);
      changed();
    }));
    return el("fieldset", { className: "dads-form-control-label", "data-size": "md" },
      el("legend", { className: "dads-form-control-label__legend" }, el("span", { className: "dads-form-control-label__label" }, f.label)), note,
      el("div", { className: "dads-form-control-label__field checks" }, ...boxes), about(f.topic));
  }
  if (f.type === "pages") return pages.editor(v, () => renderGo());
  let c, caution = null;
  if (f.type === "select") {
    const warn = () => { caution.textContent = f.notes[v[f.name]] || ""; caution.hidden = !caution.textContent; };
    const s = el("select", { id, className: "dads-select__select", "data-size": "md", "aria-describedby": help, onchange(e) { v[f.name] = e.target.value; warn(); changed(); } }, ...f.options.map(o => el("option", { value: o.value }, o.label)));
    s.value = v[f.name];
    caution = el("p", { className: "caution", role: "status" });
    warn();
    c = el("span", { className: "dads-select" }, el("span", { className: "dads-select__control" }, s, svg(CHEV)));
  } else {
    let i;
    if (f.check) {
      caution = el("p", { className: "err", id: "e_" + f.name, role: "alert", hidden: true });
      const mark = (why, report) => {
        caution.textContent = why;
        caution.hidden = !why;
        why ? i.setAttribute("aria-invalid", "true") : i.removeAttribute("aria-invalid");
        if (why && report) tell({ tool: cur.id, field: f.name, value: v[f.name] });
      };
      marks.set(f.name, { mark, get input() { return i; } });
    }
    const leave = () => settled(() => { if (i.isConnected && v[f.name].trim()) marks.get(f.name).mark(problem(f, v), true); });
    const typed = () => { if (f.check && !caution.hidden) marks.get(f.name).mark(problem(f, v)); };      // 入力の途中では、直ったかどうかだけを見る
    i = el("input", { id, className: "dads-input-text__input", "data-size": "md", type: "text", value: v[f.name], maxLength: 200, autocomplete: "off", "aria-describedby": [help, f.check && "e_" + f.name].filter(Boolean).join(" ") || null, onblur: f.check ? leave : null, oninput(e) { v[f.name] = e.target.value; typed(); renderTrial(); } });
    c = el("span", { className: "dads-input-text" }, i);
  }
  return el("div", { className: "dads-form-control-label", "data-size": "md" }, el("label", { className: "dads-form-control-label__label", htmlFor: id }, f.label), note, el("div", { className: "dads-form-control-label__field" }, c), caution, about(f.topic));
}

let drawnFor = null;            // 設定欄は、変換を替えたときだけ作り直す(入力中の位置を失わないため)
function renderOpts(force) {
  $("#step3").hidden = !cur;
  if (cur === drawnFor && !force) return;
  drawnFor = cur;
  marks.clear();
  if (!cur) return;
  const t = cur, v = vals[t.id], rows = [];
  const show = () => { rows.forEach(([f, e]) => { e.hidden = !visible(f, v); }); if (more) more.hidden = rows.every(([f, e]) => !f.advanced || e.hidden); };
  const changed = () => { remember(t); show(); renderTrial(); if (pageField(t)) renderGo(); };
  const make = f => { const e = input(f, v, changed); rows.push([f, e]); return e; };
  const plain = t.fields.filter(f => !f.advanced).map(make), deep = t.fields.filter(f => f.advanced).map(make);
  const more = deep.length ? el("details", { className: "dads-disclosure" }, el("summary", { className: "dads-disclosure__summary" }, svg(DISC), "詳しい設定"), el("div", { className: "fields" }, ...deep)) : null;
  show();
  $("#opts").replaceChildren(el("div", { className: "opts__top" }, el("h3", { className: "dads-u-std-18B-160" }, t.name),
    btn("初期値に戻す", "text", "xs", () => {
      vals[t.id] = defaults(t);
      if (pageField(t)) pages.reset(vals[t.id]);
      try { localStorage.removeItem(storeKey(t)); } catch { /* 保存していないだけ */ }
      renderOpts(true);
      renderTrial();
      $("#opts button").focus();
    })), el("p", { className: "note" }, t.summary), ...[about(t.topic)].filter(Boolean), el("div", { className: "fields" }, ...plain), ...(more ? [more] : []));
}

/* ---- 控えから戻ってくる: やり直しと、結果の再利用 ---- */
export const canAgain = id => sent.has(id);
export const forget = id => sent.delete(id);
export const usable = names => names.some(name => tools.some(t => !t.unavailable && fits(t, { name })));

/** 選んでいるファイルを入れ替えてよいか。送信中は入れ替えられない */
export function ready() {
  if (sending) throw Error("送信が終わってから、もう一度押してください。");
  return !picked.length || confirm(`いま選んでいるファイル(${picked.length}件)と入れ替えます。よろしいですか?`);
}
function show(id) {
  const h = $(id);
  h.focus({ preventScroll: true });
  h.scrollIntoView({ block: "start" });
}
export function again(id) {
  const s = sent.get(id);
  if (!s || !ready()) return;
  picked = [...s.files];
  cur = s.tool;
  vals[cur.id] = structuredClone(s.opts);
  if (pageField(cur)) pages.resume(vals[cur.id], usedFiles(cur));
  drawnFor = null;
  render();
  show("#h_opts");
}
export function useFiles(files, note) {
  if (sending) throw Error("送信が終わってから、もう一度押してください。");
  picked = [];
  cur = null;
  add(files, note);
  show("#h_tools");
}

/* 文字が失われた変換を、同じファイルと設定のまま UTF-8 で作り直す */
const codecField = t => t.fields.find(f => f.options.some(o => o.value === "utf-8-sig"));
export const canRemake = id => sent.has(id) && !!codecField(sent.get(id).tool);
export async function remake(id) {
  if (sending) throw Error("送信が終わってから、もう一度押してください。");
  const { tool, opts, files } = sent.get(id);
  // BOMはExcelのために付ける。スクリプトなどでは動かなくなるので付けない
  const bom = tool.id !== "encoding" || files.every(f => [".csv", ".tsv"].includes(ext(f.name)));
  const { job, msg } = await post(tool, { ...structuredClone(opts), [codecField(tool).name]: bom ? "utf-8-sig" : "utf-8" }, files);
  render();
  if (msg) throw Error(msg);
  onsent(!!job);
}

/* ---- 送信 ---- */
const renderTrial = () => cur ? peek.trial(cur, shownOpts(cur, vals[cur.id]), usedFiles(cur), !!sending) : peek.trial(null, {}, [], false);
function renderGo(msg = "") {
  if (sending) {
    const p = sending.percent;
    $("#go").replaceChildren(bar(p, "送信の進み具合"), el("p", {}, p < 100 ? `送信中 ${p}%` : "サーバーが受け付けています"), btn("送信をやめる", "outline", "md", () => sending.abort()));
    return;
  }
  const total = picked.reduce((a, f) => a + f.size, 0);
  const over = total > limits.mb * 1048576 ? `合計${size(total)}あります。1回に出せるのは${limits.mb}MBまでです。` : picked.length > limits.files ? `${picked.length}件あります。1回に出せるのは${limits.files}件までです。` : "";
  if (over) tell({ ...(cur && { tool: cur.id }), limit: total > limits.mb * 1048576 ? "容量" : "件数", count: picked.length, kb: Math.ceil(total / 1024) });
  const order = pageField(cur);
  const need = !picked.length ? "ファイルを指定すると変換できます。" : !cur ? "変換を選んでください。" : order && visible(order, vals[cur.id]) ? pages.need(vals[cur.id]) : "";
  $("#go").replaceChildren(btn("変換する", "solid-fill", "lg", send, { disabled: !!need || !!over }), ...(need && !msg ? [el("p", { className: "note" }, need)] : []),
    ...(over || msg ? [el("p", { className: "err", role: "alert" }, over || msg)] : []));
}

/** 送って {job, msg} を返す。中止したときは両方とも空 */
async function post(t, opts, files) {
  const d = new FormData();
  d.append("tool", t.id);
  d.append("options", JSON.stringify(shownOpts(t, opts)));
  files.forEach(f => d.append("files", f, f.name));
  const up = upload("api/jobs", d, p => { if (sending && sending.percent !== p) { sending.percent = p; $("#go p").textContent = p < 100 ? `送信中 ${p}%` : "サーバーが受け付けています"; const b = $("#go [role=progressbar]"); b.setAttribute("aria-valuenow", p); b.firstChild.style.setProperty("--value", p); } });
  sending = { percent: 0, abort: up.abort };
  render();
  let msg = "", job = null;
  try {
    job = await up.promise;
    if (job) sent.set(job.id, { tool: t, opts, files });
  } catch (e) {
    const bad = e.status ? null : await unreadable(files);      // ファイルが読めないときも、通信の失敗と同じに見える
    msg = bad ? `「${bad.name}」を読めません。選んだ後に移動または変更されています。一覧から外して、選び直してください。` : e.message;
  }
  sending = null;
  return { job, msg };
}

async function send() {
  if (!passes()) return;
  const files = usedFiles(cur), { job, msg } = await post(cur, structuredClone(vals[cur.id]), files);
  if (job) picked = picked.filter(f => !files.includes(f));
  if (picked.length && !count(cur)) choose(null);
  render("", msg);
  onsent(!!job);
}

function render(fileMsg = "", sendMsg = "", note = "") {
  peek.sync(picked);
  renderFiles(fileMsg);
  renderTools(note);
  if (pageField(cur)) pages.sync(usedFiles(cur));
  renderOpts();
  renderTrial();
  renderGo(sendMsg);
}

export function start(data, sent) {
  tools = data.tools;
  limits = data.limits;
  onsent = sent;
  peek.start(limits, passes, f => change(() => {}, "peek" + picked.indexOf(f)));
  render();
}
