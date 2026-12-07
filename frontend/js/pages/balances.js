/* 钟表游丝校准台 · 摆轮装校（watchhair-10：完成态 × 静置只读窗捆死） */
(function () {
  const api = "/api/balances";
  const title = "摆轮装校";
  let rows = [];
  let role = "dispatcher";

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function lampChip(lamp) {
    if (!lamp) return '<span class="chip">—</span>';
    const cls = lamp.lamp === "green" ? "ok" : lamp.lamp === "red" ? "warn" : "";
    const label = lamp.lamp === "green" ? "完成徽亮 · 窗已冻"
      : lamp.lamp === "red" ? "窗灯红 · 拒入"
      : lamp.lamp === "missing" ? "记录缺失" : "完成徽不亮 · 无窗";
    return `<span class="chip ${cls}"><span class="lamp-dot ${lamp.lamp || "off"}"></span>${label}</span>`;
  }

  function reasonBox(html, kind) {
    const el = document.getElementById("freeze-detail");
    if (!el) return;
    el.className = "reason-box " + (kind === "err" ? "err" : kind === "ok" ? "ok" : "muted");
    el.innerHTML = html;
  }

  async function loadDetail(id) {
    try {
      const d = await WH.get(`/api/balances/${encodeURIComponent(id)}/freeze`);
      const w = d.window;
      const reject = d.last_reject
        ? `<div class="reject-line"><strong>拒因留痕：</strong>${esc(d.last_reject.reason)}<br/><span class="muted">凭证 ${esc(d.last_reject.intent_no)} · ${esc(d.last_reject.verdict)} · ${esc(d.last_reject.created_at)}</span></div>`
        : "";
      const win = w
        ? `<div><strong>只读窗 ${esc(w.window_no)}</strong>（${w.seq_count} 行，${esc(w.status)}，冻结于 ${esc(w.frozen_at)}）<div class="seq-chips">${w.rows.map(r => `<span class="chip">${esc(r.seq_no)}# ${esc(r.reading)}</span>`).join("")}</div></div>`
        : '<div class="muted">只读窗：零行（未落冻）</div>';
      reasonBox(
        `<div class="kv"><span>摆轮 #${esc(d.item.id)} ${esc(d.item.bal_no)} · 状态 <strong>${esc(d.item.status)}</strong> · 游丝 ${esc(d.item.hair_no || "")}</span> ${lampChip(d.lamp)}</div>` +
        `<div class="reject-line">${esc(d.lamp.reason)}</div>${win}${reject}`,
        d.lamp.ok ? "ok" : (d.lamp.lamp === "red" ? "err" : ""),
      );
      return d;
    } catch (e) {
      reasonBox(`详情加载失败：${esc(e.message || e)}`, "err");
      return null;
    }
  }

  function renderBalanceTable() {
    const el = document.getElementById("balance-table");
    if (!rows.length) { el.innerHTML = '<p class="muted">暂无摆轮记录</p>'; return; }
    const canWrite = role === "dispatcher";
    el.innerHTML = "<table><thead><tr>" +
      ["ID", "bal_no", "hair_no", "振幅", "状态", "完成徽 / 窗灯", "窗行", "操作"].map(h => `<th>${h}</th>`).join("") +
      "</tr></thead><tbody>" +
      rows.map(r => {
        const lamp = r.__lamp || { lamp: "off", ok: false, reason: "未完成且无只读窗" };
        const winRows = r.__window ? r.__window.seq_count : 0;
        return `<tr data-id="${r.id}">
          <td>${esc(r.id)}</td>
          <td>${esc(r.bal_no)}</td>
          <td>${esc(r.hair_no || "")}</td>
          <td>${esc(r.amp_deg)}</td>
          <td><span class="chip">${esc(r.status)}</span></td>
          <td>${lampChip(lamp)}<div class="muted lamp-reason">${esc(lamp.reason || "")}</div></td>
          <td>${winRows}</td>
          <td class="row-actions">
            <button type="button" class="mini-btn" data-act="detail" data-id="${r.id}">详情/拒因</button>
            <button type="button" class="mini-btn primary" data-act="complete" data-id="${r.id}" ${canWrite ? "" : "disabled"}>点完成</button>
          </td>
        </tr>`;
      }).join("") + "</tbody></table>";
    el.querySelectorAll("button[data-act]").forEach(btn => {
      btn.onclick = async () => {
        const id = btn.dataset.id;
        const key = document.getElementById("complete-key");
        if (btn.dataset.act === "detail") { await loadDetail(id); return; }
        key.value = id;
        key.closest("section").scrollIntoView({ behavior: "smooth", block: "start" });
        document.getElementById("rest-readings").focus();
        document.getElementById("complete-form").requestSubmit();
      };
    });
  }

  function renderWindows(windows, rec) {
    const el = document.getElementById("window-table");
    if (el) {
      if (!windows.length) {
        el.innerHTML = '<p class="muted">只读窗零个：完成未落冻时附页无窗行。</p>';
      } else {
        el.innerHTML = "<table><thead><tr>" +
          ["窗号", "摆轮", "游丝批", "序列", "行数", "冻结时间", "窗灯"].map(h => `<th>${h}</th>`).join("") +
          "</tr></thead><tbody>" +
          windows.map(w => `<tr>
            <td class="mono">${esc(w.window_no)}</td>
            <td>${esc(w.bal_no)}</td>
            <td>${esc(w.hair_no || "")}</td>
            <td><div class="seq-chips">${(w.rows || []).map(r => `<span class="chip">${esc(r.reading)}</span>`).join("")}</div></td>
            <td>${esc(w.seq_count)}</td>
            <td class="muted">${esc(w.frozen_at)}</td>
            <td>${lampChip(w.lamp)}</td>
          </tr>`).join("") + "</tbody></table>";
      }
    }
    const box = document.getElementById("reconcile-box");
    if (box && rec) box.textContent = JSON.stringify(rec, null, 2);
    const state = document.getElementById("bind-state");
    if (state && rec) {
      state.className = "chip " + (rec.ok ? "ok" : "warn");
      state.textContent = rec.ok ? "账实相符 · 无红账" : `挂红 ${(rec.red_windowless_completed || []).length + (rec.red_orphan_window || []).length + (rec.red_empty_window || []).length} 笔`;
    }
  }

  async function refresh() {
    const data = await WH.get(api);
    rows = data.items || [];
    const [winData, rec, sum] = await Promise.all([
      WH.get("/api/freeze/windows").catch(() => ({ items: [] })),
      WH.get("/api/freeze/reconcile").catch(() => null),
      WH.get(api + "/summary").catch(() => ({})),
    ]);
    const windows = winData.items || [];
    const winByBal = new Map(windows.map(w => [w.bal_id, w]));
    const redById = new Map((rec?.red_windowless_completed || []).map(r => [r.bal_id, r]));
    rows.forEach(r => {
      const w = winByBal.get(r.id);
      r.__window = w || null;
      if (w && w.lamp) { r.__lamp = w.lamp; return; }
      const red = redById.get(r.id);
      if (red) {
        r.__lamp = { lamp: "red", ok: false, reason: red.reason, completed: true, has_window: false };
      } else if (r.status === "已完成") {
        r.__lamp = { lamp: "red", ok: false, reason: "完成态在而静置只读窗空：禁止完成有、窗无", completed: true, has_window: false };
      } else {
        r.__lamp = { lamp: "off", ok: false, reason: "未完成且无只读窗：点完成须随附/已登记非空静置序列" };
      }
    });
    renderBalanceTable();
    renderWindows(windows, rec);
    const sumBox = document.getElementById("summary-box");
    if (sumBox) sumBox.textContent = JSON.stringify(sum, null, 2);
  }

  function resolveBalId(key) {
    const k = String(key || "").trim();
    if (/^\d+$/.test(k)) return Number(k);
    const hit = rows.find(r => r.bal_no === k);
    return hit ? hit.id : null;
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch(e => WH.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };

    document.getElementById("complete-form").onsubmit = async (e) => {
      e.preventDefault();
      const id = resolveBalId(document.getElementById("complete-key").value);
      if (!id) { WH.flash("请填写有效的摆轮 ID 或 bal_no", true); return; }
      const readingsText = document.getElementById("rest-readings").value.trim();
      const note = document.getElementById("complete-note").value.trim();
      const body = {};
      if (readingsText) body.readings = readingsText;
      if (note) body.note = note;
      const btn = document.getElementById("btn-complete");
      btn.disabled = true;
      try {
        const data = await WH.post(`/api/balances/${id}/complete`, body);
        if (data.duplicate) {
          WH.flash(`重复完成已认领：只读窗 ${data.window.window_no} 已存在，未重复开窗`, false);
        } else {
          WH.flash(`完成落账：${data.item.bal_no} 已完成，只读窗 ${data.window.window_no} 冻结 ${data.window.seq_count} 行`, false);
        }
        await loadDetail(id);
        document.getElementById("rest-readings").value = "";
        document.getElementById("complete-note").value = "";
        await refresh();
      } catch (ex) {
        WH.flash(ex, true);
        await loadDetail(id);
      } finally {
        btn.disabled = false;
      }
    };

    document.getElementById("btn-stage-rest").onclick = async () => {
      const id = resolveBalId(document.getElementById("complete-key").value);
      const readingsText = document.getElementById("rest-readings").value.trim();
      if (!id) { WH.flash("请先填写摆轮 ID 或 bal_no", true); return; }
      if (!readingsText) { WH.flash("请填写要登记的静置序列测读值", true); return; }
      try {
        const data = await WH.post(`/api/balances/${id}/rest`, { readings: readingsText });
        WH.flash(`已登记静置序列 ${data.items.length} 行（暂存，点完成时冻窗）`, false);
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };

    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await WH.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        WH.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { WH.flash(ex, true); }
    };
  }

  async function start() {
    bind();
    try {
      await WH.boot(title);
      try { const me = await WH.get("/api/me"); role = me.user?.role || "observer"; } catch (_) { role = "observer"; }
      await refresh();
    } catch (e) { WH.flash(e, true); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
