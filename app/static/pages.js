// ページの縮小画像を並べて、順番、向き、残すページを決める
import { api, bar, btn, el, upload } from "./api.js";

const root = el("div", { className: "pages" });
let files = [];                 // いまの一覧のもとになったファイル
let cards = null;               // 並んでいるページ {file, page, turn, on, li, ...}。表示する前は null
let first = [];                 // 表示した直後の並び
let past = [];                  // 1つ前に戻す用
let work = null;                // 表示の準備中 {percent, text, stop}
let vals = null, changed = () => {};
let note = "", err = "", warns = [];
let dragging = null, anchor = null;

const same = (a, b) => a.length === b.length && a.every((f, i) => f === b[i]);
const snap = () => cards.map(c => [c, c.turn]);
const chosen = () => cards.filter(c => c.on);
const store = () => { vals.order = cards.map(c => [c.file, c.page, c.turn]); changed(); };

/** 設定欄に置く。中身はこのファイルが持ち続けるので、設定欄を作り直しても並びは消えない */
export function editor(v, onchange) {
  vals = v;
  changed = onchange;
  if (cards) vals.order = cards.map(c => [c.file, c.page, c.turn]);
  draw();
  return root;
}

/** ファイルが変わっていたら並びを捨てる(ページの番号がずれるため) */
export function sync(now) {
  if (same(now, files)) return;
  const had = cards || work || vals?.order.length;
  clear();
  files = now;
  note = had && now.length ? "ファイルが変わったので、もう一度表示してください。" : "";
  draw();
}

/** 前に送った並びから始める */
export function resume(v, now) {
  clear();
  vals = v;
  files = now;
  note = v.order.length ? "前の並びのまま変換できます。並びを見直すときは、ページを表示してください。" : "";
}

/** 「初期値に戻す」。画像は読み直さない */
export function reset(v) {
  vals = v;
  note = err = "";
  if (cards) apply(first);
}

/** まだ変換できない理由 */
export const need = v => v.order.length ? "" : cards ? "ページが残っていません。「1つ前に戻す」か「最初に戻す」を押してください。" : "「ページを表示する」を押すと変換できます。";

function clear() {
  work?.stop();
  work = cards = dragging = anchor = null;
  first = [];
  past = [];
  warns = [];
  note = err = "";
  if (vals) vals.order = [];
}

/* ---- 縮小画像を受け取る ---- */
const erase = id => api("/api/jobs/" + id, { method: "DELETE" }).catch(() => { /* 期限が来れば消える */ });

async function load() {
  const d = new FormData(), want = vals.order;
  d.append("tool", "pdfpages");
  files.forEach(f => d.append("files", f, f.name));
  const me = work = { percent: 0, text: "送信中", stop: null };
  const alive = () => work === me;
  const step = (percent, text) => { if (alive() && (me.percent !== percent || me.text !== text)) { Object.assign(me, { percent, text }); draw(); } };
  const up = upload("/api/jobs", d, p => step(p, p < 100 ? "送信中" : "サーバーが受け付けています"));
  me.stop = up.abort;
  note = err = "";
  draw();
  let job = null;
  try {
    job = await up.promise;
    if (!job) return;
    while (alive() && ["waiting", "running"].includes(job.state)) {
      step(job.total ? Math.floor(job.done / job.total * 100) : 0, job.state === "waiting" ? "順番を待っています" : `ページの画像を作っています ${job.label}`);
      await new Promise(r => setTimeout(r, 400));
      if (alive()) job = await api("/api/jobs/" + job.id);
    }
    if (!alive()) return void erase(job.id);
    if (job.state !== "done") throw Error(job.error || "ページを表示できませんでした。");
    work = null;
    warns = job.warnings;
    build(job, want);
  } catch (e) {
    if (job) erase(job.id);
    if (!alive()) return;
    work = null;
    err = e.message;
    draw();
  }
}
function stop() {
  const w = work;
  work = null;
  w.stop();
  draw();
}

