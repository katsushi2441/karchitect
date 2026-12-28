/* 要件定義の仕事の画面（1.1.0）: 項目の確認・議事録の取り込み・版と確認・会社の設定 */
(() => {
  const st = { data: null, open: {}, intake: null, timer: 0 };
  const G = {
    business_flows: ["業務の流れ", (x) => (x.kind === "as_is" ? "今の業務：" : "変えたあと：") + x.name, (x) => x.steps.map((s, i) => `${i + 1}. ${s.actor}：${s.action}${s.output ? `〔${s.output}〕` : ""}${s.condition ? `（${s.condition}）` : ""}`).join("\n") + (x.problem ? `\n困りごと：${x.problem}` : "")],
    screens: ["画面・帳票", (x) => (x.kind === "screen" ? "画面：" : "帳票：") + x.name, (x) => [x.purpose, x.items.length ? "出る項目：" + x.items.join("、") : "", x.functional_ids.length ? "使う機能：" + x.functional_ids.join("、") : ""].filter(Boolean).join("\n")],
    functional_requirements: ["機能", (x) => `${x.id} ${x.title}`, (x) => [x.description, ...x.acceptance_criteria.map((a) => "・" + a)].filter(Boolean).join("\n")],
    open_questions: ["決まっていないこと", (x) => x.question, (x) => x.answer ? `${{ ai: "AIの仮の答え：", customer: "お客様の答え：", staff: "答え：" }[x.answered_by] || "答え："}${x.answer}` : ""],
    decisions: ["決めたこと", (x) => x.topic, (x) => x.decision],
    sequences: ["処理の順番", (x) => x.name, (x) => x.steps.map((s, i) => `${i + 1}. ${s.frm} → ${s.to}：${s.message}`).join("\n")],
    non_functional_requirements: ["速さ・安全など", (x) => x.category, (x) => x.requirement + (x.target ? `（目標：${x.target}）` : "")],
    integrations: ["外部とのつなぎ", (x) => x.name, (x) => x.purpose],
  };
  // 直す画面の欄。[名前, 見出し, 形]。lines は1行に1件、steps3 は「だれが｜何をする｜残る物｜分かれ道」
  const F = {
    business_flows: [["name", "名前", "text"], ["kind", "種類", { as_is: "今の業務", to_be: "変えたあとの業務" }], ["steps", "手順（1行に1つ。だれが｜何をする｜使う物・残る物｜分かれ道）", ["actor", "action", "output", "condition"]], ["problem", "困りごと", "text"]],
    screens: [["name", "名前", "text"], ["kind", "種類", { screen: "画面", report: "帳票" }], ["purpose", "何のため", "text"], ["users", "使う人（1行に1つ）", "lines"], ["items", "出る項目（1行に1つ）", "lines"], ["functional_ids", "使う機能の番号（1行に1つ。FR-001 など）", "lines"]],
    functional_requirements: [["title", "名前", "text"], ["description", "中身", "area"], ["priority", "優先度", { P0: "P0（はじめに要る）", P1: "P1", P2: "P2（あとでよい）" }], ["acceptance_criteria", "できたと言える条件（1行に1つ）", "lines"]],
    open_questions: [["question", "質問", "area"], ["importance", "重さ", { blocking: "先に決める", important: "大事", optional: "あとでもよい" }], ["answer", "答え（分かっているとき）", "area"]],
    decisions: [["topic", "何について", "text"], ["decision", "決めたこと", "area"], ["rationale", "理由", "area"]],
    sequences: [["name", "名前", "text"], ["steps", "順番（1行に1つ。だれから｜だれへ｜渡すもの・すること）", ["frm", "to", "message"]]],
    non_functional_requirements: [["category", "分類", "text"], ["requirement", "中身", "area"], ["target", "目標", "text"]],
    integrations: [["name", "名前", "text"], ["purpose", "何のため", "area"], ["protocol", "つなぎ方", "text"]],
  };
  const ST = { draft: "提案", proposed: "提案", confirmed: "確認済み", rejected: "採用しない", open: "未回答", answered: "回答あり", deferred: "あとで決める" };
  const e = escapeHtml, nl = (s) => e(s).replace(/\n/g, "<br>"), day = (s) => (s || "").slice(0, 16).replace("T", " ");
  const pid = () => state.current?.id;
  const url = (p) => `/api/projects/${pid()}${p}`;
  const send = (p, body, method = "POST") => api(url(p), { method, body: JSON.stringify(body ?? {}) });

  async function act(fn, reload = true) {
    try {
      const r = await fn();
      if (r && r.items && r.versions) st.data = r; else await load(false);
      draw();
      if (reload) await refresh();
      return r;
    } catch (err) { alert(err.message); return null; }
  }
  // 会話の側（プレビュー・完成度）も、いまの要件に合わせる
  async function refresh() { const id = pid(); const p = await api(`/api/projects/${id}`); if (pid() === id) { state.current = p; renderCurrent(); } }

  async function load(redraw = true) {
    if (!pid()) return;
    const id = pid(); const d = await api(url("/studio")).catch(() => null);
    if (id !== pid() || !d) return;
    st.data = d; if (redraw) draw();
  }
  window.studioLoad = load;

  function draw() { drawItems(); drawIntakes(); drawVersions(); }

  function drawItems() {
    const d = st.data; if (!d) return;
    const n = { all: 0, ok: 0 };
    for (const g of Object.keys(G)) if (g !== "open_questions") for (const x of d.items[g]) if (x.status !== "rejected") { n.all++; if (x.status === "confirmed") n.ok++; }
    const open = d.items.open_questions.filter((q) => q.status !== "answered" || q.answered_by === "ai").length;
    document.querySelector("#itemsView").innerHTML = `
      <div class="st-lead"><b>確認済み ${n.ok} / ${n.all}</b>　決まっていないこと ${open}件
        <p>AI が書いたものは、すべて「提案」です。「確認済み」は、人が押したときだけ付きます。</p>
        <div class="st-row"><button class="button primary" data-do="draft">業務の流れ・画面・順番をAIに下書きさせる</button>
        <span class="st-mut">きょうのAI ${d.ai.used}回${d.ai.limit ? ` / ${d.ai.limit}回` : ""}</span></div>
        ${d.flow_notes.length ? `<details><summary>議事録から拾った業務の話（${d.flow_notes.length}件・下書きの材料）</summary><ul>${d.flow_notes.map((x) => `<li>${e(x)}</li>`).join("")}</ul><button class="st-b" data-do="notes">この一覧を空にする</button></details>` : ""}</div>` +
      Object.entries(G).map(([g, [label, title, body]]) => `
      <section class="req-section"><h3>${label}<button class="st-b st-add" data-do="edit" data-g="${g}" data-k="">＋ 足す</button></h3>
      ${d.items[g].map((x) => `<div class="st-item s-${x.status}"><div class="st-top"><span class="st-tag">${ST[x.status]}</span><strong>${e(title(x))}</strong></div>
        <p>${nl(body(x))}</p>${x.source ? `<small>もと：${e(x.source)}</small>` : ""}
        <div class="st-row">${g === "open_questions" ? "" : x.status === "confirmed" ? `<button class="st-b" data-do="unconfirm" data-g="${g}" data-k="${e(x.key)}">確認を外す</button>` : `<button class="st-b ok" data-do="confirm" data-g="${g}" data-k="${e(x.key)}">確認済みにする</button>`}
        <button class="st-b" data-do="edit" data-g="${g}" data-k="${e(x.key)}">${g === "open_questions" ? "答える・直す" : "直す"}</button>
        ${g === "open_questions" ? (x.status === "open" ? `<button class="st-b" data-do="defer" data-g="${g}" data-k="${e(x.key)}">あとで決める</button>` : "") : g !== "decisions" && x.status !== "rejected" ? `<button class="st-b" data-do="reject" data-g="${g}" data-k="${e(x.key)}">採用しない</button>` : ""}
        <button class="st-b" data-do="remove" data-g="${g}" data-k="${e(x.key)}">消す</button></div></div>`).join("") || `<span class="tag">まだありません</span>`}</section>`).join("");
  }

  function drawIntakes() {
    const d = st.data; if (!d) return; const box = document.querySelector("#intakesView"); const keep = box.querySelector("#intakeText")?.value || "", keepT = box.querySelector("#intakeTitle")?.value || "";
    box.innerHTML = `
      <div class="req-section"><h3>議事録・文字起こしを取り込む</h3>
        <p class="st-mut">文章を貼るか、.txt・.vtt・.srt・.md を選んでください。AI が要望の候補に分け、元の発言が見つかったものだけを並べます。「入れる」を押すまで、要件には入りません。</p>
        <input id="intakeTitle" maxlength="80" placeholder="題名（例：12月1日の打ち合わせ）" value="${e(keepT)}"><textarea id="intakeText" rows="6" placeholder="ここに貼る">${e(keep)}</textarea>
        <div class="st-row"><label class="st-b">ファイルを選ぶ<input id="intakeFile" type="file" accept=".txt,.vtt,.srt,.md" hidden></label><button class="button primary" data-do="intake">読み取る</button></div></div>` +
      d.intakes.map((r) => `<div class="req-section"><h3>${e(r.title)}<span class="st-mut"> ${day(r.created_at)}・${r.chars.toLocaleString()}文字</span></h3>
        <p>${{ reading: `読み取り中… ${r.done} / ${r.total}`, stopped: `途中で止まりました（${r.done} / ${r.total}）${e(r.error)}`, done: "読み取り済み" }[r.status]}　未確認 ${r.pending}・入れた ${r.accepted}・入れない ${r.skipped}${r.dropped ? `<br><small>元の発言が見つからず、外した候補 ${r.dropped}件</small>` : ""}${r.flagged ? `<br><small>AIへの指示のように読める行を、${r.flagged}行 読ませずに外しました</small>` : ""}</p>
        <div class="st-row"><button class="st-b ok" data-do="showIntake" data-k="${r.id}">候補を見る</button>${r.status === "stopped" ? `<button class="st-b" data-do="resume" data-k="${r.id}">続きから読む</button>` : ""}<button class="st-b" data-do="dropIntake" data-k="${r.id}">記録を消す</button></div>
        ${st.intake && st.intake.id === r.id ? picks(st.intake) : ""}</div>`).join("");
    clearTimeout(st.timer);
    if (d.intakes.some((r) => r.status === "reading")) st.timer = setTimeout(async () => { if (st.intake) st.intake = await api(url(`/intakes/${st.intake.id}`)).catch(() => null); await load(); }, 4000);
  }
  const picks = (r) => {
    const p = r.items.filter((x) => x.state === "pending");
    return `<div class="st-picks">${p.length ? `<div class="st-row"><button class="st-b" data-do="pickAll">すべてに印</button><button class="button primary" data-do="pick">印を付けたものを要件に入れる</button><button class="st-b" data-do="skip">印を付けたものは入れない</button></div>` : "<p>まだ決めていない候補はありません。</p>"}
      ${p.map((x) => `<label class="st-pick"><input type="checkbox" value="${x.id}"><span><b>${e(r.kinds[x.kind])}</b>　${e(x.title)}${x.known ? '<em>もう要件にあります</em>' : ""}${x.detail ? `<br>${e(x.detail)}` : ""}<small>${x.speaker ? e(x.speaker) : ""}「${e(x.quote)}」</small></span></label>`).join("")}</div>`;
  };

  function drawVersions() {
    const d = st.data; if (!d) return; const rev = d.members.some((m) => m.role === "reviewer" && m.active);
    document.querySelector("#versionsView").innerHTML = `
      <div class="req-section"><h3>版を作る</h3><p class="st-mut">いまの内容を、変わらない形で残します。社内の確認が済んだ版だけが、お客様の画面に出ます。${d.versions.length ? (d.changed_since ? "<br><b>前の版から、変わったところがあります。</b>" : "<br>前の版から、変わっていません。") : ""}</p>
        <input id="verLabel" maxlength="60" placeholder="版の名前（例：初回のご確認用）"><input id="verNote" maxlength="300" placeholder="変えたところ（改版の記録に載ります）">
        <div class="st-row"><button class="button primary" data-do="version">この内容で版を作る</button>${d.versions.length && d.changed_since ? '<button class="st-b" data-do="diff" data-k="0">前の版との違い</button>' : ""}</div></div>` +
      d.versions.map((v) => `<div class="req-section"><h3>第${v.no}版 ${e(v.label)}<span class="st-tag v-${v.status}">${v.status_label}</span></h3>
        <p class="st-mut">${day(v.created_at)} ${e(v.created_by)}${v.approved_by ? `<br>社内の確認：${e(v.approved_by)} ${day(v.approved_at)} ${e(v.approve_note)}` : ""}${v.confirmed_at ? `<br>お客様の確認：${e(v.confirmed_by)} ${day(v.confirmed_at)}` : ""}<br>内容の印：${v.digest.slice(0, 16)}</p>
        <div class="st-row">${v.status === "review" ? (rev ? '<span class="st-mut">確認者の画面で、確認を待っています</span>' : `<button class="st-b ok" data-do="approve" data-k="${v.no}">自分で確認して、お客様に出せるようにする</button>`) : ""}
          <button class="st-b" data-do="diff" data-k="${v.no}">前の版との違い</button><button class="st-b" data-do="file" data-k="${v.no}" data-f="staff.docx">Word（社内用）</button><button class="st-b" data-do="file" data-k="${v.no}" data-f="customer.docx">Word（お客様用）</button><button class="st-b" data-do="file" data-k="${v.no}" data-f="customer.pdf">PDF（お客様用）</button></div>
        ${v.responses.length ? `<details ${v.unapplied ? "open" : ""}><summary>お客様の返事 ${v.responses.length}件（まだ反映していないもの ${v.unapplied}件）</summary>${v.unapplied ? `<button class="button primary" data-do="apply" data-k="${v.no}">要件に反映する</button>` : ""}<ul>${v.responses.map((a) => `<li><b>${{ ok: "これでよい", ng: "直してほしい", answer: "答え" }[a.verdict]}</b> ${e(a.item_title)}${a.comment ? `<br>「${nl(a.comment)}」` : ""} <small>${e(a.who)} ${day(a.at)}</small></li>`).join("")}</ul></details>` : ""}</div>`).join("") + `
      <div class="req-section"><h3>お客様・確認者のリンク</h3><p class="st-mut">お客様は、確認の済んだ版を見て、1つずつ「これでよい」か「直してほしい」を返します。社内のメモ・リスクの見立て・元の発言は、お客様には出ません。リンクを知っている人は、だれでも開けます。渡す相手を間違えないでください。</p>
        <div class="st-row"><select id="memRole"><option value="customer">お客様</option><option value="reviewer">社内の確認者</option></select><input id="memName" maxlength="60" placeholder="お名前"><select id="memDays"><option value="14">14日</option><option value="30" selected>30日</option><option value="90">90日</option></select><button class="button primary" data-do="member">リンクを作る</button></div>
        <div id="memLink"></div>${d.members.map((m) => `<div class="st-item"><b>${m.role === "customer" ? "お客様" : "確認者"}</b> ${e(m.name)}　${m.active ? `${m.expires_on}まで` : "止めてあります"}${m.last_at ? `・最後に開いた ${day(m.last_at)}` : "・まだ開いていません"} ${m.active ? `<button class="st-b" data-do="stop" data-k="${m.id}">止める</button>` : ""}</div>`).join("")}</div>
      <div class="req-section"><h3>記録</h3><ul class="st-log">${d.events.map((x) => `<li><small>${day(x.at)}</small> ${e(x.who)}　${e(x.action)}　${e(x.detail)}</li>`).join("") || "<li>まだありません</li>"}</ul></div>
      <div class="req-section"><h3>この案件を消す</h3><p class="st-mut">会話・議事録・版・お客様の返事・添付した資料を、すべて消します。元に戻せません。</p><button class="st-b" data-do="delete">案件を消す</button></div>`;
    if (st.link) document.querySelector("#memLink").innerHTML = `<p class="st-link">このリンクが見えるのは、いまだけです。控えてから、渡してください。<br><input readonly value="${e(st.link)}"></p>`;
  }

  function dialog(html) { const dlg = document.querySelector("#studioDialog"); dlg.innerHTML = html; dlg.showModal(); return dlg; }
  const close = '<button type="button" class="button secondary" data-close>閉じる</button>';

  function edit(g, k) {
    const x = st.data.items[g].find((y) => y.key === k) || {};
    const val = (f, t) => { const v = x[f]; if (Array.isArray(t)) return (v || []).map((s) => t.map((c) => s[c] || "").join("｜").replace(/｜+$/, "")).join("\n"); return t === "lines" ? (v || []).join("\n") : v || ""; };
    const dlg = dialog(`<form><h2>${G[g][0]}を${k ? "直す" : "足す"}</h2>${F[g].map(([f, l, t]) => `<label>${l}${typeof t === "string" && t === "text" ? `<input name="${f}" value="${e(val(f, t))}">` : !Array.isArray(t) && typeof t === "object" ? `<select name="${f}">${Object.entries(t).map(([a, b]) => `<option value="${a}" ${x[f] === a ? "selected" : ""}>${b}</option>`).join("")}</select>` : `<textarea name="${f}" rows="${t === "area" ? 3 : 6}">${e(val(f, t))}</textarea>`}</label>`).join("")}
      ${g === "open_questions" ? "" : "<p>直すと「提案」に戻ります。中身が変わったので、もう一度確かめるためです。</p>"}<div class="dialog-actions">${close}<button class="button primary">保存する</button></div></form>`);
    dlg.querySelector("form").addEventListener("submit", async (ev) => {
      ev.preventDefault(); const values = {}; const fd = new FormData(ev.target);
      for (const [f, , t] of F[g]) { const v = String(fd.get(f) ?? ""); const ls = v.split("\n").map((s) => s.trim()).filter(Boolean); values[f] = t === "lines" ? ls : Array.isArray(t) ? ls.map((s) => { const c = s.split(/[｜|]/).map((q) => q.trim()); return Object.fromEntries(t.map((n, i) => [n, c[i] || ""])); }) : v.trim(); }
      if (await act(() => send("/item", { group: g, key: k, values }))) dlg.close();
    });
  }

  const DO = {
    draft: (b) => { b.disabled = true; b.textContent = "AIが下書きしています（数分かかります）…"; return act(() => send("/draft")).then((r) => { const h = (r || {}).held || []; if (h.length) dialog(`<h2>AIに渡さなかった文</h2><p>作る人やAIへの頼みごとのように読める文は、下書きの材料から外しました。本当に要るものなら、機能か画面として足してください。</p><ul>${h.map((x) => `<li>${e(x)}</li>`).join("")}</ul><div class="dialog-actions">${close}</div>`); return r; }); },
    notes: () => confirm("業務の話の一覧を空にしますか？（議事録そのものは残ります）") && act(() => send("/flow-notes/clear")),
    edit: (b) => edit(b.dataset.g, b.dataset.k),
    intake: async (b) => {
      const title = document.querySelector("#intakeTitle").value.trim(), text = document.querySelector("#intakeText").value;
      if (!title || !text.trim()) return alert("題名と中身を入れてください。");
      b.disabled = true; const r = await act(() => send("/intakes", { title, text }), false);
      if (r) { document.querySelector("#intakeText").value = ""; document.querySelector("#intakeTitle").value = ""; st.intake = await api(url(`/intakes/${r.id}`)); await load(); } else b.disabled = false;
    },
    showIntake: async (b) => { st.intake = st.intake?.id === b.dataset.k ? null : await api(url(`/intakes/${b.dataset.k}`)); drawIntakes(); },
    resume: (b) => act(() => send(`/intakes/${b.dataset.k}/resume`), false),
    dropIntake: (b) => confirm("取り込んだ文と、まだ入れていない候補を消しますか？（もう要件に入れたものは残ります）") && act(() => { st.intake = null; return api(url(`/intakes/${b.dataset.k}`), { method: "DELETE" }); }),
    pickAll: () => document.querySelectorAll(".st-pick input").forEach((i) => { i.checked = true; }),
    pick: () => pick("accept"), skip: () => pick("skip"),
    version: () => act(() => send("/versions", { label: document.querySelector("#verLabel").value, note: document.querySelector("#verNote").value }), false),
    approve: (b) => { const note = prompt("確かめたことを、ひとこと残せます（空でもかまいません）", ""); return note !== null && act(() => send(`/versions/${b.dataset.k}/decide`, { ok: true, note }), false); },
    apply: (b) => act(() => send(`/versions/${b.dataset.k}/apply`)).then((r) => r && alert(`確認済み ${r.applied.confirmed}件・答え ${r.applied.answered}件・ご指摘 ${r.applied.questions}件を反映しました。${r.applied.changed ? `\n版のあとで中身が変わっていた ${r.applied.changed}件は、確認済みにしていません。` : ""}`)),
    diff: async (b) => { const r = await api(url(`/versions/${b.dataset.k}/diff`)).catch((x) => alert(x.message)); if (r) dialog(`<form><h2>${r.base ? `第${r.base}版` : "はじめ"}との違い（${r.changes.length}件）</h2>${changes(r.changes)}<div class="dialog-actions">${close}</div></form>`); },
    file: (b) => gatedExport(url(`/versions/${b.dataset.k}/${b.dataset.f}`), `${state.current.name}-第${b.dataset.k}版.${b.dataset.f.split(".")[1]}`),
    member: async () => {
      const name = document.querySelector("#memName").value.trim(); if (!name) return alert("お名前を入れてください。");
      const r = await act(() => send("/members", { role: document.querySelector("#memRole").value, name, days: Number(document.querySelector("#memDays").value) }), false);
      if (r) { const g = window.KARCHITECT_GATEWAY; st.link = new URL(g ? `${g}?share=1#${r.token}` : `/share#${r.token}`, location.href).href; drawVersions(); }
    },
    stop: (b) => confirm("このリンクを止めますか？") && act(() => send(`/members/${b.dataset.k}/stop`), false),
    delete: async () => { const name = prompt("すべて消します。元に戻せません。\n消すときは、プロジェクト名をそのまま入れてください。", ""); if (!name) return; try { await send("/delete", { name }); state.current = null; location.reload(); } catch (x) { alert(x.message); } },
  };
  for (const a of ["confirm", "unconfirm", "reject", "remove", "defer"]) DO[a] = (b) => (a !== "remove" || confirm("この項目を消しますか？")) && act(() => send("/item", { group: b.dataset.g, key: b.dataset.k, action: a }));
  const changes = (cs) => cs.map((c) => `<div class="st-item"><span class="st-tag">${c.change}</span> <b>${e(c.group)}</b>　${e(c.title)}${c.before ? `<p class="d-old">${nl(c.before)}</p>` : ""}${c.after ? `<p class="d-new">${nl(c.after)}</p>` : ""}</div>`).join("") || "<p>違いはありません。</p>";
  async function pick(kind) {
    const ids = [...document.querySelectorAll(".st-pick input:checked")].map((i) => Number(i.value)); if (!ids.length) return alert("印を付けてください。");
    const id = st.intake.id; if (await act(() => send(`/intakes/${id}/pick`, { [kind]: ids }))) { st.intake = await api(url(`/intakes/${id}`)); drawIntakes(); }
  }

  async function settings() {
    const p = await api("/api/profile").catch((x) => alert(x.message)); if (!p) return; let logo = null;
    const dlg = dialog(`<form><h2>会社の設定</h2><p>設計書の表紙と、お客様の画面に出ます。</p>${[["company", "会社名"], ["person", "担当のお名前"], ["address", "住所"], ["contact", "連絡先"]].map(([k, l]) => `<label>${l}<input name="${k}" value="${e(p[k])}"></label>`).join("")}
      <label>色<input name="color" type="color" value="${e(p.color)}"></label><label>表紙に添える文<textarea name="note" rows="3">${e(p.note)}</textarea></label>
      <label>ロゴ（PNG か JPEG・400KBまで）<input type="file" id="logoFile" accept="image/png,image/jpeg"></label><div id="logoNow">${p.logo ? `<img src="${e(p.logo)}" alt="いまのロゴ" style="height:40px"> <button type="button" class="st-b" id="logoOff">外す</button>` : ""}</div>
      <div class="dialog-actions">${close}<button class="button primary">保存する</button></div></form>`);
    dlg.querySelector("#logoFile").addEventListener("change", (ev) => { const f = ev.target.files[0]; if (!f) return; const r = new FileReader(); r.onload = () => { logo = r.result; }; r.readAsDataURL(f); });
    dlg.querySelector("#logoOff")?.addEventListener("click", () => { logo = ""; dlg.querySelector("#logoNow").textContent = "保存すると、ロゴを外します。"; });
    dlg.querySelector("form").addEventListener("submit", async (ev) => { ev.preventDefault(); const b = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => typeof v === "string")); if (logo !== null) b.logo = logo; try { await api("/api/profile", { method: "PUT", body: JSON.stringify(b) }); dlg.close(); if (pid()) await refresh(); } catch (x) { alert(x.message); } });
  }

  document.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-close]")) return ev.target.closest("dialog").close();
    const b = ev.target.closest("[data-do]"); if (b && DO[b.dataset.do]) DO[b.dataset.do](b);
  });
  document.addEventListener("change", async (ev) => {
    if (ev.target.id !== "intakeFile") return; const f = ev.target.files[0]; if (!f) return; const buf = await f.arrayBuffer(); let t;
    try { t = new TextDecoder("utf-8", { fatal: true }).decode(buf); } catch (_) { t = new TextDecoder("shift_jis").decode(buf); }
    document.querySelector("#intakeText").value = t; const ti = document.querySelector("#intakeTitle"); if (!ti.value) ti.value = f.name.replace(/\.[^.]+$/, "").slice(0, 80);
  });
  document.querySelector("#settingsButton")?.addEventListener("click", settings);
  // プロジェクトを切り替えたら読み直す。同じプロジェクトの描き直しでは、入力中の欄を消さない
  let shown = "";
  window.studioRender = () => { if (pid() !== shown) { shown = pid(); st.data = st.intake = null; st.link = ""; load(); } else if (st.data && st.data.revision !== state.current.requirements.revision) load(); };
})();
