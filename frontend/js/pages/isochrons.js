/* 钟表游丝校准台 · 等时性测（watchhair-10：改读静置只读窗集合，无窗完成拒入） */
(function () {
  const api = "/api/isochrons";
  const title = "等时性测";
  let todo = { items: [], blocked: [] };

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  async function refreshRows() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "iso_no", "bal_no", "delta_s", "status", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  function renderTodo() {
    const box = document.getElementById("todo-box");
    const dl = document.getElementById("bal-options");
    if (dl) dl.innerHTML = todo.items.map(i => `<option value="${esc(i.bal_no)}">${esc(i.window_no)} · ${i.seq_count} 行</option>`).join("");
    if (!box) return;
    const ok = todo.items.length
      ? `<table><thead><tr><th>bal_no</th><th>游丝批</th><th>只读窗</th><th>冻结序列</th><th>操作</th></tr></thead><tbody>` +
        todo.items.map(i => `<tr>
          <td><strong>${esc(i.bal_no)}</strong></td>
          <td>${esc(i.hair_no || "")}</td>
          <td class="mono">${esc(i.window_no)}</td>
          <td><div class="seq-chips">${i.readings.map(v => `<span class="chip ok">${esc(v)}</span>`).join("")}</div></td>
          <td><button type="button" class="mini-btn primary" data-pick="${esc(i.bal_no)}">用此摆轮登记</button></td>
        </tr>`).join("") + `</tbody></table>`
      : '<p class="muted">可测等时待办为空：还没有『完成态 + 静置只读窗』捆死的摆轮。</p>';
    const blocked = (todo.blocked || []).length
      ? `<div class="red-list"><h3>同拒（无窗完成 / 红账）</h3><ul>` +
        todo.blocked.map(b => `<li><span class="lamp-dot red"></span><strong>${esc(b.bal_no || ("#" + b.bal_id))}</strong> <span class="chip warn">${esc(b.lamp)}</span> <span class="muted">${esc(b.reason)}</span></li>`).join("") +
        `</ul></div>`
      : "";
    box.innerHTML = ok + blocked;
    box.querySelectorAll("button[data-pick]").forEach(btn => {
      btn.onclick = () => {
        const input = document.getElementById("iso-bal-no");
        input.value = btn.dataset.pick;
        input.focus();
        document.getElementById("action-form").scrollIntoView({ behavior: "smooth", block: "center" });
      };
    });

    const seqBox = document.getElementById("sequence-box");
    if (seqBox) {
      seqBox.innerHTML = todo.items.length
        ? todo.items.map(i => `<div class="seq-card">
            <div class="seq-head"><strong>${esc(i.bal_no)}</strong> <span class="chip ok">${esc(i.window_no)}</span> <span class="muted">${i.seq_count} 个静置测读 · 冻结于 ${esc(i.frozen_at)}</span></div>
            <div class="seq-chips">${i.readings.map((v, idx) => `<span class="chip">${idx + 1}# ${esc(v)}</span>`).join("")}</div>
          </div>`).join("")
        : '<p class="muted">等时性测读序列空：只读窗未落，等时链路读不到任何序列。</p>';
    }
  }

  async function refreshTodo() {
    todo = await WH.get("/api/freeze/todo");
    renderTodo();
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refreshRows().catch(e => WH.flash(e, true));
    const todoBtn = document.getElementById("btn-refresh-todo");
    if (todoBtn) todoBtn.onclick = () => refreshTodo().catch(e => WH.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入", false);
        e.target.reset();
        await Promise.all([refreshRows(), refreshTodo()]);
      } catch (ex) {
        // 无窗完成被门闩拒入：拒因直接上屏（假绿不落等时册）
        WH.flash(ex, true);
        refreshTodo().catch(() => {});
      }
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

  function start() {
    bind();
    setTimeout(async () => {
      try { await WH.boot(title); await Promise.all([refreshRows(), refreshTodo()]); }
      catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
