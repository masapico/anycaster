// 変換する前に確かめる: 選んだファイルの中身と、今の設定で書き出したCSVの冒頭
import { api, bar, btn, el, unreadable, upload } from "./api.js";

const HEAD = 256 * 1024;        // CSVは冒頭だけを送る。Excelは全体がないと開けない
const KINDS = /\.(xlsx|xlsm|xls|csv|tsv)$/i;
let mb = 0, passes = () => true, onclose = () => {};

export function start(limits, check, close) {
  mb = limits.mb;
  passes = check;
  onclose = close;
}

/* ---- サーバーに頼む ---- */
const erase = id => api("api/jobs/" + id, { method: "DELETE" }).catch(() => { /* 期限が来れば消える */ });

/** 1件を送り、結果の受付を返す。サーバーからはすぐ消す。やめたときは null */
function ask(fields, file, body, step) {
  let on = true, up = null;
  const run = async () => {
    if (body.size > mb * 1048576) throw Error(`1回に送れるのは${mb}MBまでです。`);
    const d = new FormData();
    Object.entries(fields).forEach(([k, v]) => d.append(k, v));
    d.append("files", body, file.name);
    up = upload("api/jobs", d, p => on && step(p, p < 100 ? "送信中" : "サーバーが受け付けています"));
    let job = null;
    try {
      job = await up.promise;
      while (on && job && ["waiting", "running"].includes(job.state)) {
        step(100, job.state === "waiting" ? "順番を待っています" : "読み込んでいます");
        await new Promise(r => setTimeout(r, 300));
        if (on) job = await api("api/jobs/" + job.id);
      }
    } catch (e) {
      if (!e.status && await unreadable([file])) throw Error(`「${file.name}」を読めません。選んだ後に移動または変更されています。一覧から外して、選び直してください。`);
      throw e;
    } finally {
      if (job) erase(job.id);
    }
    if (!on || !job) return null;
    if (job.state !== "done") throw Object.assign(Error(job.error || "表示できませんでした。"), { why: job.warnings });
    return job;
  };
  return { promise: run(), stop() { on = false; up?.abort(); } };
}

/** 中を作り直しても、キーボードの位置を保つ */
function redraw(root, ...nodes) {
  const a = document.activeElement, had = root.contains(a), key = had && a.dataset.key;
  root.replaceChildren(...nodes.flat().filter(Boolean));
  if (had) (root.querySelector(`[data-key="${key}"]:not(:disabled)`) || root.querySelector("button:not(:disabled)"))?.focus();
}
const waiting = (w, label, stop) => [bar(w.percent, label), el("p", {}, `${w.text}${w.percent < 100 ? ` ${w.percent}%` : ""}`), btn("やめる", "outline", "md", stop, { key: "stop" })];
const failed = text => el("p", { className: "err", role: "alert" }, text);
const choice = (label, key, options, value, disabled, onchange) => {
  const s = el("select", { "data-key": key, disabled, onchange }, ...options.map((o, i) => el("option", { value: i }, o)));
  s.value = value;
  return el("label", { className: "peek__choice" }, label + " ", s);
};

/* ---- 選んだファイルの中身 ---- */
export const root = el("section", { className: "peek", "aria-label": "ファイルの中身", hidden: true });
const seen = new WeakMap();     // File → 中身。同じファイルを送り直さない
let file = null, work = null, err = "", tab = 0;

export const can = f => KINDS.test(f.name);
export const opened = f => f === file;
export function toggle(f) {
  const same = f === file;
  close();
  if (!same) { file = f; look(); }
}
/** 一覧から外れたファイルは閉じる */
export const sync = picked => { if (file && !picked.includes(file)) close(); };

function close() {
  work?.stop();
  file = work = null;
  err = "";
  tab = 0;
  draw();
}
async function look() {
  if (seen.has(file)) return draw();
  const f = file, text = /\.[ct]sv$/i.test(f.name), cut = text && f.size > HEAD;
  const me = work = { percent: 0, text: "送信中", stop() {} };
  const { promise, stop } = ask({ tool: "peek", options: JSON.stringify({ cut }) }, f, cut ? f.slice(0, HEAD) : f, (percent, text) => { if (work === me) { Object.assign(me, { percent, text }); draw(); } });
  me.stop = stop;
  draw();
  try {
    const job = await promise;
    if (job) seen.set(f, job.preview);
  } catch (e) {
    if (work === me) err = e.message;
  }
  if (work !== me) return;
  work = null;
  draw();
}
function draw() {
  root.hidden = !file;
  if (!file) return root.replaceChildren();
  const f = file, shut = () => { close(); onclose(f); };
  const top = el("div", { className: "opts__top" }, el("h3", {}, f.name), btn("閉じる", "text", "xs", shut, { aria: `${f.name}の中身を閉じる`, key: "shut" }));
  if (work) return redraw(root, top, waiting(work, "中身を読み込む進み具合", shut));
  if (err) return redraw(root, top, failed(err));
  const p = seen.get(f), s = p.sheets[tab], names = p.sheets.map(s => s.name + (s.hidden ? "(非表示)" : ""));
  const notes = [
    p.encoding ? `文字コード: ${p.encoding}${p.sure ? "" : "(推定)"}` : "",
    s?.more_rows ? `冒頭の${s.rows.length}行だけを表示しています。` : "",
    s?.more_cols ? "右側に、表示していない列があります。" : "",
    p.more_sheets ? `ほかに${p.more_sheets}枚のシートがあります。` : ""].filter(Boolean);
  redraw(root, top,
    names.length > 1 ? choice("シート", "sheet", names, tab, false, e => { tab = +e.target.value; draw(); }) : null,
    s?.rows.length ? el("div", { className: "pv", tabIndex: 0, role: "region", "aria-label": `${f.name}の冒頭` }, el("div", { className: "dads-table" }, el("table", { className: "dads-table__table", "data-cell-border": "" },
      el("tbody", {}, ...s.rows.map((r, i) => el("tr", {}, el("th", { className: "peek__no", scope: "row" }, i + 1), ...r.map(v => el("td", {}, v)))))))) : el("p", {}, "何も書かれていません。"),
    notes.length ? el("p", { className: "note" }, notes.join(" ")) : null);
}

