"use strict";
const $=s=>document.querySelector(s);
const el=(t,a={},...c)=>{const e=document.createElement(t);for(const[k,v]of Object.entries(a)){if(v==null)continue;if(k.startsWith("on"))e[k]=v;else if(k in e&&k!=="role")e[k]=v;else e.setAttribute(k,v)}e.append(...c.filter(x=>x!=null));return e};
const svg=h=>{const t=document.createElement("template");t.innerHTML=h.trim();return t.content.firstChild};    // 固定の図形だけに使う
const btn=(label,type,size,onclick,extra={})=>el("button",{type:"button",className:"dads-button "+(extra.cls||""),"data-type":type,"data-size":size,onclick,disabled:!!extra.disabled,"aria-label":extra.aria},label);
const size=n=>n<1024?n+"B":n<1048576?Math.round(n/1024)+"KB":(n/1048576).toFixed(1)+"MB";
const CHEV='<svg class="dads-select__chevron" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17L3 8L4 7L12 15L20 7L21 8L12 17Z" fill="currentcolor"/></svg>';
const DISC='<svg class="dads-disclosure__icon" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="11" fill="currentcolor"/><circle class="dads-disclosure__icon-circle" cx="12" cy="12" r="8" fill="currentcolor"/><path class="dads-disclosure__icon-triangle" d="M17 10H7L12 15L17 10Z" fill="Canvas"/></svg>';
const BAR='<svg class="dads-progress-indicator__linear" width="240" height="8" viewBox="0 0 240 8" preserveAspectRatio="none" stroke="currentcolor" fill="none" aria-hidden="true"><line class="dads-progress-indicator__track" x1="0" y1="4" x2="240" y2="4" stroke-width="8"/><line class="dads-progress-indicator__bar" x1="0" y1="4" x2="240" y2="4" stroke-width="8" pathLength="100"/></svg>';
let T=[],L={},cur,picked={},vals={},jobs=[],sending=false,offline=false;
const kept=new Map;      // 受け取ったファイル。サーバーから消えた後も、このページを開いている間は保存し直せる
const local=new Map;     // 受付ごとの、この画面だけの状態(受け取り中など)

async function call(u,o){let r;try{r=await fetch(u,o)}catch{throw Error("サーバーにつながりません。ネットワークを確かめて、もう一度試してください。")}
 if(!r.ok){const d=await r.json().catch(()=>({}));const e=Error(typeof d.detail==="string"?d.detail:`サーバーが応答できませんでした(${r.status})。`);e.status=r.status;throw e}return r}
const api=async(u,o)=>{const r=await call(u,o);return r.status===204?null:r.json()};

/* ---- 頼む側 ---- */
function tabs(){$("#tabs").replaceChildren(...T.map((t,i)=>el("button",{type:"button",className:"dads-tab__tab",role:"tab",id:"t_"+t.id,"aria-selected":String(t===cur),"aria-controls":"form",tabIndex:t===cur?0:-1,onclick(){cur=t;tabs();form()},
 onkeydown(e){const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(d){e.preventDefault();cur=T[(i+d+T.length)%T.length];tabs();form();$("[aria-selected=true]").focus()}}},el("span",{},t.short))));$("#form").setAttribute("aria-labelledby","t_"+cur.id)}
function add(list){const ok=[...cur.accept,".zip"],a=[...list],good=a.filter(f=>ok.some(x=>f.name.toLowerCase().endsWith(x)));picked[cur.id]=[...(picked[cur.id]||[]),...good];
 form(a.length>good.length?`この変換で扱えない形式の${a.length-good.length}件は加えていません。`:"")}
