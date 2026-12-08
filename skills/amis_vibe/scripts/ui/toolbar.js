(() => {
  const TOKEN = (window.__AMIS_BOOT__ && window.__AMIS_BOOT__.token) || "";

  const COLOR_HEX = {
    red: "#dc2626",
    blue: "#2563eb",
    green: "#16a34a",
    orange: "#ea580c",
    purple: "#9333ea",
    cyan: "#0891b2",
    yellow: "#ca8a04",
  };

  let appState = null;
  let uiExpanded = false;
  let toastTimer = null;
  let activeTab = "capture"; // "capture" | "history"
  let historyFilter = "all"; // "all" | "user_to_ai" | "ai_to_user"
  let historyEntries = [];
  let loadedHistoryVersion = -1;
  let inlineEditId = null;

  const el = (id) => document.getElementById(id);

  async function api(path, method = "GET", body = null) {
    const opts = {
      method,
      headers: { "X-Amis-Token": TOKEN },
    };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    return await resp.json();
  }

  function showToast(msg) {
    const box = el("toastBanner");
    if (!msg) {
      box.classList.add("hidden");
      return;
    }
    box.textContent = msg;
    box.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.add("hidden"), 4500);
  }

  async function setExpanded(expanded) {
    uiExpanded = expanded;
    document.body.classList.toggle("collapsed", !expanded);
    el("pillView").classList.toggle("hidden", expanded);
    el("cardView").classList.toggle("hidden", !expanded);
    try {
      await api("/api/ui/resize", "POST", { expanded });
    } catch (_) {}
  }

  function statusInfo(st) {
    if (st.recording) return { cls: "recording", text: `녹화중 (${st.items.length})` };
    if (st.prompt) return { cls: "prompt", text: "질문 도착" };
    if (st.status === "working") return { cls: "working", text: "작업중" };
    if (st.status === "stopped") return { cls: "stopped", text: "중지됨" };
    return { cls: "idle", text: "대기중" };
  }

  function insertTextAtCursor(ta, tokenText) {
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const needSpace = before.length > 0 && !/\s$/.test(before) ? " " : "";
    const inserted = needSpace + tokenText;
    ta.value = before + inserted + after;
    const pos = start + inserted.length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
  }

  function insertChipAtCursor(tokenText) {
    insertTextAtCursor(el("noteInput"), tokenText);
  }

  function renderChoiceOptions(prompt) {
    const wrap = el("choiceOptions");
    wrap.innerHTML = "";
    const options = prompt.options || [];
    options.forEach((opt, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "option-btn";
      if (opt.color) {
        const sw = document.createElement("span");
        sw.className = "option-swatch";
        sw.style.background = COLOR_HEX[opt.color] || opt.color;
        btn.appendChild(sw);
      }
      const main = document.createElement("span");
      main.className = "option-main";
      const lbl = document.createElement("span");
      lbl.className = "option-label";
      lbl.textContent = opt.label || opt.id || `선택 ${idx + 1}`;
      main.appendChild(lbl);
      if (opt.description) {
        const desc = document.createElement("span");
        desc.className = "option-desc";
        desc.textContent = opt.description;
        main.appendChild(desc);
      }
      btn.appendChild(main);
      btn.addEventListener("click", async () => {
        const note = el("noteInput").value.trim();
        await api("/api/submit", "POST", {
          answer_type: "choice",
          selected_id: opt.id || String(idx),
          selected_label: opt.label || "",
          selected: opt,
          note,
        });
        el("noteInput").value = "";
      });
      wrap.appendChild(btn);
    });
  }

  function renderItems(items) {
    const list = el("itemsList");
    const chips = el("elementChips");
    list.innerHTML = "";
    chips.innerHTML = "";

    const clickItems = items.filter((it) => it.kind === "click");
    el("chipsRow").classList.toggle("hidden", clickItems.length === 0);
    el("clearItemsBtn").classList.toggle("hidden", items.length === 0);

    clickItems.forEach((it) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip-btn";
      chip.textContent = `+${it.ref}`;
      chip.style.borderColor = COLOR_HEX[it.color] || "#94a3b8";
      chip.style.color = COLOR_HEX[it.color] || "#0f172a";
      chip.addEventListener("click", () => insertChipAtCursor(it.ref));
      chips.appendChild(chip);
    });

    if (items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent = "녹화중 상태에서 AMIS 화면의 요소를 클릭하세요. (ESC로 녹화 중단)";
      list.appendChild(empty);
      return;
    }

    items.forEach((it, idx) => {
      const card = document.createElement("div");
      card.className = "step-card";

      const top = document.createElement("div");
      top.className = "step-top";

      const badges = document.createElement("div");
      badges.className = "step-badges";

      const badge = document.createElement("span");
      if (it.kind === "click") {
        badge.className = "ref-badge";
        badge.textContent = it.ref || `요소${idx + 1}`;
        badge.style.background = COLOR_HEX[it.color] || "#2563eb";
      } else {
        badge.className = "key-badge";
        badge.textContent = "키 입력";
      }
      badges.appendChild(badge);

      const title = document.createElement("span");
      title.className = "step-title";
      if (it.kind === "click") {
        const sc = (it.selector && (it.selector.screen_code || it.selector.window_name)) || "";
        const ct = it.control_type || "Control";
        const nm = it.name ? ` "${it.name}"` : "";
        title.textContent = `${ct}${nm}${sc ? ` [${sc}]` : ""}`;
      } else {
        const sk = (it.special_keys || []).join(" + ");
        const tm = it.text_masked || "";
        title.textContent = [tm, sk].filter(Boolean).join(" · ") || "키 입력";
      }
      badges.appendChild(title);
      top.appendChild(badges);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "del-btn";
      del.title = "이 단계 삭제";
      del.textContent = "×";
      del.addEventListener("click", () => api("/api/record/item/delete", "POST", { index: idx }));
      top.appendChild(del);
      card.appendChild(top);

      if (it.kind === "click" && it.pattern && it.pattern.label) {
        const patRow = document.createElement("div");
        patRow.className = "pattern-pill";
        const cmds = (it.pattern.recommended_commands || []).join(", ");
        patRow.textContent = cmds ? `패턴: ${it.pattern.label} → ${cmds}` : `패턴: ${it.pattern.label}`;
        card.appendChild(patRow);
      }
      if (it.kind === "click" && it.has_value && it.value) {
        const sub = document.createElement("div");
        sub.className = "step-sub";
        sub.textContent = `값: ${it.value}`;
        card.appendChild(sub);
      } else if (it.kind === "key") {
        const row = document.createElement("div");
        row.className = "param-row";
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "param-input";
        inp.placeholder = "파라미터명 (예: 환자번호)";
        inp.value = it.param_name || "";
        inp.addEventListener("change", () => {
          api("/api/record/item/param", "POST", { index: idx, param_name: inp.value.trim() });
        });
        row.appendChild(inp);
        card.appendChild(row);
      }

      list.appendChild(card);
    });
  }

  function formatHistoryTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}`;
  }

  function formatOutcomeLabel(outcome) {
    if (outcome === "answered") return { text: "응답", cls: "ok" };
    if (outcome === "cancelled") return { text: "취소", cls: "warn" };
    if (outcome === "timeout") return { text: "시간초과", cls: "warn" };
    if (outcome === "emergency_stop") return { text: "긴급중지", cls: "warn" };
    if (outcome === "superseded") return { text: "대체됨", cls: "warn" };
    return null;
  }

  function formatAiQaCopyText(entry) {
    const lines = [];
    if (entry.question) lines.push(`[AI 질문] ${entry.question}`);
    if (entry.selected_label) lines.push(`[내 선택] ${entry.selected_label}`);
    if (entry.note) lines.push(`[추가 설명] ${entry.note}`);
    if (!entry.selected_label && !entry.note && entry.outcome) lines.push(`[상태] ${entry.outcome}`);
    return lines.join("\n");
  }

  function renderHistoryList(entries) {
    const list = el("historyList");
    list.innerHTML = "";

    el("histFilterAllBtn").classList.toggle("active", historyFilter === "all");
    el("histFilterUserBtn").classList.toggle("active", historyFilter === "user_to_ai");
    el("histFilterAiBtn").classList.toggle("active", historyFilter === "ai_to_user");
    el("clearHistoryBtn").classList.toggle("hidden", entries.length === 0);

    const visibleEntries = entries.filter((e) => {
      const dir = e.direction === "ai_to_user" ? "ai_to_user" : "user_to_ai";
      return historyFilter === "all" || dir === historyFilter;
    });

    if (visibleEntries.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent = entries.length === 0
        ? "저장된 히스토리가 없습니다. 프롬프트 복사나 AI 질문 응답이 여기에 기록됩니다."
        : "선택한 방향의 히스토리가 없습니다.";
      list.appendChild(empty);
      return;
    }

    visibleEntries.forEach((entry) => {
      const isAi = entry.direction === "ai_to_user";
      const card = document.createElement("div");
      card.className = isAi ? "history-card ai-card" : "history-card";

      const top = document.createElement("div");
      top.className = "history-top";

      const meta = document.createElement("div");
      meta.className = "history-meta";

      const dirBadge = document.createElement("span");
      dirBadge.className = isAi ? "dir-badge ai" : "dir-badge user";
      dirBadge.textContent = isAi ? "AI → 나" : "나 → AI";
      meta.appendChild(dirBadge);

      const modeTag = document.createElement("span");
      modeTag.className = "history-mode-tag";
      if (isAi && entry.prompt_mode === "choice") {
        modeTag.textContent = "선택/승인";
      } else {
        modeTag.textContent = entry.record_mode === "passthrough" ? "과정 전체" : "클릭 질문";
      }
      meta.appendChild(modeTag);

      if (isAi && entry.outcome) {
        const oc = formatOutcomeLabel(entry.outcome);
        if (oc) {
          const ocTag = document.createElement("span");
          ocTag.className = `outcome-tag ${oc.cls}`;
          ocTag.textContent = oc.text;
          meta.appendChild(ocTag);
        }
      }

      if (entry.created_at) {
        const tm = document.createElement("span");
        tm.textContent = formatHistoryTime(entry.created_at);
        meta.appendChild(tm);
      }
      top.appendChild(meta);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "del-btn";
      del.title = "히스토리에서 삭제";
      del.textContent = "×";
      del.addEventListener("click", async () => {
        if (inlineEditId === entry.id) inlineEditId = null;
        await api("/api/history/delete", "POST", { id: entry.id });
        await refreshHistory();
      });
      top.appendChild(del);
      card.appendChild(top);

      if (isAi && entry.question) {
        const qBox = document.createElement("div");
        qBox.className = "history-question";
        qBox.textContent = entry.question;
        card.appendChild(qBox);
      }

      if (isAi && entry.selected_label) {
        const ansPill = document.createElement("div");
        ansPill.className = "history-answer-pill";
        ansPill.textContent = `선택: ${entry.selected_label}`;
        card.appendChild(ansPill);
      }

      const clickItems = (entry.items || []).filter((it) => it.kind === "click");
      const keyItems = (entry.items || []).filter((it) => it.kind === "key");
      if (clickItems.length > 0 || keyItems.length > 0) {
        const refsWrap = document.createElement("div");
        refsWrap.className = "history-refs";
        clickItems.forEach((it) => {
          const b = document.createElement("span");
          b.className = "ref-badge";
          b.style.background = COLOR_HEX[it.color] || "#2563eb";
          b.textContent = it.ref || "요소";
          refsWrap.appendChild(b);
        });
        if (keyItems.length > 0) {
          const kb = document.createElement("span");
          kb.className = "key-badge";
          kb.textContent = `키 ${keyItems.length}회`;
          refsWrap.appendChild(kb);
        }
        card.appendChild(refsWrap);
      }

      if (!isAi || entry.note) {
        const noteBox = document.createElement("div");
        noteBox.className = entry.note ? "history-note" : "history-note empty";
        noteBox.textContent = entry.note ? entry.note : "(추가 설명 없음)";
        card.appendChild(noteBox);
      }

      const actions = document.createElement("div");
      actions.className = "history-actions";

      const hasCaptureItems = clickItems.length > 0 || keyItems.length > 0;
      if (!isAi || hasCaptureItems) {
        const loadBtn = document.createElement("button");
        loadBtn.type = "button";
        loadBtn.className = "btn btn-outline btn-xs";
        loadBtn.textContent = "편집 불러오기";
        loadBtn.addEventListener("click", async () => {
          const res = await api("/api/history/load", "POST", { id: entry.id });
          if (res && res.ok) {
            el("noteInput").value = (res.entry && res.entry.note) || "";
            inlineEditId = null;
            activeTab = "capture";
            if (res.state) render(res.state);
            showToast("이전 프롬프트를 편집창으로 불러왔습니다");
            el("noteInput").focus();
          }
        });
        actions.appendChild(loadBtn);

        const editNoteBtn = document.createElement("button");
        editNoteBtn.type = "button";
        editNoteBtn.className = "btn btn-soft btn-xs";
        editNoteBtn.textContent = inlineEditId === entry.id ? "편집 닫기" : "설명만 바꿔 복사";
        editNoteBtn.addEventListener("click", () => {
          inlineEditId = inlineEditId === entry.id ? null : entry.id;
          renderHistoryList(historyEntries);
        });
        actions.appendChild(editNoteBtn);

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn btn-primary btn-xs";
        copyBtn.textContent = "그대로 복사";
        copyBtn.addEventListener("click", async () => {
          const res = await api("/api/history/reuse", "POST", { id: entry.id });
          if (res && res.ok) {
            await refreshHistory();
            showToast(res.copied ? "프롬프트 복사 완료" : "프롬프트 저장 완료");
          }
        });
        actions.appendChild(copyBtn);
      } else {
        const qaCopyBtn = document.createElement("button");
        qaCopyBtn.type = "button";
        qaCopyBtn.className = "btn btn-outline btn-xs";
        qaCopyBtn.textContent = "질문/답변 복사";
        qaCopyBtn.addEventListener("click", async () => {
          const res = await api("/api/clipboard", "POST", { text: formatAiQaCopyText(entry) });
          showToast(res && res.copied ? "질문/답변 클립보드 복사 완료" : "복사 실패");
        });
        actions.appendChild(qaCopyBtn);

        const followBtn = document.createElement("button");
        followBtn.type = "button";
        followBtn.className = "btn btn-soft btn-xs";
        followBtn.textContent = inlineEditId === entry.id ? "편집 닫기" : "후속 프롬프트로 복사";
        followBtn.addEventListener("click", () => {
          inlineEditId = inlineEditId === entry.id ? null : entry.id;
          renderHistoryList(historyEntries);
        });
        actions.appendChild(followBtn);
      }

      card.appendChild(actions);

      if (inlineEditId === entry.id) {
        const editWrap = document.createElement("div");
        editWrap.className = "history-inline-edit";

        const ta = document.createElement("textarea");
        ta.className = "history-inline-textarea";
        ta.value = entry.note || "";
        ta.placeholder = isAi ? "AI에게 보낼 후속 설명을 입력하세요" : "수정할 추가 설명을 입력하세요";

        if (clickItems.length > 0) {
          const chipsWrap = document.createElement("div");
          chipsWrap.className = "chips-wrap";
          clickItems.forEach((it) => {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "chip-btn";
            chip.textContent = `+${it.ref}`;
            chip.style.borderColor = COLOR_HEX[it.color] || "#94a3b8";
            chip.style.color = COLOR_HEX[it.color] || "#0f172a";
            chip.addEventListener("click", () => insertTextAtCursor(ta, it.ref));
            chipsWrap.appendChild(chip);
          });
          editWrap.appendChild(chipsWrap);
        }

        editWrap.appendChild(ta);

        const inlineBtns = document.createElement("div");
        inlineBtns.className = "history-inline-btns";

        const cancelEditBtn = document.createElement("button");
        cancelEditBtn.type = "button";
        cancelEditBtn.className = "btn btn-outline btn-xs";
        cancelEditBtn.textContent = "취소";
        cancelEditBtn.addEventListener("click", () => {
          inlineEditId = null;
          renderHistoryList(historyEntries);
        });
        inlineBtns.appendChild(cancelEditBtn);

        const saveCopyBtn = document.createElement("button");
        saveCopyBtn.type = "button";
        saveCopyBtn.className = "btn btn-primary btn-xs";
        saveCopyBtn.textContent = "프롬프트 복사";
        saveCopyBtn.addEventListener("click", async () => {
          const res = await api("/api/history/reuse", "POST", { id: entry.id, note: ta.value.trim() });
          if (res && res.ok) {
            inlineEditId = null;
            await refreshHistory();
            showToast(res.copied ? "설명 변경 후 프롬프트 복사 완료" : "설명 변경 후 프롬프트 저장 완료");
          }
        });
        inlineBtns.appendChild(saveCopyBtn);

        editWrap.appendChild(inlineBtns);
        card.appendChild(editWrap);
      }

      list.appendChild(card);
    });
  }

  async function refreshHistory() {
    try {
      const res = await api("/api/history");
      if (res && res.ok) {
        historyEntries = res.entries || [];
        if (appState) loadedHistoryVersion = appState.history_version ?? -1;
        renderHistoryList(historyEntries);
      }
    } catch (_) {}
  }

  function render(st) {
    appState = st;
    const info = statusInfo(st);
    el("pillDot").className = `status-dot ${info.cls}`;
    el("cardDot").className = `status-dot ${info.cls}`;
    el("pillStatusText").textContent = info.text;

    const histCount = Number(st.history_count || 0);
    const histBadge = el("historyCountBadge");
    histBadge.textContent = String(histCount);
    histBadge.classList.toggle("hidden", histCount <= 0);

    const prompt = st.prompt;
    const isChoice = Boolean(prompt && prompt.mode === "choice");
    const isRecordMode = Boolean(!prompt || prompt.mode !== "choice");

    if (prompt || st.recording) {
      activeTab = "capture";
      if (!uiExpanded) setExpanded(true);
    }

    el("choicePanel").classList.toggle("hidden", !isChoice);
    el("recordPanel").classList.toggle("hidden", isChoice);

    if (isChoice) {
      el("modeBadge").textContent = "선택 / 승인";
      el("choiceQuestion").textContent = prompt.question || "";
      el("fallbackWrap").classList.toggle("hidden", !prompt.allow_pick_fallback);
      renderChoiceOptions(prompt);
      el("noteSection").classList.remove("hidden");
      el("chipsRow").classList.add("hidden");
      el("clearItemsBtn").classList.add("hidden");
      el("submitBtn").classList.add("hidden");
      el("cancelBtn").textContent = "취소";
    } else if (isRecordMode) {
      const isPass = st.record_mode === "passthrough";
      const onHistory = activeTab === "history";

      el("modeBlockBtn").classList.toggle("active", !onHistory && !isPass);
      el("modePassBtn").classList.toggle("active", !onHistory && isPass);
      el("historyTabBtn").classList.toggle("active", onHistory);

      el("captureWorkspace").classList.toggle("hidden", onHistory);
      el("historyPanel").classList.toggle("hidden", !onHistory);
      el("noteSection").classList.toggle("hidden", onHistory);

      if (onHistory) {
        el("modeBadge").textContent = "히스토리";
        el("clearItemsBtn").classList.add("hidden");
        el("submitBtn").classList.add("hidden");
        el("cancelBtn").textContent = "닫기";
        if (st.history_version !== loadedHistoryVersion && inlineEditId === null) {
          refreshHistory();
        } else if (historyEntries.length === 0 && histCount > 0 && inlineEditId === null) {
          refreshHistory();
        }
      } else {
        el("modeBadge").textContent = prompt
          ? (prompt.mode === "sequence" ? "과정 전체" : "클릭 질문")
          : (isPass ? "과정 전체" : "클릭 질문");

        const banner = el("recordPromptBanner");
        if (prompt && prompt.question) {
          banner.textContent = prompt.question;
          banner.classList.remove("hidden");
        } else {
          banner.classList.add("hidden");
        }

        const liveLbl = el("recordLiveLabel");
        liveLbl.textContent = st.recording ? "● 녹화중 · ESC 중단" : "일시정지";
        liveLbl.className = `live-pill ${st.recording ? "on" : "off"}`;

        const recBtn = el("toggleRecordBtn");
        recBtn.textContent = st.recording ? "일시정지" : "녹화";
        recBtn.className = `btn btn-record-lg ${st.recording ? "btn-record-pause" : "btn-record-start"}`;

        renderItems(st.items || []);

        el("submitBtn").classList.remove("hidden");
        el("submitBtn").textContent = prompt ? "전달" : "프롬프트 복사";
        el("cancelBtn").textContent = prompt ? "취소" : "닫기";
      }
    }
  }

  // Event bindings
  el("pillStatusBtn").addEventListener("click", () => setExpanded(true));
  el("collapseBtn").addEventListener("click", () => setExpanded(false));

  el("pillPickBtn").addEventListener("click", async () => {
    activeTab = "capture";
    await setExpanded(true);
    await api("/api/record/start", "POST", {});
  });

  const doStop = async () => {
    const res = await api("/api/emergency-stop", "POST", {});
    showToast(`긴급중지 완료 (해제된 테두리/중단됨)`);
    await setExpanded(false);
    return res;
  };
  el("pillStopBtn").addEventListener("click", doStop);
  el("cardStopBtn").addEventListener("click", doStop);

  el("switchToPickBtn").addEventListener("click", async () => {
    activeTab = "capture";
    await api("/api/prompt/switch-to-pick", "POST", {});
  });

  el("modeBlockBtn").addEventListener("click", async () => {
    activeTab = "capture";
    const res = await api("/api/record/mode", "POST", { mode: "block" });
    if (res && res.state) render(res.state);
  });
  el("modePassBtn").addEventListener("click", async () => {
    activeTab = "capture";
    const res = await api("/api/record/mode", "POST", { mode: "passthrough" });
    if (res && res.state) render(res.state);
  });
  el("historyTabBtn").addEventListener("click", async () => {
    activeTab = "history";
    inlineEditId = null;
    if (appState) render(appState);
    await refreshHistory();
  });

  el("clearHistoryBtn").addEventListener("click", async () => {
    inlineEditId = null;
    await api("/api/history/clear", "POST", {});
    await refreshHistory();
  });

  el("histFilterAllBtn").addEventListener("click", () => {
    historyFilter = "all";
    renderHistoryList(historyEntries);
  });
  el("histFilterUserBtn").addEventListener("click", () => {
    historyFilter = "user_to_ai";
    renderHistoryList(historyEntries);
  });
  el("histFilterAiBtn").addEventListener("click", () => {
    historyFilter = "ai_to_user";
    renderHistoryList(historyEntries);
  });

  el("toggleRecordBtn").addEventListener("click", () => {
    if (appState && appState.recording) {
      api("/api/record/stop", "POST", {});
    } else {
      api("/api/record/start", "POST", {});
    }
  });

  el("clearItemsBtn").addEventListener("click", () => api("/api/record/clear", "POST", {}));

  el("submitBtn").addEventListener("click", async () => {
    const note = el("noteInput").value.trim();
    const res = await api("/api/submit", "POST", { note });
    if (res.ok) {
      el("noteInput").value = "";
      if (res.mode === "inbox") {
        showToast(res.copied ? "프롬프트 복사 완료" : "프롬프트 저장 완료");
        setTimeout(() => setExpanded(false), 650);
      } else {
        await setExpanded(false);
      }
    }
  });

  el("cancelBtn").addEventListener("click", async () => {
    el("noteInput").value = "";
    await api("/api/cancel", "POST", {});
    await setExpanded(false);
  });

  // SSE subscription
  function connectEvents() {
    const es = new EventSource(`/api/events?token=${encodeURIComponent(TOKEN)}`);
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state" && msg.state) {
          render(msg.state);
        } else if (msg.type === "notice" && msg.message) {
          showToast(msg.message);
        }
      } catch (_) {}
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectEvents, 1200);
    };
  }

  api("/api/state").then((res) => {
    if (res && res.state) render(res.state);
  });
  connectEvents();
})();
