// 起動。頼む側は form.js、受け取る側は slips.js
import { $, api } from "./api.js";
import { start } from "./form.js";
import { disconnected, poll } from "./slips.js";

let data;
while (!data) {
  try { data = await api("/api/tools"); } catch { disconnected(); await new Promise(r => setTimeout(r, 3000)); }
}
$("#intro").textContent = `ファイルは社内のこのサーバーだけで処理します。預けたファイルは変換が終わるとすぐに消え、結果は受け取ると消えます。受け取らない結果も${data.limits.keep}分で消えます。`;
start(data, async done => {
  await poll();
  if (done && innerWidth < 1072) $("aside").scrollIntoView({ block: "start" });
});
poll();