const check=(label,checked,onchange,help)=>el("label",{className:"dads-checkbox","data-size":"sm"},el("span",{className:"dads-checkbox__checkbox"},el("input",{className:"dads-checkbox__input",type:"checkbox",checked,onchange,"aria-describedby":help})),el("span",{className:"dads-checkbox__label"},label));
function bool(f){const v=vals[cur.id],h=f.help?"h_"+f.name:null;return el("div",{},check(f.label,v[f.name],e=>{v[f.name]=e.target.checked},h),h?el("p",{className:"dads-form-control-label__support-text",id:h},f.help):null)}
function input(f){const v=vals[cur.id],id="f_"+f.name,h=f.help?"h_"+f.name:null;let c;
 if(f.type==="select"){const s=el("select",{id,className:"dads-select__select","data-size":"md","aria-describedby":h,onchange(e){v[f.name]=e.target.value}},...f.options.map(o=>el("option",{value:o.value},o.label)));s.value=v[f.name];c=el("span",{className:"dads-select"},el("span",{className:"dads-select__control"},s,svg(CHEV)))}
 else if(f.type==="text")c=el("span",{className:"dads-input-text"},el("input",{id,className:"dads-input-text__input","data-size":"md",type:"text",value:v[f.name],maxLength:200,"aria-describedby":h,oninput(e){v[f.name]=e.target.value}}));
 else c=el("div",{className:"checks"},...f.options.map(o=>check(o.label,v[f.name].includes(o.value),e=>{v[f.name]=e.target.checked?[...v[f.name],o.value]:v[f.name].filter(x=>x!==o.value)})));
 const group=f.type==="checks",help=h?el("p",{className:"dads-form-control-label__support-text",id:h},f.help):null;
 return group?el("fieldset",{className:"dads-form-control-label","data-size":"md"},el("legend",{className:"dads-form-control-label__legend"},el("span",{className:"dads-form-control-label__label"},f.label)),help,el("div",{className:"dads-form-control-label__field"},c))
  :el("div",{className:"dads-form-control-label","data-size":"md"},el("label",{className:"dads-form-control-label__label",htmlFor:id},f.label),help,el("div",{className:"dads-form-control-label__field"},c))}
function form(msg=""){const fs=picked[cur.id]||[],tot=fs.reduce((a,f)=>a+f.size,0);
 vals[cur.id]??=Object.fromEntries(cur.fields.map(f=>[f.name,structuredClone(f.default)]));
 const pick=el("input",{type:"file",multiple:true,hidden:true,accept:[...cur.accept,".zip"].join(","),onchange(e){add(e.target.files)}}),dir=el("input",{type:"file",hidden:true,onchange(e){add(e.target.files)}});dir.webkitdirectory=true;
 const ex=cur.accept.length>12?cur.accept.slice(0,8).join(" ")+" など":cur.accept.join(" ");
 const drop=el("div",{className:"dads-file-upload__drop-area",ondragover(e){e.preventDefault();drop.dataset.dragover="true"},ondragleave(){delete drop.dataset.dragover},ondrop(e){e.preventDefault();add(e.dataTransfer.files)}},
  el("div",{className:"dads-file-upload__button-area"},el("div",{className:"pickers"},btn("ファイルを選択","outline","md",()=>pick.click()),btn("フォルダを選択","outline","md",()=>dir.click())),el("span",{},"または、このエリア内にドラッグ&ドロップ")),pick,dir);
 const over=tot>L.mb*1048576?`合計${size(tot)}あります。1回に出せるのは${L.mb}MBまでです。`:fs.length>L.files?`${fs.length}件あります。1回に出せるのは${L.files}件までです。`:"",say=over||msg||cur.unavailable||"";
 const b=cur.fields.filter(f=>f.type==="bool"),o=cur.fields.filter(f=>f.type!=="bool");
 $("#form").replaceChildren(el("h2",{className:"dads-u-std-22B-150"},cur.name),el("p",{className:"lead"},cur.summary),
  el("div",{className:"dads-form-control-label","data-size":"md"},el("span",{className:"dads-form-control-label__label"},"変換するファイル"),el("p",{className:"dads-form-control-label__support-text"},`対応する形式: ${ex}、それらを入れたZIP`),el("div",{className:"dads-form-control-label__field"},el("div",{className:"dads-file-upload"},drop,
   fs.length?el("div",{className:"picked"},el("span",{},el("b",{},fs[0].name),`${fs.length>1?` ほか${fs.length-1}件`:""}(${size(tot)})`),btn("選び直す","text","sm",()=>{picked[cur.id]=[];form()})):null))),
  el("div",{className:"fields"},...o.map(input),b.length?el("div",{className:"bools"},...b.map(bool)):null),
  btn(sending?"送信中":"変換する","solid-fill","lg",send,{disabled:!fs.length||!!over||!!cur.unavailable||sending,cls:"go"}),
  ...(say?[el("p",{className:"err",role:"alert"},say)]:[]))}
async function send(){const d=new FormData,t=cur;d.append("tool",t.id);d.append("options",JSON.stringify(vals[t.id]));picked[t.id].forEach(f=>d.append("files",f,f.name));
 sending=true;form();let m="";try{await api("/api/jobs",{method:"POST",body:d});picked[t.id]=[]}catch(e){m=e.message}sending=false;form(m);await poll();if(!m&&innerWidth<1072)$("aside").scrollIntoView({block:"start"})}

