// 受け取る側: 進み具合、結果の受け取り、期限の表示
import { $, api, bar, btn, call, el, size, svg } from "./api.js";
import { again, canAgain, canRemake, forget, ready, remake, usable, useFiles } from "./form.js";
import { helpLink } from "./help.js";
import { rawView } from "./peek.js";

const DISC = '<svg class="dads-disclosure__icon" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="11" fill="currentcolor"/><circle class="dads-disclosure__icon-circle" cx="12" cy="12" r="8" fill="currentcolor"/><path class="dads-disclosure__icon-triangle" d="M17 10H7L12 15L17 10Z" fill="Canvas"/></svg>';
let jobs = [], offline = false;
const kept = new Map();         // 受け取ったファイル。サーバーから消えた後も、このページを開いている間は保存し直せる
const local = new Map();        // 受付ごとの、この画面だけの状態(受け取り中など)
const dropped = new Set();      // 自分で消したもの
const drawn = new Map();
const TITLE = document.title;
const ZIP_OVER = 100;           // 次の変換に渡すとき、これより多ければZIPのまま渡す
let news = "";                  // ほかのタブを見ている間に終わった知らせ

function save(blob, name) {
  const u = URL.createObjectURL(blob), a = el("a", { href: u, download: name, hidden: true });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(u), 60000);
}

