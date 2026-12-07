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

  function insertChipAtCursor(tokenText) {
    const ta = el("noteInput");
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

  function render(st) {
    appState = st;
    const info = statusInfo(st);
    el("pillDot").className = `status-dot ${info.cls}`;
    el("cardDot").className = `status-dot ${info.cls}`;
    el("pillStatusText").textContent = info.text;

    const badge = el("inboxBadge");
    badge.textContent = String(st.inbox_count || 0);
    badge.classList.toggle("hidden", !(st.inbox_count > 0));

    const prompt = st.prompt;
    const isChoice = Boolean(prompt && prompt.mode === "choice");
    const isRecordMode = Boolean(!prompt || prompt.mode !== "choice");

    if (prompt && !uiExpanded) {
      setExpanded(true);
    }

    el("choicePanel").classList.toggle("hidden", !isChoice);
    el("recordPanel").classList.toggle("hidden", isChoice);

    if (isChoice) {
      el("modeBadge").textContent = "선택 / 승인";
      el("choiceQuestion").textContent = prompt.question || "";
      el("fallbackWrap").classList.toggle("hidden", !prompt.allow_pick_fallback);
      renderChoiceOptions(prompt);
      el("chipsRow").classList.add("hidden");
      el("clearItemsBtn").classList.add("hidden");
      el("submitBtn").classList.add("hidden");
      el("cancelBtn").textContent = "취소";
    } else if (isRecordMode) {
      el("modeBadge").textContent = prompt ? (prompt.mode === "sequence" ? "시퀀스 녹화" : "요소 지정") : "선제 캡처";
      const banner = el("recordPromptBanner");
      if (prompt && prompt.question) {
        banner.textContent = prompt.question;
        banner.classList.remove("hidden");
      } else {
        banner.classList.add("hidden");
      }

      const isPass = st.record_mode === "passthrough";
      el("modeBlockBtn").classList.toggle("active", !isPass);
      el("modePassBtn").classList.toggle("active", isPass);
      el("captureKeysChk").checked = Boolean(st.capture_keys);
      el("captureKeysChk").disabled = !isPass;
      el("captureKeysLabel").classList.toggle("disabled", !isPass);

      const liveLbl = el("recordLiveLabel");
      liveLbl.textContent = st.recording ? "● 녹화중 · ESC 중단" : "일시정지";
      liveLbl.className = `live-pill ${st.recording ? "on" : "off"}`;
      el("toggleRecordBtn").textContent = st.recording ? "녹화 일시정지" : "녹화 재개";

      renderItems(st.items || []);

      el("submitBtn").classList.remove("hidden");
      el("submitBtn").textContent = prompt ? "전달" : "대기열 저장 + 요약 복사";
      el("cancelBtn").textContent = prompt ? "취소" : "닫기";
    }
  }

  // Event bindings
  el("pillStatusBtn").addEventListener("click", () => setExpanded(true));
  el("collapseBtn").addEventListener("click", () => setExpanded(false));

  el("pillPickBtn").addEventListener("click", async () => {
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
    await api("/api/prompt/switch-to-pick", "POST", {});
  });

  el("modeBlockBtn").addEventListener("click", () => api("/api/record/mode", "POST", { mode: "block" }));
  el("modePassBtn").addEventListener("click", () => api("/api/record/mode", "POST", { mode: "passthrough" }));
  el("captureKeysChk").addEventListener("change", (ev) => {
    api("/api/record/mode", "POST", { capture_keys: Boolean(ev.target.checked) });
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
        showToast(res.copied ? "대기열 저장 및 클립보드 복사 완료" : "대기열 저장 완료");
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
