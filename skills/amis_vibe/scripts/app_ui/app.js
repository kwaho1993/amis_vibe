(() => {
  const TOKEN = (window.__AMIS_APP_BOOT__ && window.__AMIS_APP_BOOT__.token) || "";

  let packs = [];
  let selectedId = null;
  let exportMode = false;
  let selectedForExport = new Set();
  let isRunning = false;
  let toastTimer = null;
  let pendingImportB64 = null;

  const el = (id) => document.getElementById(id);

  async function api(path, method = "GET", body = null) {
    const opts = { method, headers: { "X-Amis-Token": TOKEN } };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    return await resp.json();
  }

  function showToast(msg) {
    const bar = el("toastBar");
    if (!msg) {
      bar.classList.add("hidden");
      return;
    }
    bar.textContent = msg;
    bar.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => bar.classList.add("hidden"), 4500);
  }

  async function copyText(text) {
    const res = await api("/api/clipboard", "POST", { text: String(text || "") });
    showToast(res.copied ? "클립보드에 복사했습니다." : "복사에 실패했습니다.");
  }

  async function refreshStatus() {
    try {
      const res = await api("/api/status");
      const pill = el("amisStatusPill");
      const elevBtn = el("elevateBtn");
      elevBtn.classList.add("hidden");

      if (!res.ok || !res.status) {
        pill.className = "status-pill err";
        pill.textContent = "상태 확인 실패";
        return;
      }
      const st = res.status;
      if (!st.desktop_is_default) {
        pill.className = "status-pill err";
        pill.textContent = `격리 데스크톱(${st.desktop})`;
      } else if (!st.uipi_ok && st.amis_running) {
        pill.className = "status-pill err";
        pill.textContent = "관리자 권한 필요";
        elevBtn.classList.remove("hidden");
      } else if (!st.amis_running) {
        pill.className = "status-pill warn";
        pill.textContent = "AMIS 미실행";
      } else if (st.pending_message_box) {
        pill.className = "status-pill warn";
        pill.textContent = "AMessageBox 열림";
      } else {
        pill.className = "status-pill ok";
        pill.textContent = "AMIS 연결됨";
      }
    } catch (_) {}
  }

  function renderField(spec, currentValue, scopeName) {
    const wrap = document.createElement("div");
    wrap.className = "field-wrap";

    const lbl = document.createElement("label");
    lbl.className = "field-label";
    lbl.textContent = spec.label + (spec.required ? " *" : "");
    wrap.appendChild(lbl);

    let inputEl;
    if (spec.type === "select") {
      inputEl = document.createElement("select");
      inputEl.className = "field-input";
      (spec.options || []).forEach((opt) => {
        const o = document.createElement("option");
        const val = typeof opt === "object" ? opt.value : opt;
        const txt = typeof opt === "object" ? (opt.label || opt.value) : opt;
        o.value = String(val);
        o.textContent = String(txt);
        inputEl.appendChild(o);
      });
      if (currentValue !== undefined && currentValue !== null) inputEl.value = String(currentValue);
    } else if (spec.type === "bool") {
      inputEl = document.createElement("input");
      inputEl.type = "checkbox";
      inputEl.checked = Boolean(currentValue);
    } else {
      inputEl = document.createElement("input");
      inputEl.className = "field-input";
      inputEl.type = spec.type === "int" || spec.type === "float" || spec.type === "number" ? "number" : (spec.type === "date" ? "date" : "text");
      if (spec.placeholder) inputEl.placeholder = spec.placeholder;
      if (currentValue !== undefined && currentValue !== null) inputEl.value = String(currentValue);
    }
    inputEl.dataset.fieldScope = scopeName;
    inputEl.dataset.fieldName = spec.name;
    inputEl.dataset.fieldType = spec.type;
    wrap.appendChild(inputEl);

    if (spec.help) {
      const help = document.createElement("span");
      help.className = "field-help";
      help.textContent = spec.help;
      wrap.appendChild(help);
    }
    return wrap;
  }

  function collectScopeValues(scopeName) {
    const out = {};
    document.querySelectorAll(`[data-field-scope="${scopeName}"]`).forEach((node) => {
      const name = node.dataset.fieldName;
      const ftype = node.dataset.fieldType;
      if (ftype === "bool") {
        out[name] = Boolean(node.checked);
      } else {
        out[name] = node.value;
      }
    });
    return out;
  }

  function renderPackList() {
    const q = (el("packSearch").value || "").trim().toLowerCase();
    const list = el("packList");
    list.innerHTML = "";
    const filtered = packs.filter((p) => {
      if (!q) return true;
      const m = p.manifest;
      return (m.name || "").toLowerCase().includes(q) || (m.id || "").toLowerCase().includes(q);
    });

    filtered.forEach((p) => {
      const m = p.manifest;
      const card = document.createElement("div");
      card.className = `pack-card${p.id === selectedId ? " active" : ""}`;
      card.addEventListener("click", () => {
        if (exportMode) {
          if (selectedForExport.has(p.id)) selectedForExport.delete(p.id);
          else selectedForExport.add(p.id);
          updateExportBar();
          renderPackList();
          return;
        }
        selectedId = p.id;
        renderPackList();
        renderWorkspace();
      });

      if (exportMode) {
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = selectedForExport.has(p.id);
        chk.addEventListener("click", (ev) => ev.stopPropagation());
        chk.addEventListener("change", () => {
          if (chk.checked) selectedForExport.add(p.id);
          else selectedForExport.delete(p.id);
          updateExportBar();
        });
        card.appendChild(chk);
      }

      const main = document.createElement("div");
      main.className = "pack-card-main";
      const title = document.createElement("div");
      title.className = "pack-card-title";
      title.textContent = m.name;
      main.appendChild(title);

      const sub = document.createElement("div");
      sub.className = "pack-card-sub";
      const badge = document.createElement("span");
      badge.className = `badge ${m.read_only ? "ro" : "rw"}`;
      badge.textContent = m.read_only ? "읽기" : "쓰기";
      sub.appendChild(badge);
      if ((m.screen_codes || []).length > 0) {
        const sc = document.createElement("span");
        sc.textContent = m.screen_codes.join(", ");
        sub.appendChild(sc);
      }
      main.appendChild(sub);
      card.appendChild(main);
      list.appendChild(card);
    });
  }

  function updateExportBar() {
    el("exportBar").classList.toggle("hidden", !exportMode);
    el("exportCount").textContent = `${selectedForExport.size}개 선택`;
    el("exportDownloadBtn").disabled = selectedForExport.size === 0;
  }

  function renderWorkspace() {
    const pack = packs.find((p) => p.id === selectedId);
    el("emptyWorkspace").classList.toggle("hidden", Boolean(pack));
    el("packWorkspace").classList.toggle("hidden", !pack);
    if (!pack) return;

    const m = pack.manifest;
    el("packName").textContent = m.name;
    el("packDesc").textContent = m.description || "";
    const mb = el("packModeBadge");
    mb.className = `badge ${m.read_only ? "ro" : "rw"}`;
    mb.textContent = m.read_only ? "읽기 전용" : "상태 변경";

    const sb = el("packScreensBadge");
    if ((m.screen_codes || []).length > 0) {
      sb.textContent = m.screen_codes.join(", ");
      sb.classList.remove("hidden");
    } else {
      sb.classList.add("hidden");
    }

    const settings = m.settings || [];
    el("toggleSettingsBtn").classList.toggle("hidden", settings.length === 0);
    el("settingsDrawer").classList.add("hidden");
    const sGrid = el("settingsFields");
    sGrid.innerHTML = "";
    settings.forEach((spec) => {
      const val = (pack.effective_settings || {})[spec.name] ?? spec.default;
      sGrid.appendChild(renderField(spec, val, "settings"));
    });

    const inputs = m.inputs || [];
    const iGrid = el("inputsFields");
    iGrid.innerHTML = "";
    inputs.forEach((spec) => {
      iGrid.appendChild(renderField(spec, spec.default, "inputs"));
    });
    el("inputsFields").classList.toggle("hidden", inputs.length === 0);
    el("noInputsBanner").classList.toggle("hidden", inputs.length > 0);

    el("runBtn").textContent = m.action_label || "실행";
    el("runBtn").disabled = isRunning;
    el("runMeta").textContent = isRunning ? "실행 중..." : "";
    el("resultSection").classList.add("hidden");
  }

  function renderResult(ev) {
    const pack = packs.find((p) => p.id === ev.pack_id) || packs.find((p) => p.id === selectedId);
    const rv = (pack && pack.manifest.result_view) || { type: "json" };

    el("resultSection").classList.remove("hidden");
    const vb = el("verifiedBadge");
    const dur = el("durationText");
    const tb = el("resultToolbar");
    const body = el("resultBody");
    tb.innerHTML = "";
    body.innerHTML = "";

    if (ev.type === "run_error") {
      vb.className = "badge fail";
      vb.textContent = ev.code || "오류";
      vb.classList.remove("hidden");
      dur.textContent = "";
      const box = document.createElement("div");
      box.className = "err-box";
      box.textContent = ev.error || "실행 중 오류가 발생했습니다.";
      body.appendChild(box);
      return;
    }

    if (ev.verified === true) {
      vb.className = "badge ok";
      vb.textContent = "사후 검증 완료";
      vb.classList.remove("hidden");
    } else if (ev.verified === false) {
      vb.className = "badge fail";
      vb.textContent = "사후 검증 실패";
      vb.classList.remove("hidden");
    } else {
      vb.classList.add("hidden");
    }
    dur.textContent = ev.duration_ms !== undefined ? `${ev.duration_ms}ms` : "";

    const data = ev.result;
    if (rv.type === "copy_list" && data && typeof data === "object") {
      const itemsKey = rv.items_field || "items";
      const items = Array.isArray(data[itemsKey]) ? data[itemsKey] : [];
      if (Array.isArray(rv.summary_fields) && rv.summary_fields.length > 0) {
        const kpis = document.createElement("div");
        kpis.className = "kpi-grid";
        rv.summary_fields.forEach((sf) => {
          const card = document.createElement("div");
          card.className = "kpi-card";
          card.innerHTML = `<div class="kpi-label"></div><div class="kpi-val"></div>`;
          card.querySelector(".kpi-label").textContent = sf.label || sf.field;
          card.querySelector(".kpi-val").textContent = String(data[sf.field] ?? "-");
          kpis.appendChild(card);
        });
        body.appendChild(kpis);
      }

      const copyAll = document.createElement("button");
      copyAll.type = "button";
      copyAll.className = "btn btn-primary btn-xs";
      copyAll.textContent = `전체 복사 (${items.length})`;
      copyAll.disabled = items.length === 0;
      copyAll.addEventListener("click", () => copyText(items.join("\n")));
      tb.appendChild(copyAll);

      if (items.length === 0) {
        const empty = document.createElement("div");
        empty.className = "no-inputs-banner";
        empty.textContent = rv.empty_text || "결과 항목이 없습니다.";
        body.appendChild(empty);
      } else {
        const list = document.createElement("div");
        list.className = "copy-list";
        items.forEach((val) => {
          const row = document.createElement("div");
          row.className = "copy-row";
          const span = document.createElement("span");
          span.textContent = String(val);
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn btn-outline btn-xs";
          b.textContent = "복사";
          b.addEventListener("click", () => copyText(String(val)));
          row.appendChild(span);
          row.appendChild(b);
          list.appendChild(row);
        });
        body.appendChild(list);
      }
      return;
    }

    if (rv.type === "table" && data && typeof data === "object") {
      const cols = Array.isArray(data.columns) ? data.columns : [];
      const rows = Array.isArray(data.rows) ? data.rows : [];
      const toCellArr = (r) => {
        if (Array.isArray(r)) return r;
        const cells = r && r.cells !== undefined ? r.cells : r;
        if (Array.isArray(cells)) return cells;
        if (cells && typeof cells === "object") return cols.map((c) => cells[c] ?? "");
        return [];
      };

      const copyTsv = document.createElement("button");
      copyTsv.type = "button";
      copyTsv.className = "btn btn-outline btn-xs";
      copyTsv.textContent = "표 복사";
      copyTsv.addEventListener("click", () => {
        const tsv = [cols.join("\t"), ...rows.map((r) => toCellArr(r).join("\t"))].join("\n");
        copyText(tsv);
      });
      tb.appendChild(copyTsv);

      const dlCsv = document.createElement("button");
      dlCsv.type = "button";
      dlCsv.className = "btn btn-outline btn-xs";
      dlCsv.textContent = "CSV 저장";
      dlCsv.addEventListener("click", () => {
        const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const csv = [cols.map(esc).join(","), ...rows.map((r) => toCellArr(r).map(esc).join(","))].join("\n");
        const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${ev.pack_id || "result"}.csv`;
        a.click();
      });
      tb.appendChild(dlCsv);

      const scroll = document.createElement("div");
      scroll.className = "table-scroll";
      const tbl = document.createElement("table");
      tbl.className = "data-table";
      const thead = document.createElement("thead");
      const thr = document.createElement("tr");
      cols.forEach((c) => {
        const th = document.createElement("th");
        th.textContent = c;
        thr.appendChild(th);
      });
      thead.appendChild(thr);
      tbl.appendChild(thead);
      const tbody = document.createElement("tbody");
      rows.forEach((r) => {
        const tr = document.createElement("tr");
        toCellArr(r).forEach((v) => {
          const td = document.createElement("td");
          td.textContent = String(v ?? "");
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      scroll.appendChild(tbl);
      body.appendChild(scroll);
      return;
    }

    if (rv.type === "cards" && data && typeof data === "object") {
      const kpis = document.createElement("div");
      kpis.className = "kpi-grid";
      Object.entries(data).forEach(([k, v]) => {
        const card = document.createElement("div");
        card.className = "kpi-card";
        card.innerHTML = `<div class="kpi-label"></div><div class="kpi-val"></div>`;
        card.querySelector(".kpi-label").textContent = k;
        card.querySelector(".kpi-val").textContent = typeof v === "object" ? JSON.stringify(v) : String(v);
        kpis.appendChild(card);
      });
      body.appendChild(kpis);
      return;
    }

    if (rv.type === "custom" && pack && pack.has_custom_view) {
      const frame = document.createElement("iframe");
      frame.className = "custom-frame";
      frame.sandbox = "allow-scripts";
      frame.src = `/packs/${encodeURIComponent(pack.id)}/custom_view.html?token=${encodeURIComponent(TOKEN)}`;
      frame.addEventListener("load", () => {
        frame.contentWindow.postMessage({ type: "amis_result", payload: ev }, "*");
      });
      body.appendChild(frame);
      return;
    }

    // Default json view
    const jsonStr = JSON.stringify(data, null, 2);
    const copyJson = document.createElement("button");
    copyJson.type = "button";
    copyJson.className = "btn btn-outline btn-xs";
    copyJson.textContent = "JSON 복사";
    copyJson.addEventListener("click", () => copyText(jsonStr));
    tb.appendChild(copyJson);

    const pre = document.createElement("pre");
    pre.className = "json-pre";
    pre.textContent = jsonStr;
    body.appendChild(pre);
  }

  async function executePack(pack) {
    const inputs = collectScopeValues("inputs");
    const settings = collectScopeValues("settings");
    isRunning = true;
    el("runBtn").disabled = true;
    el("runMeta").textContent = "실행 중...";
    const res = await api(`/api/packs/${encodeURIComponent(pack.id)}/run`, "POST", { inputs, settings });
    if (!res.ok) {
      isRunning = false;
      el("runBtn").disabled = false;
      el("runMeta").textContent = "";
      showToast(res.error || "실행을 시작할 수 없습니다.");
    }
  }

  async function loadPacks(keepSelection = true) {
    const res = await api("/api/packs");
    if (!res.ok) return;
    packs = res.packs || [];
    isRunning = Boolean(res.running);
    if (!keepSelection || !packs.some((p) => p.id === selectedId)) {
      selectedId = packs.length > 0 ? packs[0].id : null;
    }
    renderPackList();
    renderWorkspace();
  }

  async function inspectImportFile(file) {
    const buf = await file.arrayBuffer();
    let bin = "";
    const bytes = new Uint8Array(buf);
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    const b64 = btoa(bin);
    const rep = await api("/api/import/inspect", "POST", { zip_b64: b64 });
    if (!rep.packs && rep.error) {
      showToast(rep.error);
      return;
    }
    pendingImportB64 = b64;
    const sum = el("importSummary");
    sum.innerHTML = "";
    (rep.packs || []).forEach((pk) => {
      const div = document.createElement("div");
      div.className = "import-item";
      const rw = pk.read_only ? "읽기 전용" : `상태 변경 (${pk.side_effects || "부작용 주의"})`;
      const conf = pk.conflict ? ` · <strong>충돌: 기존 v${pk.conflict.installed_version}</strong>` : "";
      div.innerHTML = `<div><strong>${pk.name}</strong> (<code>${pk.id}</code> v${pk.version})</div>
        <div>${rw} · Locator ${pk.locator_count}개${conf}</div>`;
      sum.appendChild(div);
    });
    const errs = el("importErrors");
    if ((rep.errors || []).length > 0) {
      errs.textContent = rep.errors.join("\n");
      errs.classList.remove("hidden");
      el("importCommitBtn").disabled = true;
    } else {
      errs.classList.add("hidden");
      el("importCommitBtn").disabled = false;
    }
    el("importModal").classList.remove("hidden");
  }

  // Event Bindings
  el("packSearch").addEventListener("input", renderPackList);
  el("refreshBtn").addEventListener("click", () => { refreshStatus(); loadPacks(true); });
  el("elevateBtn").addEventListener("click", () => api("/api/elevate", "POST", {}));

  el("stopBtn").addEventListener("click", async () => {
    await api("/api/stop", "POST", {});
    isRunning = false;
    el("runBtn").disabled = false;
    el("runMeta").textContent = "긴급중지됨";
    showToast("긴급중지를 실행했습니다.");
  });

  el("toggleSettingsBtn").addEventListener("click", () => {
    el("settingsDrawer").classList.toggle("hidden");
  });

  el("savePrefsBtn").addEventListener("click", async () => {
    const pack = packs.find((p) => p.id === selectedId);
    if (!pack) return;
    const res = await api(`/api/packs/${encodeURIComponent(pack.id)}/prefs`, "POST", {
      settings: collectScopeValues("settings"),
    });
    if (res.ok) {
      await loadPacks(true);
      showToast("설정을 저장했습니다.");
    } else {
      showToast(res.error || "설정 저장 실패");
    }
  });

  el("runBtn").addEventListener("click", () => {
    const pack = packs.find((p) => p.id === selectedId);
    if (!pack || isRunning) return;
    if (!pack.manifest.read_only) {
      el("confirmText").textContent = `'${pack.manifest.name}' 작업을 실행할까요?`;
      el("confirmSideEffects").textContent = pack.manifest.side_effects || "AMIS 화면의 상태를 변경합니다.";
      el("confirmModal").classList.remove("hidden");
      return;
    }
    executePack(pack);
  });

  el("confirmCancelBtn").addEventListener("click", () => el("confirmModal").classList.add("hidden"));
  el("confirmOkBtn").addEventListener("click", () => {
    el("confirmModal").classList.add("hidden");
    const pack = packs.find((p) => p.id === selectedId);
    if (pack) executePack(pack);
  });

  el("deletePackBtn").addEventListener("click", async () => {
    const pack = packs.find((p) => p.id === selectedId);
    if (!pack || !window.confirm(`'${pack.manifest.name}' 기능 팩을 삭제할까요?`)) return;
    await api(`/api/packs/${encodeURIComponent(pack.id)}/delete`, "POST", {});
    await loadPacks(false);
    showToast("기능 팩을 삭제했습니다.");
  });

  el("exportModeBtn").addEventListener("click", () => {
    exportMode = !exportMode;
    selectedForExport.clear();
    if (exportMode && selectedId) selectedForExport.add(selectedId);
    updateExportBar();
    renderPackList();
  });
  el("exportCancelBtn").addEventListener("click", () => {
    exportMode = false;
    selectedForExport.clear();
    updateExportBar();
    renderPackList();
  });
  el("exportDownloadBtn").addEventListener("click", async () => {
    const ids = Array.from(selectedForExport);
    if (ids.length === 0) return;
    const resp = await fetch("/api/export", {
      method: "POST",
      headers: { "X-Amis-Token": TOKEN, "Content-Type": "application/json" },
      body: JSON.stringify({ pack_ids: ids }),
    });
    const blob = await resp.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = ids.length === 1 ? `${ids[0]}.amispack.zip` : "amis_apps_bundle.amispack.zip";
    a.click();
    exportMode = false;
    selectedForExport.clear();
    updateExportBar();
    renderPackList();
    showToast("번들 파일을 내보냈습니다.");
  });

  el("importBtn").addEventListener("click", () => el("importFileInput").click());
  el("importFileInput").addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (file) inspectImportFile(file);
  });

  const sb = el("sidebar");
  sb.addEventListener("dragover", (ev) => { ev.preventDefault(); sb.classList.add("drag-over"); });
  sb.addEventListener("dragleave", () => sb.classList.remove("drag-over"));
  sb.addEventListener("drop", (ev) => {
    ev.preventDefault();
    sb.classList.remove("drag-over");
    const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
    if (file) inspectImportFile(file);
  });

  el("importCancelBtn").addEventListener("click", () => {
    pendingImportB64 = null;
    el("importModal").classList.add("hidden");
  });
  el("importCommitBtn").addEventListener("click", async () => {
    if (!pendingImportB64) return;
    const conflict = el("conflictSelect").value;
    const res = await api("/api/import/commit", "POST", { zip_b64: pendingImportB64, conflict });
    pendingImportB64 = null;
    el("importModal").classList.add("hidden");
    if (res.ok) {
      await loadPacks(false);
      showToast(`${(res.installed || []).length}개 기능 팩을 설치했습니다.`);
    } else {
      showToast(res.error || "가져오기 실패");
    }
  });

  // SSE Events
  function connectEvents() {
    const es = new EventSource(`/api/events?token=${encodeURIComponent(TOKEN)}`);
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "run_started") {
          isRunning = true;
          el("runBtn").disabled = true;
          el("runMeta").textContent = "실행 중...";
        } else if (msg.type === "run_finished" || msg.type === "run_error") {
          isRunning = false;
          el("runBtn").disabled = false;
          el("runMeta").textContent = "";
          renderResult(msg);
        } else if (msg.type === "stopped") {
          isRunning = false;
          el("runBtn").disabled = false;
          el("runMeta").textContent = "긴급중지됨";
        } else if (msg.type === "packs_changed") {
          loadPacks(true);
        }
      } catch (_) {}
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectEvents, 1200);
    };
  }

  refreshStatus();
  loadPacks(false);
  connectEvents();
})();