function build(job, want) {
  let n = 0;
  const wait = [];
  cards = job.preview.files.flatMap((f, file) => Array.from({ length: f.pages }, (_, page) => {
    const img = el("img", { alt: "", draggable: false });
    wait.push(new Promise(r => { img.onload = img.onerror = r; }));
    img.src = `/api/jobs/${job.id}/pages/${n++}`;
    return card({ file, page, turn: 0, on: false, name: f.name, img });
  }));
  Promise.all(wait).then(() => erase(job.id));      // 画像はブラウザに届いたので、サーバーには残さない
  first = snap();
  past = [];
  if (want.length) {
    const by = new Map(cards.map(c => [c.file + ":" + c.page, c]));
    const old = want.map(([f, p, t]) => [by.get(f + ":" + p), t]).filter(([c]) => c);
    if (old.length) { apply(old); return; }
  }
  draw();
  store();
}

/* ---- 操作 ---- */
function apply(list) {
  cards = list.map(([c, turn]) => Object.assign(c, { turn }));
  first.forEach(([c]) => { if (!cards.includes(c)) c.on = false; });
  draw();
  store();
}
function edit(list) {
  past.push(snap());
  apply(list);
}
const spin = (who, by) => edit(cards.map(c => [c, who.includes(c) ? (c.turn + by) % 360 : c.turn]));
const remove = who => edit(snap().filter(([c]) => !who.includes(c)));
/** who を、いまの並びの at 番目の前へ移す */
function move(who, at) {
  const out = c => !who.includes(c), next = [...cards.slice(0, at).filter(out), ...cards.filter(c => !out(c)), ...cards.slice(at).filter(out)];
  if (next.some((c, i) => c !== cards[i])) edit(next.map(c => [c, c.turn]));
}
function pick(c, on, range) {
  const a = cards.indexOf(anchor), b = cards.indexOf(c);
  (range && a >= 0 ? cards.slice(Math.min(a, b), Math.max(a, b) + 1) : [c]).forEach(x => { x.on = on; });
  anchor = c;
  draw();
}
function focus(c, ...acts) {    // 並べ替えたあとも、キーボードの位置を保つ
  const b = acts.map(a => c?.act[a]).find(x => x && !x.disabled);
  (b || root.querySelector("button:not(:disabled)"))?.focus();
}

function card(c) {
  const what = `${c.name}の${c.page + 1}ページ`, at = () => cards.indexOf(c);
  const act = (key, label, aria, fn) => btn(label, "text", "xs", fn, { aria: `${what}を${aria}`, key });
  c.act = {
    left: act("left", "↺", "左に回転", () => { spin([c], 270); focus(c, "left"); }),
    right: act("right", "↻", "右に回転", () => { spin([c], 90); focus(c, "right"); }),
    prev: act("prev", "←", "前へ", () => { move([c], at() - 1); focus(c, "prev", "next"); }),
    next: act("next", "→", "後ろへ", () => { move([c], at() + 2); focus(c, "next", "prev"); }),
    del: act("del", "×", "削除", () => { const i = at(); remove([c]); focus(cards[Math.min(i, cards.length - 1)], "del"); }),
  };
  c.box = el("input", { type: "checkbox", "aria-label": `${what}を選ぶ`, onclick(e) { pick(c, c.box.checked, e.shiftKey); } });
  c.no = el("b", {});
  c.li = el("li", {
    className: "page", draggable: true, title: `${c.name} ${c.page + 1}ページ`,
    ondragstart(e) {
      dragging = c.on ? chosen() : [c];
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", "");
      dragging.forEach(x => { x.li.dataset.moving = ""; });
    },
    ondragend() {
      dragging = null;
      mark();
      root.querySelectorAll("[data-moving]").forEach(x => { delete x.dataset.moving; });
    },
  }, el("div", { className: "page__top" }, c.box, c.no),
  el("div", { className: "page__img", onclick(e) { pick(c, !c.on, e.shiftKey); } }, c.img),
  el("div", { className: "page__name" }, el("span", {}, c.name), el("small", {}, `${c.page + 1}ページ`)),
  el("div", { className: "page__acts" }, ...Object.values(c.act)));
  return c;
}