/* ---- 受け取る側 ---- */
function save(blob,name){const u=URL.createObjectURL(blob),a=el("a",{href:u,download:name,hidden:true});document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),60000)}
async function take(j,i){const key=i==null?"all":i,k=kept.get(j.id)||new Map;kept.set(j.id,k);const st=local.get(j.id)||{};local.set(j.id,st);st.err="";
 if(!k.has(key)){st.busy=true;slips();try{const r=await call(`/api/jobs/${j.id}/${i==null?"download":"files/"+i}`);k.set(key,{blob:await r.blob(),name:i==null?(j.files.length>1?`変換結果_${j.files.length}件.zip`:j.files[0].name):j.files[i].name});
   if(i==null||j.files.every((_,n)=>k.has(n)))await api(`/api/jobs/${j.id}/received`,{method:"POST"})}catch(e){st.err=e.message==="Failed to fetch"?"受け取りが途中で切れました。もう一度押してください。":e.message}st.busy=false}
 if(k.has(key)){const f=k.get(key);save(f.blob,f.name)}await poll()}
function pv(p){if(p.kind==="text")return el("div",{className:"pv",tabIndex:0,role:"region","aria-label":"結果の一部"},el("pre",{},p.text+(p.more?"\n(続きはファイルで)":"")));
 return el("div",{className:"pv",tabIndex:0,role:"region","aria-label":"結果の一部"},el("div",{className:"dads-table"},el("table",{className:"dads-table__table","data-cell-border":""},p.header.length?el("thead",{},el("tr",{},...p.header.map(h=>el("th",{className:"dads-table__col-header",scope:"col"},h)))):null,el("tbody",{},...p.rows.map(r=>el("tr",{},...r.map(c=>el("td",{},c))))))))}
const disc=(label,...c)=>el("details",{className:"dads-disclosure"},el("summary",{className:"dads-disclosure__summary"},svg(DISC),label),...c);
function banner(type,title,list,open){return el("div",{className:"dads-notification-banner","data-style":"color-chip","data-type":type},list?el("details",{open},el("summary",{},title),el("ul",{},...list.map(w=>el("li",{},w)))):el("span",{},title))}
function slip(j){const st=local.get(j.id)||{},k=kept.get(j.id),live=j.state==="waiting"||j.state==="running",b=[];
 if(j.state==="waiting")b.push(el("p",{},j.ahead?`順番待ちです。前に${j.ahead}件あります。`:"まもなく始まります。"));
 if(j.state==="running"){const w=j.total?Math.round(j.done/j.total*100):0,g=svg(BAR);g.style.setProperty("--value",w);b.push(el("div",{className:"dads-progress-indicator","data-type":"stacked",role:"progressbar","aria-valuenow":w,"aria-valuemin":0,"aria-valuemax":100,"aria-label":"進み具合"},g),el("p",{},j.label||"処理中"))}
 if(j.state==="error"){b.push(banner("error",j.error));if(j.warnings.length)b.push(disc(`詳しい理由 ${j.warnings.length}件`,el("ul",{},...j.warnings.map(w=>el("li",{},w)))))}
 if(j.state==="done"){b.push(el("p",{},j.summary));if(j.warnings.length)b.push(banner("warning",`確かめてほしいこと ${j.warnings.length}件`,j.warnings,j.warnings.length<4));if(j.preview)b.push(pv(j.preview));
  const n=j.files.length,only=n===1?j.files[0]:null;b.push(btn(st.busy?"受け取り中":only?`${only.name} を受け取る`:`${n}件まとめて受け取る(ZIP)`,"solid-fill","md",()=>take(j),{disabled:st.busy,cls:"main"}));
  if(!only)b.push(disc("1件ずつ受け取る",el("ul",{className:"files"},...j.files.map((f,i)=>el("li",{},btn(`${f.name}(${size(f.size)})`,"text","sm",()=>take(j,i),{disabled:st.busy}))))));
  b.push(el("p",{className:"note"},`受け取ると、サーバーからすぐ消えます。受け取らなくても${new Date(j.expires*1000).toLocaleTimeString("ja-JP",{hour:"2-digit",minute:"2-digit"})}に消えます。`))}
 if(j.state==="gone")b.push(banner("info-2","期限が過ぎたか、サーバーが再起動したため消えました。必要なら、もう一度変換してください。"));
 if(j.state==="received"){b.push(el("p",{},"受け取り済みです。サーバーからは消えました。"));if(k)for(const[key,f]of k)b.push(btn(`${f.name} をもう一度保存`,"outline","sm",()=>save(f.blob,f.name)));
  if(k&&!window.isSecureContext&&[...k.values()].some(f=>/\.(zip|xlsx|pdf)$/i.test(f.name)))b.push(banner("info-1","「安全にダウンロードできません」と出たら、ブラウザのダウンロード欄で「保存」または「保持」を選んでください。社内のhttp接続のため出る表示です。"));if(k)b.push(el("p",{className:"note"},"このページを閉じるまで保存し直せます。"))}
 if(st.err)b.push(el("p",{className:"err",role:"alert"},st.err));
 return el("article",{className:"slip"},el("div",{className:"slip__top"},el("h3",{className:"dads-u-std-16B-170"},j.title),btn(live?"取り消す":"消す","text","xs",async()=>{try{await api("/api/jobs/"+j.id,{method:"DELETE"})}catch{}dropped.add(j.id);jobs=jobs.filter(x=>x.id!==j.id);slips();poll()},{aria:`${j.title}を${live?"取り消す":"消す"}`})),el("p",{className:"note"},j.tool_name),...b)}