/** 変換が終わった日時を 20260401_093005 の形にする */
function stamp(sec) {
  const d = new Date(sec * 1000), z = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}${z(d.getSeconds())}`;
}

async function take(j, i) {
  const key = i ?? "all", k = kept.get(j.id) || new Map(), st = local.get(j.id) || {};
  kept.set(j.id, k);
  local.set(j.id, st);
  st.err = "";
  st.names ||= j.files.map(f => f.name);
  if (!k.has(key)) {
    st.busy = "take";
    slips();
    try {
      const r = await call(`/api/jobs/${j.id}/${i == null ? "download" : "files/" + i}`);
      const name = i != null ? j.files[i].name : j.files.length > 1 ? `変換結果_${j.files.length}件_${stamp(j.finished)}.zip` : j.files[0].name;
      let blob;
      try { blob = await r.blob(); } catch { throw Error("受け取りが途中で切れました。もう一度押してください。"); }
      k.set(key, { blob, name });
      if (i == null || j.files.every((_, n) => k.has(n))) await api(`/api/jobs/${j.id}/received`, { method: "POST" });
    } catch (e) { st.err = e.message; }
    st.busy = "";
  }
  if (k.has(key)) save(k.get(key).blob, k.get(key).name);
  await poll();
}

/** 結果を次の変換の入力にする。受け取りの合図は送らないので、元の結果も期限まで受け取れる */
async function next(j) {
  const st = local.get(j.id) || {}, k = kept.get(j.id);
  local.set(j.id, st);
  st.err = "";
  try {
    if (!ready()) return slips();
    let got;
    if (j.state === "received") {
      got = k.has("all") ? [k.get("all")] : [...k.values()];
    } else {
      st.busy = "next";
      slips();
      const get = async (url, name) => ({ blob: await (await call(`/api/jobs/${j.id}/${url}`)).blob(), name });
      got = [];
      if (j.files.length > ZIP_OVER) got.push(await get("download", `変換結果_${j.files.length}件_${stamp(j.finished)}.zip`));
      else for (const [i, f] of j.files.entries()) got.push(await get("files/" + i, f.name));
    }
    useFiles(got.map(f => new File([f.blob], f.name)), `「${j.title}」の変換結果を入れました。次の変換を選んでください。`);
  } catch (e) { st.err = e.message; }
  st.busy = "";
  slips();
}
function retry(j) {
  const st = local.get(j.id) || {};
  local.set(j.id, st);
  st.err = "";
  try { again(j.id); } catch (e) { st.err = e.message; }
  slips();
}

async function toUtf8(j) {
  const st = local.get(j.id) || {};
  local.set(j.id, st);
  st.err = "";
  st.busy = "remake";
  slips();
  try { await remake(j.id); } catch (e) { st.err = e.message; }
  st.busy = "";
  slips();
}

async function drop(j) {
  try { await api("/api/jobs/" + j.id, { method: "DELETE" }); } catch { /* 既に消えている */ }
  dropped.add(j.id);
  jobs = jobs.filter(x => x.id !== j.id);
  slips();
  poll();
}

const disclosure = (label, ...c) => el("details", { className: "dads-disclosure" }, el("summary", { className: "dads-disclosure__summary" }, svg(DISC), label), ...c);
const bullets = list => el("ul", {}, ...list.map(w => el("li", {}, w)));
const banner = (type, title, list, open) => el("div", { className: "dads-notification-banner", "data-style": "color-chip", "data-type": type },
  list ? el("details", { open }, el("summary", {}, title), bullets(list)) : el("span", {}, title));

/** CSVは、表と、書き出した文字のままを切り替えられる */
function result(j, st) {
  if (!j.raw || j.preview.kind !== "table") return [preview(j.preview)];
  const tab = (raw, label) => btn(label, "text", "xs", () => {
    local.set(j.id, Object.assign(st, { raw }));
    slips();
    drawn.get(j.id)?.e.querySelector(`[data-key="raw${raw}"]`)?.focus();
  }, { key: "raw" + raw, pressed: !!st.raw === raw });
  return [el("div", { className: "views", role: "group", "aria-label": "結果の見せ方" }, tab(false, "表で見る"), tab(true, "書き出した文字で見る")), ...(st.raw ? rawView(j.raw) : [preview(j.preview)])];
}
function preview(p) {
  let body;
  if (p.kind === "text") {
    body = el("pre", {}, p.text + (p.more ? "\n(続きはファイルで)" : ""));
  } else {
    const head = p.header.length ? el("thead", {}, el("tr", {}, ...p.header.map(h => el("th", { className: "dads-table__col-header", scope: "col" }, h)))) : null;
    body = el("div", { className: "dads-table" }, el("table", { className: "dads-table__table", "data-cell-border": "" }, head, el("tbody", {}, ...p.rows.map(r => el("tr", {}, ...r.map(c => el("td", {}, c)))))));
  }
  return el("div", { className: "pv", tabIndex: 0, role: "region", "aria-label": "結果の一部" }, body);
}

/** 変換先の文字コードにない文字の一覧。受け取る前に気づけるよう、受け取りボタンより上に出す */
function losses(j, st) {
  const { encoding, count, items } = j.lost, cell = (...c) => el("td", {}, ...c);
  const result = x => x.to == null ? "変換していません" : x.kind === "異体字" && x.to !== "〓" ? `${x.to}(字形の指定なし)` : x.to;
  const head = el("tr", {}, ...["文字", "場所", "結果"].map(h => el("th", { className: "dads-table__col-header", scope: "col" }, h)));
  return el("section", { className: "lost" },
    el("div", { className: "dads-notification-banner", "data-style": "color-chip", "data-type": "warning" },
      el("strong", {}, `${encoding}では表せない文字が${count.toLocaleString()}か所あります`),
      el("div", { className: "pv", tabIndex: 0, role: "region", "aria-label": "失われる文字の一覧" }, el("div", { className: "dads-table" }, el("table", { className: "dads-table__table", "data-cell-border": "" },
        el("thead", {}, head), el("tbody", {}, ...items.map(x => el("tr", {}, cell(x.char, el("small", {}, `${x.kind === "そのほか" ? "" : x.kind + " "}${x.code}`)), cell(`${x.file} ${x.line}行目`), cell(result(x)))))))),
      items.length < count ? el("p", {}, `ほか${(count - items.length).toLocaleString()}か所`) : null,
      el("p", {}, "氏名や地名が含まれていないか確かめてください。", helpLink("lost", "失われる文字について"))),
    canRemake(j.id) ? btn(st.busy === "remake" ? "送信中" : "UTF-8で作り直す", "solid-fill", "md", () => toUtf8(j), { disabled: !!st.busy, cls: "main" })
      : el("p", {}, "文字を残すには、元のファイルをもう一度選び、文字コードでUTF-8を選んで変換してください。"));
}
/** 一覧に出したものは、注意の文では繰り返さない */
const cautions = j => j.lost ? j.warnings.filter(w => !w.includes(`${j.lost.encoding}にない文字`)) : j.warnings;

const views = {
  waiting: j => [el("p", {}, j.ahead ? `順番待ちです。前に${j.ahead}件あります。` : "まもなく始まります。")],
  running: j => [bar(j.total ? Math.round(j.done / j.total * 100) : 0, "進み具合"), el("p", {}, j.label || "処理中")],
  error(j, st) {
    const why = cautions(j);
    return [banner("error", j.error), why.length ? disclosure(`詳しい理由 ${why.length}件`, bullets(why)) : null, j.lost ? losses(j, st) : null];
  },
  gone: () => [banner("info-2", "期限が過ぎたか、サーバーが再起動したため消えました。必要なら、もう一度変換してください。")],
  cancelled: () => [el("p", {}, "取り消しました。")],
  done(j, st) {
    const only = j.files.length === 1 ? j.files[0] : null, until = new Date(j.expires * 1000).toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" });
    const why = cautions(j), label = only ? `${only.name} を受け取る` : `${j.files.length}件まとめて受け取る(ZIP)`;
    return [el("p", {}, j.summary),
      why.length ? banner("warning", `確かめてほしいこと ${why.length}件`, why, why.length < 4) : null,
      ...(j.preview ? result(j, st) : []),
      j.files.some(f => /\.md$/i.test(f.name)) ? el("p", { className: "note" }, "拡張子が .md のファイルは、メモ帳などで開けます。", helpLink("markdown", "Markdownとは")) : null,
      j.lost ? losses(j, st) : null,
      btn(st.busy === "take" ? "受け取り中" : j.lost ? `このまま ${label}` : label, j.lost && canRemake(j.id) ? "outline" : "solid-fill", "md", () => take(j), { disabled: !!st.busy, cls: "main" }),
      only ? null : disclosure("1件ずつ受け取る", el("ul", { className: "files" }, ...j.files.map((f, i) => el("li", {}, btn(`${f.name}(${size(f.size)})`, "text", "sm", () => take(j, i), { disabled: !!st.busy }))))),
      el("p", { className: "note" }, `受け取ると、サーバーからすぐ消えます。受け取らなくても${until}に消えます。`)];
  },
  received(j, st, k) {
    const again = k ? [...k.values()] : [];
    return [el("p", {}, "受け取り済みです。サーバーからは消えました。"),
      ...again.map(f => btn(`${f.name} をもう一度保存`, "outline", "sm", () => save(f.blob, f.name))),
      !window.isSecureContext && again.some(f => /\.(zip|xlsx|pdf)$/i.test(f.name)) ? banner("info-1", "「安全にダウンロードできません」と出たら、ブラウザのダウンロード欄で「保存」または「保持」を選んでください。http接続のため出る表示です。") : null,
      k ? el("p", { className: "note" }, "このページを閉じるまで保存し直せます。") : null];
  },
};

/** 次にできること。元のファイルや結果がこのページに残っているときだけ出す */
function follow(j, st, k) {
  const names = j.state === "done" ? j.files.map(f => f.name) : j.state === "received" && k?.size ? st.names || [] : [];
  return [
    usable(names) ? el("section", { className: "chain" }, el("h4", {}, "続けて変換する"),
      btn(st.busy === "next" ? "読み込み中" : "この結果を次の変換に使う", "outline", "md", () => next(j), { disabled: !!st.busy }),
      j.state === "done" ? el("p", { className: "note" }, "受け取らなくても使えます。元の結果も、期限までは残ります。") : null) : null,
    canAgain(j.id) && j.state !== "waiting" && j.state !== "running" ? btn("設定を変えてもう一度", "text", "sm", () => retry(j), { disabled: !!st.busy }) : null,
  ];
}

function slip(j) {
  const st = local.get(j.id) || {}, live = j.state === "waiting" || j.state === "running", verb = live ? "取り消す" : "消す";
  return el("article", { className: "slip" },
    el("div", { className: "slip__top" }, el("h3", { className: "dads-u-std-16B-170" }, j.title), btn(verb, "text", "xs", () => drop(j), { aria: `${j.title}を${verb}` })),
    el("p", { className: "note" }, j.tool_name), ...views[j.state](j, st, kept.get(j.id)),
    ...follow(j, st, kept.get(j.id)),
    st.err ? el("p", { className: "err", role: "alert" }, st.err) : null);
}

function draw(j) {              // 変わったものだけ作り直し、開いた状態とスクロール位置を引き継ぐ
  const key = JSON.stringify([j, local.get(j.id), [...(kept.get(j.id)?.keys() || [])], canAgain(j.id)]), old = drawn.get(j.id);
  if (old?.key === key) return old.e;
  const e = slip(j), same = old?.state === j.state;
  if (same) {
    const open = [...old.e.querySelectorAll("details")].map(d => d.open), pos = [...old.e.querySelectorAll(".pv,.files")].map(x => [x.scrollTop, x.scrollLeft]);
    e.querySelectorAll("details").forEach((d, i) => { if (open[i] != null) d.open = open[i]; });
    requestAnimationFrame(() => e.querySelectorAll(".pv,.files").forEach((x, i) => { if (pos[i]) [x.scrollTop, x.scrollLeft] = pos[i]; }));
  } else if (old || canAgain(j.id)) {
    if (document.hidden) news = { done: "変換が終わりました", error: "変換できませんでした" }[j.state] || news;
    $("#say").textContent = { running: `${j.title}の変換を始めました`, done: `${j.title}の変換が終わりました`, error: `${j.title}を変換できませんでした` }[j.state] || "";
  }
  drawn.set(j.id, { key, e, state: j.state });
  return e;
}

/** タブの名前でも、進み具合と終わったことを知らせる */
function tab() {
  const run = jobs.findLast(j => j.state === "running"), wait = jobs.some(j => j.state === "waiting");
  const now = news || (run ? `変換中${run.total ? ` ${Math.round(run.done / run.total * 100)}%` : ""}` : wait ? "順番待ち" : "");
  document.title = now ? `${now} | AnyCaster` : TITLE;
}

function slips() {
  const box = $("#slips");
  for (const id of [...drawn.keys()]) if (!jobs.some(j => j.id === id)) { drawn.delete(id); kept.delete(id); local.delete(id); forget(id); }
  const list = jobs.length ? jobs.map(draw) : null;
  tab();
  if (!list) {
    if (!box.dataset.empty) { box.dataset.empty = 1; box.replaceChildren(el("p", {}, "変換を頼むと、ここに進み具合と受け取りボタンが出ます。終わった結果は、そのまま次の変換にも使えます。")); }
    return;
  }
  delete box.dataset.empty;
  if (list.length !== box.children.length || list.some((e, i) => e !== box.children[i])) box.replaceChildren(...list);
}

let lastLoad = "";
function load(queue) {
  const key = offline ? "off" : JSON.stringify(queue);
  if (key === lastLoad) return;
  lastLoad = key;
  const line = q => el("p", {}, q.name + " ", el("b", {}, q.running), "件を変換中、", el("b", {}, q.waiting), "件が待ち");
  $("#load").replaceChildren(...(offline ? [el("p", {}, "サーバーにつながりません。つながりしだい、自動で表示が戻ります。")]
    : queue.some(q => q.running + q.waiting) ? queue.map(line) : [el("p", {}, "待機中の変換処理はありません。すぐに変換できます。")]));
}
export function disconnected() { offline = true; load([]); }

let timer, seq = 0;
export async function poll() {
  clearTimeout(timer);
  const me = ++seq;
  let wait = 5000;
  try {
    const d = await api("/api/state");
    if (me !== seq) return;
    offline = false;
    const ids = new Set(d.mine.map(j => j.id)), ended = ["received", "gone", "error", "cancelled"];
    // サーバーから消えても、保存し直せるものと、受け取る前に消えたものは画面に残す
    const rest = jobs.filter(j => !ids.has(j.id) && !dropped.has(j.id)).map(j => ended.includes(j.state) ? j : { ...j, state: "gone", preview: null, raw: null, lost: null, warnings: [], files: [] });
    jobs = [...d.mine.filter(j => !dropped.has(j.id)), ...rest];
    load(d.queue);
    slips();
    if (jobs.some(j => j.state === "waiting" || j.state === "running")) wait = 1000;
  } catch {
    if (me !== seq) return;
    disconnected();
  }
  timer = setTimeout(poll, wait);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { news = ""; tab(); poll(); } });
