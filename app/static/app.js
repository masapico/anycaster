// 起動。頼む側は form.js、受け取る側は slips.js
import { $, api } from "./api.js";
import { start } from "./form.js";
import { disconnected, poll } from "./slips.js";

let data;
while (!data) {
  try { data = await api("api/tools"); } catch { disconnected(); await new Promise(r => setTimeout(r, 3000)); }
}
$("#intro").textContent = `ファイルはこのサーバー内だけで処理され、預けたファイルは変換が終わるとすぐに削除します。変換データは受け取り後に削除され、受け取らない場合も${data.limits.keep}分で削除されます。${data.limits.log ? "運用の改善のため、使った変換、件数、エラーの種類などを記録します。ファイル名と中身は記録しません。" : ""}`;
start(data, async done => {
  await poll();
  if (done && innerWidth < 1072) $("aside").scrollIntoView({ block: "start" });
});
poll();
