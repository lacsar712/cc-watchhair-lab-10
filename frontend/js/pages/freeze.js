/* 钟表游丝校准台 · 静置只读窗附页（watchhair-10） */
(function () {
  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function lampChip(lamp) {
    if (!lamp) return "";
    const cls = lamp.lamp === "green" ? "ok" : lamp.lamp === "red" ? "warn" : "";
    const label = lamp.lamp === "green" ? "账实相符" : lamp.lamp === "red" ? "挂红" : "无窗";
    return `<span class="chip ${cls}"><span class="lamp-dot ${lamp.lamp || "off"}"></span>${label}</span>`;
  }

  function renderRec(rec) {
    const sum = document.getElementById("rec-summary");
    sum.className = "reason-box " + (rec.ok ? "ok" : "err");
    sum.innerHTML = `<strong>${esc(rec.summary_zh)}</strong>`;
    const a = rec.accounts || {};
    const cards = [
      ["裸完成条数", a.completed_raw], ["绑窗正式完成", a.completed_bound],
      ["完成未绑窗(红)", a.completed_unbound], ["只读窗头", a.window_heads],
      ["窗行总数", a.window_rows], ["旁路凭证", a.intent_count], ["归档记录", a.archive_count],
    ];
    document.getElementById("accounts").innerHTML = cards.map(([k, v]) =>
      `<div class="acct"><span class="acct-num ${k.includes("红") && v ? "red" : ""}">${esc(v)}</span><span class="muted">${k}</span></div>`
    ).join("");
    document.getElementById("rec-json").textContent = JSON.stringify(rec, null, 2);

    const redSections = [];
    if (rec.red_windowless_completed?.length) {
      redSections.push(`<h3>完成有、窗无（装校链路假绿）</h3><table><thead><tr><th>bal_id</th><th>bal_no</th><th>hair_no</th><th>状态</th><th>拒因</th></tr></thead><tbody>` +
        rec.red_windowless_completed.map(r => `<tr><td>${esc(r.bal_id)}</td><td><strong>${esc(r.bal_no)}</strong></td><td>${esc(r.hair_no || "")}</td><td>${esc(r.status)}</td><td class="red-text">${esc(r.reason)}</td></tr>`).join("") + `</tbody></table>`);
    }
    if (rec.red_orphan_window?.length) {
      redSections.push(`<h3>窗有、完成无（账实倒挂）</h3><table><thead><tr><th>窗号</th><th>bal_no</th><th>balance_status</th></tr></thead><tbody>` +
        rec.red_orphan_window.map(r => `<tr><td class="mono">${esc(r.window_no)}</td><td>${esc(r.bal_no)}</td><td>${esc(r.balance_status || "缺失")}</td></tr>`).join("") + `</tbody></table>`);
    }
    if (rec.red_empty_window?.length) {
      redSections.push(`<h3>空窗（窗行零行）</h3><table><thead><tr><th>窗号</th><th>bal_no</th><th>seq_count</th></tr></thead><tbody>` +
        rec.red_empty_window.map(r => `<tr><td class="mono">${esc(r.window_no)}</td><td>${esc(r.bal_no)}</td><td>${esc(r.seq_count)}</td></tr>`).join("") + `</tbody></table>`);
    }
    if (rec.duplicate_windows?.length) {
      redSections.push(`<h3>重复窗</h3><pre class="mono red-text">${esc(JSON.stringify(rec.duplicate_windows, null, 2))}</pre>`);
    }
    document.getElementById("red-box").innerHTML = redSections.length
      ? `<div class="red-list">${redSections.join("")}</div>`
      : '<p class="chip ok">无红账：完成态与只读窗全部捆死。</p>';
  }

  function renderWindows(items) {
    document.getElementById("win-count").textContent = `${items.length} 个窗`;
    const box = document.getElementById("windows-box");
    if (!items.length) { box.innerHTML = '<p class="muted">只读窗零行：尚无完成落账冻窗。</p>'; return; }
    box.innerHTML = items.map(w => `
      <details class="window-detail" ${w.lamp && w.lamp.lamp === "red" ? "open" : ""}>
        <summary>
          <span class="mono">${esc(w.window_no)}</span>
          <strong>${esc(w.bal_no)}</strong>
          <span class="muted">游丝 ${esc(w.hair_no || "")}</span>
          <span class="chip">${w.seq_count} 行</span>
          ${lampChip(w.lamp)}
          <span class="muted">${esc(w.frozen_at)}</span>
        </summary>
        <table><thead><tr><th>seq</th><th>reading</th><th>unit</th><th>frozen_at</th></tr></thead><tbody>
          ${(w.rows || []).map(r => `<tr><td>${esc(r.seq_no)}</td><td>${esc(r.reading)}</td><td>${esc(r.unit)}</td><td class="muted">${esc(r.frozen_at)}</td></tr>`).join("")}
        </tbody></table>
      </details>`).join("");
  }

  function renderIntents(items) {
    const box = document.getElementById("intents-box");
    if (!items.length) { box.innerHTML = '<p class="muted">暂无旁路凭证。</p>'; return; }
    box.innerHTML = "<table><thead><tr><th>凭证号</th><th>bal_no</th><th>类型</th><th>裁决</th><th>原因</th><th>actor</th><th>时间</th></tr></thead><tbody>" +
      items.map(i => `<tr>
        <td class="mono">${esc(i.intent_no)}</td><td>${esc(i.bal_no || "")}</td><td>${esc(i.kind)}</td>
        <td><span class="chip ${i.verdict === "promoted" ? "ok" : "warn"}">${esc(i.verdict)}</span></td>
        <td class="red-text">${esc(i.reason || "")}</td><td>${esc(i.actor || "")}</td><td class="muted">${esc(i.created_at)}</td>
      </tr>`).join("") + "</tbody></table>";
  }

  function renderArchive(items) {
    const box = document.getElementById("archive-box");
    if (!items.length) { box.innerHTML = '<p class="muted">归档层为空。</p>'; return; }
    box.innerHTML = "<table><thead><tr><th>归档号</th><th>bal_no</th><th>类型</th><th>原因</th><th>快照</th><th>时间</th></tr></thead><tbody>" +
      items.map(a => `<tr>
        <td class="mono">${esc(a.archive_no)}</td><td>${esc(a.bal_no || "")}</td><td><span class="chip">${esc(a.kind)}</span></td>
        <td>${esc(a.reason || "")}</td><td><details><summary>payload</summary><pre class="mono">${esc(a.payload)}</pre></details></td>
        <td class="muted">${esc(a.created_at)}</td>
      </tr>`).join("") + "</tbody></table>";
  }

  async function refresh() {
    const [rec, wins, intents, archive] = await Promise.all([
      WH.get("/api/freeze/reconcile"),
      WH.get("/api/freeze/windows"),
      WH.get("/api/freeze/intents"),
      WH.get("/api/freeze/archive"),
    ]);
    renderRec(rec);
    renderWindows(wins.items || []);
    renderIntents(intents.items || []);
    renderArchive(archive.items || []);
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch(e => WH.flash(e, true));
    const sweep = document.getElementById("btn-sweep");
    sweep.onclick = async () => {
      try {
        const data = await WH.post("/api/freeze/archive-sweep", {});
        WH.flash(`已把 ${data.moved} 组未冻序列沉入归档层`, false);
        await refresh();
      } catch (e) { WH.flash(e, true); }
    };
  }

  async function start() {
    bind();
    try { await WH.boot("静置只读窗附页"); await refresh(); }
    catch (e) { WH.flash(e, true); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
