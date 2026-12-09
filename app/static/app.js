const $ = (id) => document.getElementById(id);
let state = { batchId: "", matches: [], report: null, stats: null };

function token() {
  return $("tokenSelect").value;
}

function toast(message, bad = false) {
  const box = $("toast");
  box.textContent = message;
  box.style.background = bad ? "#991b1b" : "#0f172a";
  box.hidden = false;
  clearTimeout(box._timer);
  box._timer = setTimeout(() => { box.hidden = true; }, 3200);
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}), "X-API-Key": token() } };
  if (options.json !== undefined) {
    opts.method = options.method || "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(options.json);
    delete opts.json;
  }
  const response = await fetch(path, opts);
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("json")) {
    const data = await response.json();
    if (!response.ok || data.ok === false) {
      throw new Error(data.error?.message || `请求失败 ${response.status}`);
    }
    return data.data;
  }
  if (!response.ok) throw new Error(`请求失败 ${response.status}`);
  return response;
}

function batchPath(suffix = "") {
  return `/api/batches/${encodeURIComponent(state.batchId)}${suffix}`;
}

async function refreshBatches() {
  try {
    const batches = await api("/api/batches");
    const select = $("batchSelect");
    select.innerHTML = "";
    batches.forEach((b) => {
      const option = document.createElement("option");
      option.value = b.id;
      option.textContent = `${b.name}｜${b.status}｜${b.owner}`;
      select.appendChild(option);
    });
    if (batches.length) {
      const found = batches.some((b) => b.id === state.batchId);
      state.batchId = found ? state.batchId : batches[0].id;
      select.value = state.batchId;
      await loadBatchMeta();
    } else {
      state.batchId = "";
      $("batchMeta").textContent = "请创建批次";
    }
  } catch (err) { toast(err.message, true); }
}

async function loadBatchMeta() {
  if (!state.batchId) return;
  const meta = await api(batchPath("/meta"));
  $("batchMeta").textContent = `批次 ${meta.id}｜状态 ${meta.status}｜口径版本 ${meta.config_version}｜负责人 ${meta.owner}`;
  $("cfgVersion").value = meta.config_version || "v1.0";
}

$("refreshBatches").onclick = refreshBatches;
$("tokenSelect").onchange = refreshBatches;
$("batchSelect").onchange = async (e) => { state.batchId = e.target.value; await loadBatchMeta(); };

$("createBatch").onclick = async () => {
  try {
    const data = await api("/api/batches", {
      method: "POST",
      json: {
        name: $("newName").value.trim(),
        class_name: $("newClass").value.trim(),
        config_version: $("newVersion").value.trim() || "v1.0"
      }
    });
    state.batchId = data.id;
    $("newName").value = "";
    await refreshBatches();
    toast(`批次已创建 ${data.id}`);
  } catch (err) { toast(err.message, true); }
};

$("steps").onclick = (e) => {
  const btn = e.target.closest("button[data-step]");
  if (!btn) return;
  document.querySelectorAll("#steps button").forEach((b) => b.classList.toggle("active", b === btn));
  document.querySelectorAll(".step-panel").forEach((p) => { p.hidden = p.dataset.panel !== btn.dataset.step; });
};

$("uploadAll").onclick = async () => {
  if (!state.batchId) return toast("请先创建或选择批次", true);
  const kinds = ["grades", "template_report", "template_task", "signature", "submissions", "baseline", "config"];
  let count = 0;
  try {
    for (const kind of kinds) {
      const input = $(`file-${kind}`);
      const file = input?.files?.[0];
      if (!file) continue;
      const buffer = await file.arrayBuffer();
      await api(batchPath(`/uploads/${kind}?filename=${encodeURIComponent(file.name)}`), {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream" },
        body: buffer
      });
      count += 1;
    }
    toast(`已上传 ${count} 个文件`);
    await refreshBatches();
  } catch (err) { toast(err.message, true); }
};

$("parseBtn").onclick = async () => {
  try {
    const data = await api(batchPath("/parse"), { method: "POST" });
    $("parseSummary").textContent = `成绩 ${data.grades} 条，文件 ${data.files} 份，已匹配 ${data.matched}，待裁决 ${data.needs_review}`;
    await loadMatches();
    await loadBatchMeta();
    toast("解析完成");
  } catch (err) { toast(err.message, true); }
};

async function loadMatches() {
  const data = await api(batchPath("/matches"));
  state.matches = data.matches;
  const tbody = document.querySelector("#matchTable tbody");
  tbody.innerHTML = "";
  data.matches.forEach((m) => {
    const tr = document.createElement("tr");
    const assign = m.status === "matched"
      ? m.student_id
      : `<input data-file="${m.file_id}" placeholder="输入学号" /><button class="ghost" data-assign="${m.file_id}">指派</button>`;
    tr.innerHTML = `
      <td>${m.filename}</td><td>${m.doc_type}</td><td>${m.student_id || "-"}</td>
      <td>${m.name || "-"}</td><td>${m.confidence} ${m.level}</td>
      <td class="${m.status === "matched" ? "status-ok" : "status-warn"}">${m.status}</td>
      <td>${assign}</td>`;
    tbody.appendChild(tr);
  });
}

$("matchTable").onclick = async (e) => {
  const btn = e.target.closest("button[data-assign]");
  if (!btn) return;
  const fileId = btn.dataset.assign;
  const input = document.querySelector(`input[data-file="${fileId}"]`);
  try {
    await api(batchPath("/matches/manual"), {
      method: "POST",
      json: { file_id: fileId, student_id: input.value.trim() }
    });
    await loadMatches();
    toast("人工指派已保存");
  } catch (err) { toast(err.message, true); }
};

