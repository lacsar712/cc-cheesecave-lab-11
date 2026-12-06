/* 奶酪成熟窖 · 出窖封箱 */
(function () {
  const api = "/api/crates";
  const title = "出窖封箱";
  function isFormal(body) { return String(body.status || "").indexOf("正式") >= 0; }
  async function refresh() {
    const rows = await CC.get(api);
    CC.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "crate_no", "ripen_no", "status", "has_quarantine", "track", "read_only", "reject_reason", "note"]);
    const sum = await CC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    renderArchive(rows.items || []);
  }
  function renderArchive(items) {
    const box = document.getElementById("archive-box");
    if (!box) return;
    const uninspected = items.filter((r) => !r.has_quarantine);
    box.innerHTML = uninspected.length
      ? '<p class="muted">无检签（只读归档 · 待检队列，共 ' + uninspected.length + ' 条）</p><table><thead><tr>' +
        ["crate_no", "ripen_no", "status", "track", "reject_reason"].map((k) => "<th>" + k + "</th>").join("") +
        "</tr></thead><tbody>" + uninspected.map((r) =>
          "<tr>" + ["crate_no", "ripen_no", "status", "track", "reject_reason"].map((k) =>
            "<td>" + (r[k] ?? "") + "</td>").join("") + "</tr>").join("") + "</tbody></table>"
      : '<span class="chip ok">签检齐套，无缺检签</span>';
  }
  function bind() {
    CC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CC.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        // 木箱签发页点签发：检疫边未齐则签不落（前端先拦，后端同事务再兜底）
        if (isFormal(body) && !String(body.quarantine_no || "").trim()) {
          CC.flash("检疫边未齐：正式签发须填检疫边号，签不落", true);
          return;
        }
        await CC.post(api, body);
        CC.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { CC.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await CC.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        CC.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { CC.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await CC.boot(title); await refresh(); }
      catch (e) { CC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
