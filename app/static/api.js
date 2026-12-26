// サーバーとのやり取りと、画面づくりの小道具
export const $ = s => document.querySelector(s);

export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k.startsWith("on")) e[k] = v;
    else if (k in e && k !== "role" && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...children.filter(x => x != null));
  return e;
}

/** 固定の図形だけに使う(利用者の文字を渡さない) */
export function svg(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstChild;
}

export const btn = (label, type, size, onclick, { cls = "", disabled = false, aria, key, expanded, pressed } = {}) =>
  el("button", { type: "button", className: "dads-button " + cls, "data-type": type, "data-size": size, "data-key": key, onclick, disabled, "aria-label": aria, "aria-expanded": expanded, "aria-pressed": pressed }, label);

export const size = n => n < 1024 ? n + "B" : n < 1048576 ? Math.round(n / 1024) + "KB" : (n / 1048576).toFixed(1) + "MB";

const BAR = '<svg class="dads-progress-indicator__linear" width="240" height="8" viewBox="0 0 240 8" preserveAspectRatio="none" stroke="currentcolor" fill="none" aria-hidden="true"><line class="dads-progress-indicator__track" x1="0" y1="4" x2="240" y2="4" stroke-width="8"/><line class="dads-progress-indicator__bar" x1="0" y1="4" x2="240" y2="4" stroke-width="8" pathLength="100"/></svg>';
export function bar(percent, label) {
  const g = svg(BAR);
  g.style.setProperty("--value", percent);
  return el("div", { className: "dads-progress-indicator", "data-type": "stacked", role: "progressbar", "aria-valuenow": percent, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": label }, g);
}

const LOST = "サーバーにつながりません。ネットワークを確かめて、もう一度試してください。";
const failure = (status, d) => Object.assign(Error(typeof d?.detail === "string" ? d.detail : `サーバーが応答できませんでした(${status})。`), { status });

export async function call(url, options) {
  let r;
  try { r = await fetch(url, options); } catch { throw Error(LOST); }
  if (!r.ok) throw failure(r.status, await r.json().catch(() => ({})));
  return r;
}

export async function api(url, options) {
  const r = await call(url, options);
  return r.status === 204 ? null : r.json();
}

/** 選んだ後に移動、変更、削除されて読めなくなったファイル */
export async function unreadable(files) {
  for (const f of files) try { await f.slice(0, 1).arrayBuffer(); } catch { return f; }
  return null;
}

/** 進み具合の分かる送信。{promise, abort} を返す。中止したときは null になる */
export function upload(url, body, onprogress) {
  const x = new XMLHttpRequest();
  const promise = new Promise((resolve, reject) => {
    x.open("POST", url);
    x.responseType = "json";
    x.upload.onprogress = e => e.lengthComputable && onprogress(Math.floor(e.loaded / e.total * 100));
    x.onload = () => x.status >= 200 && x.status < 300 ? resolve(x.response) : reject(failure(x.status, x.response));
    x.onerror = () => reject(Error(LOST));
    x.onabort = () => resolve(null);
    x.send(body);
  });
  return { promise, abort: () => x.abort() };
}