$("configureBtn").onclick = async () => {
  try {
    await api(batchPath("/configure"), {
      method: "POST",
      json: {
        config_version: $("cfgVersion").value.trim(),
        comment_strategy: $("cfgStrategy").value,
        font_color: $("cfgColor").value.trim(),
        signature_width_cm: Number($("cfgWidth").value || 4),
        write_signature: $("cfgSignature").checked
      }
    });
    toast("规则已保存");
    await loadBatchMeta();
  } catch (err) { toast(err.message, true); }
};

$("saveComments").onclick = async () => {
  try {
    const payload = {};
    $("commentOverrides").value.split("\n").forEach((line) => {
      const idx = line.indexOf("|");
      if (idx > 0) payload[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    const result = await api(batchPath("/comments"), { method: "POST", json: payload });
    toast(`已保存 ${result.count} 条评语覆写`);
  } catch (err) { toast(err.message, true); }
};

$("processBtn").onclick = async () => {
  try {
    const data = await api(batchPath("/process"), { method: "POST" });
    $("processSummary").textContent = `处理完成，统计口径 ${data.config_version || ""}`;
    await loadReport();
    await loadPreview();
    await loadStats();
    await loadLogs();
    await loadBatchMeta();
    toast("写回与校验完成");
  } catch (err) { toast(err.message, true); }
};

async function loadReport() {
  const report = await api(batchPath("/report"));
  state.report = report;
  const tbody = document.querySelector("#verifyTable tbody");
  tbody.innerHTML = "";
  report.verification.forEach((v) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${v.student_id}</td><td>${v.doc_type}</td>
      <td class="${v.passed ? "status-ok" : "status-bad"}">${v.status}</td>
      <td>${(v.reasons || []).join("；")}</td>`;
    tbody.appendChild(tr);
  });
  $("processSummary").textContent = `成功 ${report.totals.verified} / 提交 ${report.totals.submissions}，口径 ${report.config_version}`;
}

async function loadPreview() {
  const items = await api(batchPath("/preview"));
  $("previewList").innerHTML = items.map((p) => `
    <div class="preview-item">
      <strong>${p.student_id}｜${p.doc_type}｜定位级别 ${p.diffs?.[0]?.level || "-"}</strong>
      ${p.diffs.map((d) => `<div><b>${d.anchor}</b><code>原：${escapeHtml(d.before || "")}</code><code>新：${escapeHtml(d.after || "")}</code></div>`).join("")}
    </div>`).join("");
}

function escapeHtml(text) {
  return String(text).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
}

async function loadStats() {
  const data = await api(batchPath("/stats"));
  state.stats = data;
  const s = data.stats;
  if (!s.personal) { $("statsView").textContent = "尚未生成统计结果"; return; }
  $("statsView").innerHTML = `
    <p>口径版本 ${escapeHtml(s.config_version)}｜复现 ${data.comparison?.reproducible === true ? "通过" : "未通过"}</p>
    <table><thead><tr><th>学号</th><th>姓名</th><th>合计</th><th>排名</th><th>等级</th><th>及格</th></tr></thead><tbody>
    ${s.personal.map((p) => `<tr><td>${p.student_id}</td><td>${p.name}</td><td>${p.total}</td><td>${p.rank}</td><td>${p.level}</td><td>${p.passed ? "是" : "否"}</td></tr>`).join("")}
    </tbody></table>`;
  $("diffView").innerHTML = data.diffs.length
    ? data.diffs.map((d, i) => `<div class="preview-item">
        <b>#${i} ${d.scope}</b> ${escapeHtml(d.message || `${d.field} 当前 ${d.current} 基准 ${d.baseline}`)}
        <button class="ghost" data-diff="${i}" data-decision="accept">接纳当前口径</button>
        <button class="ghost" data-diff="${i}" data-decision="baseline">保留历史结果</button>
      </div>`).join("")
    : "<p class='status-ok'>未发现复现差异</p>";
}

$("diffView").onclick = async (e) => {
  const btn = e.target.closest("button[data-diff]");
  if (!btn) return;
  try {
    await api(batchPath("/diffs/resolve"), {
      method: "POST",
      json: { index: Number(btn.dataset.diff), decision: btn.dataset.decision, note: "教师界面裁决" }
    });
    toast("裁决已记录");
    await loadStats();
  } catch (err) { toast(err.message, true); }
};

$("confirmVisual").onclick = async () => {
  try {
    const ids = (state.report?.verification || []).filter((v) => v.passed).map((v) => v.student_id);
    const unique = [...new Set(ids)];
    const result = await api(batchPath("/visual-confirm"), { method: "POST", json: { student_ids: unique } });
    toast(`已确认 ${result.confirmed.length} 名学生视觉抽查`);
  } catch (err) { toast(err.message, true); }
};

$("publishBtn").onclick = async () => {
  try {
    await api(batchPath("/publish"), { method: "POST" });
    await loadBatchMeta();
    toast("批次已定稿发布");
  } catch (err) { toast(err.message, true); }
};

$("downloadBtn").onclick = async () => {
  try {
    const response = await fetch(batchPath("/download"), { headers: { "X-API-Key": token() } });
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.error?.message || "下载失败");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${state.batchId}_交付包.zip`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) { toast(err.message, true); }
};

async function loadLogs() {
  const logs = await api(batchPath("/logs"));
  $("logsView").textContent = logs.map((l) => `${l.at} ${l.actor} ${l.action} ${l.target}`).join("\n");
}

refreshBatches();
