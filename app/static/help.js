// 用語の短い説明。詳しい説明は help.html に書く
import { el } from "./api.js";

/** to は help.html の見出しの id */
const TOPICS = {
  markdown: { to: "markdown", text: "Markdown(マークダウン)は、見出しを「#」、箇条書きを「-」のような記号で表すテキストです。AIに読ませるときや、文書の構造を残して文字だけを取り出したいときに向きます。人が読むだけなら「テキスト」で十分です。" },
  formats: { to: "markdown", text: "読むだけなら「テキスト」、元の見た目のまま文字を検索したいなら「検索できるPDF」、表を使うなら「Excel」を選びます。AIに読ませるなら「Markdown」が向きます。JSONとXMLは、ほかのプログラムに渡すための形式です。" },
  encoding: { to: "encoding", text: "文字コードは、文字をファイルに記録するときの決まりです。読む側と決まりが違うと文字化けします。Excelで開くなら「Excelで開く」、ほかは、渡す先の指定がなければ「ほかのシステムやAIに渡す」を選びます。" },
  newline: { to: "encoding", text: "行の終わりを表す記号は、WindowsとLinux、Macで違います。渡す先から指定がなければ「変えない」のままで構いません。" },
  fixed: { to: "fixed", text: "固定長ファイルは、カンマなどで区切らず、「1桁目から7桁が口座番号」のように桁の位置で項目を決めたファイルです。項目名と桁数を書いた定義ファイルを用意し、固定長ファイルと一緒に入れてください。定義のひな形は「くわしく」にあります。" },
  data: { to: "data", text: "人が見るなら「Excel」を選びます。CSVは、値をカンマで区切った表のテキストで、多くのシステムが読めます。そのほかは、渡す先から指定されたときに選びます。" },
};

export const helpLink = (to, label) => el("a", { href: "/help#" + to, target: "_blank", rel: "noopener" }, `${label}(別のタブ)`);

export function about(topic) {
  const t = TOPICS[topic];
  return t ? el("details", { className: "about" }, el("summary", {}, "これは何?"), el("p", {}, t.text + " ", helpLink(t.to, "くわしく"))) : null;
}
