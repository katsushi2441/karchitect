/* お客様・確認者の画面。鍵は URL の # のうしろに置き、サーバーの記録に残らないようにヘッダーで送る */
(() => {
  const key = location.hash.slice(1), gw = window.KARCHITECT_GATEWAY || "", $ = (s) => document.querySelector(s);
  const e = (v = "") => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[c]));
  const u = (p) => (gw ? `${gw}?share_api=${encodeURIComponent(p)}` : p);
  let d = null, draft = {};
  async function call(p, body) {
    const r = await fetch(u(p), { method: body ? "POST" : "GET", headers: { "X-KArchitect-Share": key, ...(body ? { "Content-Type": "application/json" } : {}) }, body: body ? JSON.stringify(body) : undefined });
    if (!r.ok) { let m = `エラー ${r.status}`; try { m = (await r.json()).detail || m; } catch (_) {} throw new Error(m); }
    return r;
  }
  async function load(no) { try { d = await (await call(`/api/share${no ? `?no=${no}` : ""}`)).json(); draft = {}; draw(); } catch (x) { $("#head").innerHTML = "<h1>開けませんでした</h1>"; $("#main").innerHTML = `<p class="err">${e(x.message)}</p>`; } }
  const V = { ok: "これでよい", ng: "直してほしい", answer: "お答え" };
  function draw() {
    const v = d.version, c = d.role === "customer"; document.documentElement.style.setProperty("--c", /^#[0-9a-f]{6}$/i.test(d.company.color) ? d.company.color : "#0b7285"); document.title = `${d.project} ${c ? "要件のご確認" : "社内の確認"}`;
    $("#head").innerHTML = `${d.logo ? `<img src="${e(d.logo)}" alt="">` : ""}<span class="mut">${e([d.company.company, d.company.person, d.company.contact].filter(Boolean).join("　"))}</span><h1>${e(d.project)}　${c ? "要件のご確認" : "社内の確認"}</h1><span class="mut">${e(d.name)} 様　この画面は ${e(d.expires_on)} まで開けます</span>`;
    if (!v) { $("#main").innerHTML = "<p>まだ、見ていただく版がありません。用意ができましたら、担当からご連絡します。</p>"; return; }
    const can = c && v.status === "approved" && v.latest, groups = [...new Set(d.items.map((x) => x.group))], q = d.items.filter((x) => x.ask === "answer");
    const at = (x) => draft[x.key] || d.answers[x.key] || {};
    const card = (x) => { const a = at(x); return `<div class="card" data-key="${e(x.key)}"><span class="tag">${e(x.group)}</span><span class="tag">${e(x.status)}</span>${x.blocking ? '<span class="tag">先に決めたいこと</span>' : ""}<h3>${e(x.title)}</h3>${x.body ? `<p>${e(x.body)}</p>` : ""}
      ${can ? (x.ask === "answer" ? `<textarea rows="2" maxlength="1000" placeholder="お答えを書いてください">${e(a.comment || "")}</textarea>` : `<div><button data-v="ok" class="${a.verdict === "ok" ? "on" : ""}">これでよい</button><button data-v="ng" class="${a.verdict === "ng" ? "on" : ""}">直してほしい</button></div>${a.verdict === "ng" ? `<textarea rows="2" maxlength="1000" placeholder="どう直してほしいかを書いてください">${e(a.comment || "")}</textarea>` : ""}`) : a.verdict ? `<p class="mut">${V[a.verdict]}${a.comment ? `「${e(a.comment)}」` : ""}（${e(a.who)}）</p>` : ""}</div>`; };
    const ok = d.items.filter((x) => x.ask === "ok" && at(x).verdict === "ok").length, all = d.items.filter((x) => x.ask === "ok").length;
    $("#main").innerHTML = `<div class="card"><h3>第${v.no}版　${e(v.label)}　<span class="tag">${e(v.status_label)}</span></h3>${v.note ? `<p>${e(v.note)}</p>` : ""}${v.approve_note ? `<p class="mut">確認のメモ：${e(v.approve_note)}</p>` : ""}${v.confirmed_at ? `<p>${e(v.confirmed_by)} 様が ${e(v.confirmed_at.slice(0, 10))} に確認されました。</p>` : ""}
      ${d.versions.length > 1 ? `<select id="ver">${d.versions.map((x) => `<option value="${x.no}" ${x.no === v.no ? "selected" : ""}>第${x.no}版 ${e(x.label)}</option>`).join("")}</select>` : ""}
      <div><button data-f="html">設計書を開く</button><button data-f="pdf">PDF</button><button data-f="docx">Word</button></div>${can ? `<p class="mut">1つずつ「これでよい」か「直してほしい」を選んでください。途中で送って、あとから続けられます。</p>` : ""}</div><div id="doc"></div>
      ${d.previous ? `<details class="card" ${d.changes.length ? "open" : ""}><summary>第${d.previous}版からの違い（${d.changes.length}件）</summary>${d.changes.map((x) => `<div class="card"><span class="tag">${e(x.change)}</span><b>${e(x.group)}</b>　${e(x.title)}${x.before ? `<p class="old">${e(x.before)}</p>` : ""}${x.after ? `<p class="new">${e(x.after)}</p>` : ""}</div>`).join("")}</details>` : ""}
      ${q.length ? `<h2>教えていただきたいこと（${q.length}件）</h2>${q.map(card).join("")}` : ""}${groups.filter((g) => d.items.some((x) => x.group === g && x.ask === "ok")).map((g) => `<h2>${e(g)}</h2>${d.items.filter((x) => x.group === g && x.ask === "ok").map(card).join("")}`).join("")}
      ${can ? `<div class="bar"><span id="cnt">これでよい ${ok} / ${all}</span>　<button id="save" class="main">返事を送る</button><button id="fin">この版で確認しました</button><span id="msg"></span></div>` : ""}
      ${!c && v.status === "review" ? `<div class="card"><h3>社内の確認</h3><textarea id="note" rows="3" maxlength="500" placeholder="確かめたこと。差し戻すときは、直してほしいところ"></textarea><button id="yes" class="main">確認した（お客様に出してよい）</button><button id="no">差し戻す</button><span id="msg"></span></div>` : ""}`;
  }
  const say = (t, bad) => { const m = $("#msg"); if (m) { m.textContent = t; m.className = bad ? "err" : "mut"; } };
  function gather() {      // 画面の欄にある文を拾う
    document.querySelectorAll(".card[data-key]").forEach((k) => { const t = k.querySelector("textarea"); if (!t) return; const x = d.items.find((i) => i.key === k.dataset.key), old = d.answers[x.key] || {}, v = t.value.trim();
      if (x.ask === "answer") { if (v !== (old.comment || "")) draft[x.key] = v ? { verdict: "answer", comment: v } : { verdict: "clear", comment: "" }; } else draft[x.key] = { verdict: "ng", comment: v }; });
    return Object.entries(draft).map(([k, a]) => ({ key: k, verdict: a.verdict, comment: a.comment || "" }));
  }
  async function submit(finish) { const answers = gather(); if (!answers.length && !finish) return say("まだ、選んだものがありません。", true); say("送っています…"); try { d = await (await call(`/api/share/answers/${d.version.no}`, { answers, finish })).json(); draft = {}; draw(); say(finish ? "" : "送りました。"); } catch (x) { say(x.message, true); } }
  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    if (b.dataset.v) { gather(); const k = b.closest(".card").dataset.key; draft[k] = { verdict: b.dataset.v, comment: draft[k]?.comment || "" }; const y = scrollY; draw(); scrollTo(0, y); }
    else if (b.dataset.f) { b.disabled = true; try { const r = await call(`/api/share/document/${d.version.no}.${b.dataset.f}`);
        if (b.dataset.f === "html") { const f = document.createElement("iframe"); f.setAttribute("sandbox", ""); f.srcdoc = await r.text(); $("#doc").replaceChildren(f); }
        else { const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = `${d.project}-第${d.version.no}版.${b.dataset.f}`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); } } catch (x) { alert(x.message); } b.disabled = false; }
    else if (b.id === "save") submit(false);
    else if (b.id === "fin") { if (confirm(`第${d.version.no}版の内容を確認した、と記録します。よろしいですか？`)) submit(true); }
    else if (b.id === "yes" || b.id === "no") { try { d = await (await call(`/api/share/decide/${d.version.no}`, { ok: b.id === "yes", note: $("#note").value })).json(); draw(); } catch (x) { say(x.message, true); } }
  });
  document.addEventListener("change", (ev) => { if (ev.target.id === "ver") load(ev.target.value); });
  load();
})();
