// 画面の色。表示のちらつきを防ぐため、CSSより先に読み込む
(() => {
  const system = matchMedia("(prefers-color-scheme: dark)");
  const read = () => { try { return localStorage.getItem("anycaster:theme") || "auto"; } catch { return "auto"; } };
  let choice = read();
  const apply = () => { document.documentElement.dataset.theme = choice === "auto" ? (system.matches ? "dark" : "light") : choice; };
  apply();
  system.addEventListener("change", apply);
  addEventListener("DOMContentLoaded", () => {
    const s = document.getElementById("theme");
    s.value = choice;
    s.addEventListener("change", () => {
      choice = s.value;
      try { localStorage.setItem("anycaster:theme", choice); } catch { /* 保存できなくても、この画面では効く */ }
      apply();
    });
  });
})();