const drawn=new Map;
function slips(){const s=$("#slips");for(const id of[...drawn.keys()])if(!jobs.some(j=>j.id===id)){drawn.delete(id);kept.delete(id);local.delete(id)}
 if(!jobs.length){if(!s.dataset.empty){s.dataset.empty=1;s.replaceChildren(el("p",{},"変換を頼むと、ここに進み具合と受け取りボタンが出ます。"))}return}
 delete s.dataset.empty;const n=jobs.map(j=>{const k=JSON.stringify([j,local.get(j.id),[...(kept.get(j.id)?.keys()||[])]]),o=drawn.get(j.id);if(o?.k===k)return o.e;
  const pos=[...(o?.e.querySelectorAll(".pv,.files")||[])].map(x=>[x.scrollTop,x.scrollLeft]),open=o?[...o.e.querySelectorAll("details")].map(d=>d.open):null,e=slip(j);if(o&&o.state===j.state){e.querySelectorAll("details").forEach((d,i)=>{if(open[i]!=null)d.open=open[i]})}
  if(o&&o.state!==j.state)$("#say").textContent={running:`${j.title}の変換を始めました`,done:`${j.title}の変換が終わりました`,error:`${j.title}を変換できませんでした`}[j.state]||"";
  drawn.set(j.id,{k,e,state:j.state});if(o&&o.state===j.state)requestAnimationFrame(()=>e.querySelectorAll(".pv,.files").forEach((x,i)=>{if(pos[i])[x.scrollTop,x.scrollLeft]=pos[i]}));return e});
 if(n.length!==s.children.length||n.some((e,i)=>e!==s.children[i]))s.replaceChildren(...n)}
const dropped=new Set;      // 自分で消したもの
let lastLoad="";
function load(q){const run=q.reduce((a,x)=>a+x.running,0),wait=q.reduce((a,x)=>a+x.waiting,0),key=offline?"off":JSON.stringify(q);if(key===lastLoad)return;lastLoad=key;
 if(offline){$("#load").replaceChildren(el("p",{},"サーバーにつながりません。つながりしだい、自動で表示が戻ります。"));return}
 const line=(name,r,w)=>el("p",{},name+" ",el("b",{},r),"件を変換中、",el("b",{},w),"件が待ち");
 $("#load").replaceChildren(...(run+wait?q.map(x=>line(x.name,x.running,x.waiting)):[el("p",{},"いま待ちはありません。すぐに変換できます。")]))}
let timer,seq=0;
async function poll(){clearTimeout(timer);const me=++seq;let wait=5000;
 try{const d=await api("/api/state");if(me!==seq)return;offline=false;const ids=new Set(d.mine.map(j=>j.id));
  // サーバーから消えても、保存し直せるものと、受け取る前に消えたものは画面に残す
  jobs=[...d.mine,...jobs.filter(j=>!ids.has(j.id)&&!dropped.has(j.id)).map(j=>j.state==="received"||j.state==="gone"||j.state==="error"?j:{...j,state:"gone",preview:null,warnings:[],files:[]})];load(d.queue);slips();if(jobs.some(j=>j.state==="waiting"||j.state==="running"))wait=1000}catch{if(me!==seq)return;offline=true;load([])}
 timer=setTimeout(poll,wait)}
document.addEventListener("visibilitychange",()=>{if(!document.hidden)poll()});
(async()=>{for(;;){try{const d=await api("/api/tools");T=d.tools;L=d.limits;break}catch{offline=true;load([]);await new Promise(r=>setTimeout(r,3000))}}
 cur=T[0];$("#intro").textContent=`ファイルは社内のこのサーバーだけで処理します。預けたファイルは変換が終わるとすぐに消え、結果は受け取ると消えます。受け取らない結果も${L.keep}分で消えます。`;tabs();form();poll()})();