/* ---- 書き出したCSVの冒頭。区切りと「"」が見えるように、文字のまま出す ---- */
const GAP = { comma: "カンマ区切り", tab: "タブ区切り" };
export function rawView(r) {
  const parts = r.text.split("\t").flatMap((s, i) => i ? [el("span", { className: "tab" }, "→\t"), s] : [s]);
  return [el("div", { className: "pv", tabIndex: 0, role: "region", "aria-label": `${r.name}の冒頭` }, el("pre", { className: "raw" }, ...parts)),
    el("p", { className: "note" }, `${r.name} / ${r.encoding} / ${GAP[r.delimiter] || `「${r.delimiter}」区切り`}${parts.length > 1 ? "(→ はタブ)" : ""}${r.more ? " / 冒頭だけを表示しています" : ""}`)];
}

/* ---- 変換後を確かめる ---- */
const box = () => document.querySelector("#trial");
let now = null;                 // いまの画面 {tool, opts, files, busy}
let target = null;              // 試すファイル
let test = null;                // {work, job, err, why} 押していなければ null
let testKey = "", testFile = null, stale = false;

const allowed = (t, o) => !!t?.trial && Object.entries(t.trial).every(([k, want]) => want.includes(o[k]));

/** 画面が変わるたびに呼ぶ。前と違う設定やファイルの結果は下げる */
export function trial(tool, opts, files, busy) {
  now = allowed(tool, opts) ? { tool, opts: JSON.stringify(opts), files: files.filter(f => !/\.zip$/i.test(f.name)), zip: files.length > 0, busy } : null;
  if (!now?.files.includes(target)) target = now?.files[0] || null;
  if (test && (!now || testKey !== now.tool.id + now.opts || testFile !== target)) {
    test.work?.stop();
    test = null;
    stale = !!now;
  }
  if (!now) stale = false;
  drawTrial();
}
async function tryIt() {
  if (!passes()) return;
  const me = test = { work: { percent: 0, text: "送信中", stop() {} } };
  testKey = now.tool.id + now.opts;
  testFile = target;
  stale = false;
  const { promise, stop } = ask({ tool: now.tool.id, options: now.opts, trial: "1" }, target, target, (percent, text) => { if (test === me) { Object.assign(me.work, { percent, text }); drawTrial(); } });
  me.work.stop = stop;
  drawTrial();
  try { me.job = await promise; } catch (e) { me.err = e.message; me.why = e.why; }
  if (test !== me) return;
  me.work = null;
  drawTrial();
}
function drawTrial() {
  const b = box();
  b.hidden = !now;
  if (!now) return b.replaceChildren();
  const w = test?.work;
  if (w) return redraw(b, waiting(w, "変換後を確かめる進み具合", () => { w.stop(); test = null; drawTrial(); }));
  const warns = (test?.job?.warnings || test?.why || []).filter(x => x !== test.err), more = (test?.job?.files.length || 0) - 1;
  redraw(b,
    now.files.length > 1 ? choice("確かめるファイル", "target", now.files.map(f => f.name), now.files.indexOf(target), now.busy, e => { target = now.files[e.target.value]; trialAgain(); }) : null,
    btn("変換後を確かめる", "outline", "md", tryIt, { disabled: !target || now.busy, key: "try" }),
    test ? null : el("p", { className: stale ? "caution" : "note", role: stale ? "status" : null }, stale ? "設定かファイルが変わりました。もう一度確かめてください。"
      : !target && now.zip ? "ZIPの中身は、変換する前には確かめられません。" : "今の設定で1件だけ試し、書き出される文字のまま冒頭を表示します。"),
    test?.err ? failed(test.err) : null,
    test?.job?.raw ? rawView(test.job.raw) : null,
    more > 0 ? el("p", { className: "note" }, `このファイルからは、ほかに${more}件できます。`) : null,
    warns.length ? el("div", { className: "caution" }, el("b", {}, `確かめてほしいこと ${warns.length}件`), el("ul", {}, ...warns.map(x => el("li", {}, x)))) : null);
}
function trialAgain() {
  if (test) { test = null; stale = true; }
  drawTrial();
}