const grid = el("ol", {
  className: "pages__list", "aria-label": "ページの並び",
  ondragover(e) {
    if (!dragging) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    const li = e.target.closest(".page");
    if (!li) return;            // すき間では、直前の位置のままにする
    const r = li.getBoundingClientRect();
    mark(li, e.clientX < r.left + r.width / 2 ? "before" : "after");
  },
  ondragleave(e) { if (!grid.contains(e.relatedTarget)) mark(); },
  ondrop(e) {
    if (!dragging) return;
    e.preventDefault();
    const li = grid.querySelector("[data-drop]"), who = dragging;
    if (li) move(who, cards.findIndex(c => c.li === li) + (li.dataset.drop === "after"));
    mark();
  },
});
function mark(li, side) {
  grid.querySelectorAll("[data-drop]").forEach(x => { if (x !== li) delete x.dataset.drop; });
  if (li) li.dataset.drop = side;
}

/* ---- 表示 ---- */
const tools = el("div", { className: "pages__tools" }), count = el("p", { role: "status" });
function draw() {
  const extra = [...warns.map(w => el("p", { className: "caution" }, w)), ...(note ? [el("p", { className: "caution", role: "status" }, note)] : []), ...(err ? [el("p", { className: "err", role: "alert" }, err)] : [])];
  if (work) {
    root.replaceChildren(bar(work.percent, "ページを表示する準備"), el("p", {}, `${work.text} ${work.percent}%`), btn("やめる", "outline", "md", stop));
    return;
  }
  if (!cards) {
    root.replaceChildren(btn("ページを表示する", "outline", "md", load, { disabled: !files.length }),
      el("p", { className: "note" }, "ページの縮小画像を並べます。ドラッグで順番を変え、向きを直し、要らないページを外せます。"), ...extra);
    return;
  }
  const sel = chosen(), keep = document.activeElement?.closest?.(".pages__tools") && document.activeElement.dataset.key;
  const b = (key, label, fn, disabled) => btn(label, "text", "xs", fn, { disabled, key });
  tools.replaceChildren(
    sel.length < cards.length || !cards.length ? b("all", "すべて選ぶ", () => { cards.forEach(c => { c.on = true; }); draw(); }, !cards.length) : b("all", "選択をやめる", () => { cards.forEach(c => { c.on = false; }); draw(); }),
    b("left", "↺ 左に回転", () => spin(sel, 270), !sel.length),
    b("right", "↻ 右に回転", () => spin(sel, 90), !sel.length),
    b("keep", "選んだページだけ残す", () => edit(sel.map(c => [c, c.turn])), !sel.length || sel.length === cards.length),
    b("del", "選んだページを削除", () => remove(sel), !sel.length),
    b("undo", "1つ前に戻す", () => apply(past.pop()), !past.length),
    b("first", "最初に戻す", () => edit(first), !past.length && cards.length === first.length && first.every(([c, t], i) => cards[i] === c && c.turn === t)));
  count.textContent = `${cards.length}ページ${sel.length ? `(${sel.length}ページを選択中)` : ""}`;
  cards.forEach((c, i) => {
    c.no.textContent = i + 1;
    c.box.checked = c.on;
    c.li.classList.toggle("page--on", c.on);
    c.img.dataset.turn = c.turn;
    c.act.prev.disabled = !i;
    c.act.next.disabled = i === cards.length - 1;
  });
  const lis = cards.map(c => c.li), top = grid.scrollTop;
  if (lis.length !== grid.children.length || lis.some((x, i) => x !== grid.children[i])) grid.replaceChildren(...lis);
  if (root.firstChild !== count || root.children.length !== 3 + extra.length || extra.length)
    root.replaceChildren(count, tools, grid, ...extra);
  grid.scrollTop = top;
  if (keep) (tools.querySelector(`[data-key="${keep}"]:not(:disabled)`) || tools.querySelector("button:not(:disabled)"))?.focus();
}
