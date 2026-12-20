const state = {
  config: null,
  status: "idle",
  floating: { visible: false, view: "composer" },
  liveActive: false,
  theme: "dark",
  tasks: [],
  toastTimer: null,
};

const el = (id) => document.getElementById(id);

function showToast(msg, ms = 2200) {
  const t = el("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setSwitch(id, on) {
  const b = el(id);
  if (b) b.setAttribute("aria-checked", on ? "true" : "false");
}

function cleanDeviceLabel(raw) {
  let s = String(raw || "").trim();
  if (!s) return "Default microphone";
  // Windows MME truncates device names at 31 chars leaving dangling parens like "(Realtek(R) Au"
  const opens = (s.match(/\(/g) || []).length;
  const closes = (s.match(/\)/g) || []).length;
  if (opens > closes) {
    s = s.replace(/\s*\([^)]*$/, "").trim();
  }
  return s || "Default microphone";
}

function applyTheme(theme) {
  state.theme = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", state.theme);
  const ts = el("themeSelect");
  if (ts) ts.value = state.theme;
  const ti = el("themeIcon");
  if (ti) {
    ti.innerHTML =
      state.theme === "dark"
        ? `<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>`
        : `<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>`;
  }
}

let navMorph = null;
let modeMorph = null;

async function showSkills() {
  const list = el("skillList");
  try {
    const response = await fetch("/api/skills");
    if (!response.ok) throw new Error();
    const skills = await response.json();
    list.replaceChildren();
    for (const skill of skills) {
      const row = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = skill.name;
      row.append(name, document.createElement("br"), skill.description || skill.file);
      list.append(row);
    }
    if (!skills.length) list.textContent = "No playbooks installed.";
  } catch {
    list.textContent = "Could not load skills. Reopen this tab to retry.";
  }
}

function traceStep(msg) {
  const detail = {
    grounding: () => [msg.window, msg.elements + " targets", ...msg.skills].join(" · "),
    route: () => msg.route?.model,
    action: () => [msg.result || (msg.ok ? "ok" : "failed"), msg.text].join(" · "),
    approval_required: () => msg.reason,
    steer: () => msg.text,
    task_result: () => msg.status + " · " + msg.summary,
    log: () => msg.level === "error" && msg.text
  };
  if (!Object.hasOwn(detail, msg.type)) return;
  const value = detail[msg.type]();
  if (!value) return;
  const trace = el("stepTrace");
  if (!trace.childElementCount) trace.textContent = "";
  const row = document.createElement("div");
  row.textContent = [new Date().toLocaleTimeString(), msg.step && "#" + msg.step, msg.type, value].filter(Boolean).join("  ");
  trace.prepend(row);
  while (trace.childElementCount > 60) trace.lastElementChild.remove();
}

function switchView(view) {
  if (view === "skills") showSkills();
  if (view === "settings") pulseUpdate("status");
  document.querySelectorAll(".nav-item").forEach((b) =>
    b.classList.toggle("active", b.dataset.view === view)
  );
  document.querySelectorAll(".view").forEach((v) =>
    v.classList.toggle("active", v.id === `view-${view}`)
  );
  if (navMorph) navMorph.sync();
  if (view === "models") {
    renderPool();
    renderProviders();
    window.PulseFluid?.hydrate(el("view-models"));
  }
  if (view === "redirect") {
    renderRedirect();
    window.PulseFluid?.hydrate(el("view-redirect"));
  }
  if (view === "settings") {
    refreshNotchPreview();
  }
}

function setHasThread(has) {
  el("homeStage").classList.toggle("has-thread", Boolean(has));
}

function appendMessage(kind, text) {
  setHasThread(true);
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.textContent = text;
  el("thread").appendChild(div);
  window.PulseFluid?.animateMessageIn(div);
  const sc = el("chatScroll");
  sc.scrollTop = sc.scrollHeight;
}

function isRunningSession() {
  return Boolean(state.floating.visible || state.config?.video_buffer?.active || state.liveActive);
}

function autoResizeComposer() {
  const ta = el("composerInput");
  ta.style.height = "auto";
  ta.style.height = `${Math.min(140, Math.max(26, ta.scrollHeight))}px`;
}

function updateControls() {
  const busy = state.status !== "idle";
  el("sendIcon").classList.toggle("hidden", busy);
  el("stopIcon").classList.toggle("hidden", !busy);
  el("composerInput").placeholder = busy
    ? "Update Pulse while it works…"
    : "Ask or tell Pulse what to do…";

  const on = isRunningSession();
  const pBtn = el("powerBtn");
  el("powerBtnLabel").textContent = on ? "Stop" : "Start";
  pBtn.classList.toggle("is-on", on);

  el("pillToggleBtn").textContent = state.floating.visible ? "Hide pill" : "Show pill";

  const scrOn = Boolean(state.config?.screen_access_active);
  el("screenBtn").classList.toggle("active", scrOn);
  el("screenBtnLabel").textContent = scrOn ? "Screen on" : "Screen";

  el("micBtn").classList.toggle("listening", state.liveActive);

  const dot = el("sidebarDot");
  const lbl = el("sidebarState");
  if (state.liveActive) {
    dot.className = "status-ring live";
    lbl.textContent = "Listening";
  } else if (on) {
    dot.className = "status-ring on";
    lbl.textContent = busy ? "Working" : "Ready";
  } else {
    dot.className = "status-ring";
    lbl.textContent = "Off";
  }
}

/* Custom Model Popover */
function renderModelPopover() {
  const pool = state.config?.model_pool || {};
  const alive = pool.alive || [];
  const active = state.config?.active_model || "";
  el("modelMenuLabel").textContent = active || "Select model";
  el("poolMeta").textContent = alive.length ? `${alive.length} active` : "";

  const list = el("modelPopoverList");
  const rows = alive.length
    ? alive
    : active
    ? [{ id: active, ms: 0 }]
    : [];

  if (!rows.length) {
    list.innerHTML = `<div class="group-empty" style="padding:10px;">Scan pool to load models</div>`;
    return;
  }

  list.innerHTML = "";
  rows.forEach((m) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pop-item${m.id === active ? " selected" : ""}`;
    btn.innerHTML = `
      <span class="pop-name">${esc(m.id)}</span>
      <span class="pop-meta">
        ${m.ms ? `${Number(m.ms)} ms` : ""}
        ${m.id === active ? `<svg class="pop-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>` : ""}
      </span>
    `;
    btn.addEventListener("click", () => {
      closeModelPopover();
      if (m.id !== active) patchConfig({ active_model: m.id });
    });
    list.appendChild(btn);
  });
}

function toggleModelPopover() {
  const pop = el("modelPopover");
  const opening = pop.classList.contains("hidden");
  pop.classList.toggle("hidden", !opening);
  el("modelMenuBtn").setAttribute("aria-expanded", opening ? "true" : "false");
  if (opening) {
    window.PulseFluid?.animatePopOpen(pop);
    window.PulseFluid?.hydrate(pop);
  }
}

function closeModelPopover() {
  el("modelPopover").classList.add("hidden");
  el("modelMenuBtn").setAttribute("aria-expanded", "false");
}

function syncModeSegmented(mode, immediate = false) {
  const m = mode || "act";
  document.querySelectorAll("#modeSegmented .seg-btn").forEach((b) =>
    b.classList.toggle("active", b.dataset.mode === m)
  );
  if (modeMorph) modeMorph.sync(immediate);
}

const WAVE_THEME_LABELS = {
  cyan: "Ocean — soft sky-blue waves beside your logo",
  silver: "Silver — minimal crystal-white monochrome waves",
  warm: "Amber — warm champagne-gold glow beside your logo",
  aurora: "Aurora — soft teal and mint flowing waves",
  rose: "Coral — gentle warm coral-rose waves",
};

const previewState = {
  mode: "live",
  bg: "color",
  timer: null,
};

function refreshNotchPreview(forceMode) {
  const img = el("notchPreviewImg");
  if (!img) return;
  if (forceMode) {
    previewState.mode = forceMode;
    document.querySelectorAll("#previewModeTabs .pv-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.pmode === forceMode)
    );
  }
  const activeSwatch = document.querySelector("#waveThemeSwatches .wave-swatch.active");
  const params = new URLSearchParams({
    mode: previewState.mode,
    bg: previewState.bg,
    wave_theme: activeSwatch?.dataset.wave || state.config?.notch_wave_theme || "cyan",
    wave_style: el("waveStyleSelect")?.value || state.config?.notch_wave_style || "ribbon",
    edge_style: el("edgeStyleSelect")?.value || state.config?.notch_edge_style || "swept",
    notch_size: el("notchSizeSelect")?.value || state.config?.notch_size || "standard",
    lip_curve: el("lipCurveSelect")?.value || state.config?.notch_lip_curve || "curvy",
    opacity: String(Number(el("opacityRange")?.value || 96) / 100),
    t: String(Date.now()),
  });
  img.src = `/api/floating/preview_image?${params.toString()}`;
}

function scheduleNotchPreview(forceMode) {
  clearTimeout(previewState.timer);
  previewState.timer = setTimeout(() => refreshNotchPreview(forceMode), 40);
}

function syncWaveSwatches(theme) {
  const key = WAVE_THEME_LABELS[theme] ? theme : "cyan";
  document.querySelectorAll("#waveThemeSwatches .wave-swatch").forEach((b) =>
    b.classList.toggle("active", b.dataset.wave === key)
  );
  const desc = el("waveThemeDesc");
  if (desc) desc.textContent = WAVE_THEME_LABELS[key];
}

function applyConfig(cfg) {
  if (!cfg) return;
  state.config = cfg;
  state.floating = cfg.floating || state.floating;
  state.liveActive = Boolean(cfg.live?.active);
  if (cfg.theme) applyTheme(cfg.theme);

  renderModelPopover();
  syncModeSegmented(cfg.mode || "act");

  setSwitch("launchPillSwitch", cfg.floating_on_startup !== false);
  setSwitch("notchSoundSwitch", cfg.notch_sound_enabled !== false);
  setSwitch("voiceRepliesSwitch", cfg.voice_replies_enabled !== false);
  setSwitch("dryRunSwitch", Boolean(cfg.dry_run));
  setSwitch("soundToggleSwitch", cfg.sound_enabled !== false);
  setSwitch("redirectToggleSwitch", Boolean(cfg.redirect_enabled));

  syncWaveSwatches(cfg.notch_wave_theme || "cyan");
  if (el("waveStyleSelect")) el("waveStyleSelect").value = cfg.notch_wave_style || "ribbon";
  if (el("edgeStyleSelect")) el("edgeStyleSelect").value = cfg.notch_edge_style || "swept";
  if (el("notchSizeSelect")) el("notchSizeSelect").value = cfg.notch_size || "standard";
  if (el("lipCurveSelect")) el("lipCurveSelect").value = cfg.notch_lip_curve || "curvy";
  if (el("opacityRange")) {
    const pct = Math.round(Math.max(0.86, Math.min(1.0, Number(cfg.floating_opacity ?? 0.96))) * 100);
    el("opacityRange").value = String(pct);
    if (el("opacityDesc")) el("opacityDesc").textContent = `${pct}%`;
  }
  if (el("autoHideSelect")) {
    const ah = cfg.notch_auto_hide_s;
    el("autoHideSelect").value = ah === 0 || ah === "0" ? "0" : String(ah ?? "3.2");
  }
  refreshNotchPreview();

  el("modelSpeedSelect").value = cfg.reasoning_level || "fast";
  el("mouseSpeedSelect").value = cfg.mouse_speed || "default";
  el("voiceSelect").value = cfg.voice_id || "Kore";
  el("screenPermSelect").value = cfg.screen_permission || "ask";
  el("instructionsInput").value = cfg.custom_instructions || "";
  el("proxyUrlText").textContent = cfg.proxy_url || `http://${location.host}/v1`;
  el("micDesc").textContent = cleanDeviceLabel(cfg.audio_devices?.input);

  const hk = cfg.hotkey?.combo || cfg.floating_hotkey || "alt+shift+space";
  const hs = el("hotkeySelect");
  if ([...hs.options].some((o) => o.value === hk)) hs.value = hk;
  const hh = el("hotkeyHint");
  if (cfg.hotkey?.error) {
    hh.textContent = cfg.hotkey.error;
    hh.classList.remove("hidden");
  } else {
    hh.classList.add("hidden");
  }

  updateControls();
}

async function patchConfig(patch) {
  const res = await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  const data = await res.json();
  applyConfig(data);
  if (data.hotkey_warning) showToast(data.hotkey_warning, 3000);
  return data;
}

/* History */
async function loadTasks() {
  const res = await fetch("/api/tasks?limit=30");
  if (!res.ok) return;
  const data = await res.json();
  state.tasks = data.tasks || [];
  el("tasksDesc").textContent = `${state.tasks.length} saved task${state.tasks.length === 1 ? "" : "s"}`;

  const list = el("historyList");
  if (!state.tasks.length) {
    list.innerHTML = `<div class="history-empty">No recent tasks</div>`;
    return;
  }
  list.innerHTML = "";
  state.tasks.forEach((t) => {
    const row = document.createElement("div");
    row.className = "history-item";
    row.innerHTML = `
      <span class="history-title" title="${esc(t.goal)}">${esc(t.goal)}</span>
      <button class="history-del" title="Remove">×</button>
    `;
    row.querySelector(".history-title").addEventListener("click", async () => {
      switchView("home");
      el("thread").innerHTML = "";
      appendMessage("user", t.goal);
      if (t.summary) appendMessage("assistant", t.summary);
      if (t.resumable) await fetch(`/api/tasks/${t.id}/resume`, { method: "POST" });
    });
    row.querySelector(".history-del").addEventListener("click", async (e) => {
      e.stopPropagation();
      await fetch(`/api/tasks/${t.id}`, { method: "DELETE" });
      loadTasks();
    });
    list.appendChild(row);
  });
  window.PulseFluid?.hydrate(list);
}

/* Models & Keys */
function renderPool() {
  const pool = state.config?.model_pool || {};
  const alive = pool.alive || [];
  const excluded = pool.excluded || [];
  const active = state.config?.active_model || "";

  const list = el("poolList");
  if (!alive.length) {
    list.innerHTML = `<div class="group-empty">No scan yet. Click Scan pool to test available models.</div>`;
  } else {
    list.innerHTML = "";
    alive.forEach((m) => {
      const row = document.createElement("div");
      row.className = "pool-row";
      row.innerHTML = `
        <span class="flat-title">${esc(m.id)}</span>
        <span class="flat-meta${m.id === active ? " ok" : ""}">
          ${Number(m.ms) || 0} ms
          ${m.id === active ? "· Selected" : ""}
        </span>
      `;
      row.addEventListener("click", async () => {
        if (m.id !== active) {
          await patchConfig({ active_model: m.id });
          renderPool();
          showToast(`Model set to ${m.id}`);
        }
      });
      list.appendChild(row);
    });
  }

  const exBox = el("excludedBox");
  const exList = el("excludedList");
  if (excluded.length) {
    exBox.classList.remove("hidden");
    el("excludedSummary").textContent = `Excluded (${excluded.length})`;
    exList.innerHTML = excluded
      .map(
        (m) => `
        <div class="flat-row" style="opacity:0.65;">
          <div class="flat-head">
            <span class="flat-title">${esc(m.id)}</span>
            <span class="flat-meta">${esc(m.status || "Excluded")}</span>
          </div>
        </div>`
      )
      .join("");
  } else {
    exBox.classList.add("hidden");
  }
}

function renderProviders() {
  const list = el("providersList");
  const providers = Object.values((state.config && state.config.providers) || {});
  list.innerHTML = "";
  providers.forEach((p) => {
    const row = document.createElement("div");
    row.className = "flat-row";
    row.innerHTML = `
      <div class="flat-head">
        <div>
          <div class="flat-title">${esc(p.name)}</div>
          <div class="flat-meta">${p.has_key ? `Key saved (${esc(p.api_key_masked)})` : "No key"}</div>
        </div>
        <div class="flat-actions">
          <button class="btn-ghost" data-act="test">Test</button>
          <button class="btn-solid" data-act="save">Save</button>
        </div>
      </div>
      <div class="flat-fields">
        <input type="password" data-f="api_key" placeholder="${p.has_key ? "New key (blank keeps current)" : "API key"}" />
        <input type="text" data-f="base_url" value="${esc(p.base_url || "")}" placeholder="Base URL" />
        <input type="text" data-f="redirect_url" value="${esc(p.redirect_url || "")}" placeholder="Redirect URL (optional)" />
      </div>
    `;
    row.querySelector('[data-act="save"]').addEventListener("click", async () => {
      const payload = {
        base_url: row.querySelector('[data-f="base_url"]').value.trim(),
        redirect_url: row.querySelector('[data-f="redirect_url"]').value.trim(),
      };
      const k = row.querySelector('[data-f="api_key"]').value.trim();
      if (k) payload.api_key = k;
      const res = await fetch(`/api/providers/${encodeURIComponent(p.id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        applyConfig(await res.json());
        renderProviders();
        showToast(`Saved ${p.name}`);
      }
    });
    row.querySelector('[data-act="test"]').addEventListener("click", async () => {
      const btn = row.querySelector('[data-act="test"]');
      btn.textContent = "Testing…";
      const res = await fetch(`/api/providers/${encodeURIComponent(p.id)}/test`, { method: "POST" });
      const data = await res.json();
      btn.textContent = "Test";
      showToast(data.ok ? `${p.name} connected (${data.latency_ms} ms)` : data.error || "Failed", 2800);
    });
    list.appendChild(row);
  });
}

/* Redirect */
function renderRedirect() {
  const providers = Object.values((state.config && state.config.providers) || {});
  const mp = el("ruleMatchProvider");
  const tp = el("ruleTargetProvider");
  mp.innerHTML = `<option value="*">Any provider</option>` + providers.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
  tp.innerHTML = providers.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");

  const rules = (state.config && state.config.redirect_rules) || [];
  const list = el("rulesList");
  if (!rules.length) {
    list.innerHTML = `<div class="group-empty">No redirect rules yet.</div>`;
    return;
  }
  list.innerHTML = "";
  rules.forEach((r) => {
    const row = document.createElement("div");
    row.className = "flat-row";
    row.innerHTML = `
      <div class="flat-head">
        <div>
          <div class="flat-title">${esc(r.name)}</div>
          <div class="flat-meta">${esc(r.mode)} · ${esc(r.match_provider)} → ${esc(r.target_provider)}${r.target_model ? "/" + esc(r.target_model) : ""}</div>
        </div>
        <button class="btn-ghost" data-act="del">Delete</button>
      </div>
    `;
    row.querySelector('[data-act="del"]').addEventListener("click", async () => {
      const res = await fetch(`/api/redirect/rules/${r.id}`, { method: "DELETE" });
      if (res.ok) {
        applyConfig(await res.json());
        renderRedirect();
      }
    });
    list.appendChild(row);
  });
}

/* WebSocket Sync */
function connectWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    traceStep(msg);
    if (msg.type === "hello") {
      applyConfig(msg.config);
      state.status = msg.status || "idle";
      updateControls();
      loadTasks();
    } else if (msg.type === "config") {
      applyConfig(msg.config);
    } else if (msg.type === "floating") {
      state.floating = { visible: msg.visible, view: msg.view };
      updateControls();
    } else if (msg.type === "status") {
      state.status = msg.status || "idle";
      updateControls();
      if (state.status !== "waiting_approval") el("approvalBar").classList.add("hidden");
      if (state.status === "idle") loadTasks();
    } else if (msg.type === "live_status") {
      state.liveActive = Boolean(msg.active);
      updateControls();
    } else if (msg.type === "assistant") {
      appendMessage("assistant", msg.text);
    } else if (msg.type === "action") {
      appendMessage("action", msg.text);
    } else if (msg.type === "log" && msg.level === "error") {
      appendMessage("error", msg.text);
    } else if (msg.type === "approval_required") {
      el("approvalText").textContent = msg.reason || "Confirm this action";
      el("approvalBar").classList.remove("hidden");
    }
  };
  ws.onclose = () => setTimeout(connectWS, 1200);
}

/* Wire Events */
document.querySelectorAll(".nav-item").forEach((btn) =>
  btn.addEventListener("click", () => switchView(btn.dataset.view))
);

el("brandHomeBtn").addEventListener("click", () => switchView("home"));

el("collapseSidebarBtn").addEventListener("click", () => {
  el("shell").classList.add("sidebar-collapsed");
  el("expandSidebarBtn").classList.remove("hidden");
});
el("expandSidebarBtn").addEventListener("click", () => {
  el("shell").classList.remove("sidebar-collapsed");
  el("expandSidebarBtn").classList.add("hidden");
});

el("newTaskBtn").addEventListener("click", () => {
  switchView("home");
  el("thread").innerHTML = "";
  setHasThread(false);
  el("composerInput").value = "";
  autoResizeComposer();
  el("composerInput").focus();
});

/* Model popover */
el("modelMenuBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  toggleModelPopover();
});
el("popoverScanBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  closeModelPopover();
  runPoolScan();
});
document.addEventListener("click", (e) => {
  if (!el("modelPopoverAnchor").contains(e.target)) closeModelPopover();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeModelPopover();
});

/* Suggestions */
document.querySelectorAll(".suggestion").forEach((chip) =>
  chip.addEventListener("click", () => {
    el("composerInput").value = chip.dataset.prompt;
    el("composerForm").dispatchEvent(new Event("submit"));
  })
);

/* Power & Pill */
el("powerBtn").addEventListener("click", async () => {
  const on = isRunningSession();
  const res = await fetch(on ? "/api/session/stop" : "/api/session/start", { method: "POST" });
  const data = await res.json().catch(() => ({}));
  if (data.config) applyConfig(data.config);
});
el("pillToggleBtn").addEventListener("click", () =>
  fetch("/api/floating/toggle", { method: "POST" })
);

/* Composer */
el("composerInput").addEventListener("input", autoResizeComposer);
el("composerInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    el("composerForm").dispatchEvent(new Event("submit"));
  }
});

document.querySelectorAll("#modeSegmented .seg-btn").forEach((btn) =>
  btn.addEventListener("click", () => {
    syncModeSegmented(btn.dataset.mode);
    patchConfig({ mode: btn.dataset.mode });
  })
);

el("screenBtn").addEventListener("click", async () => {
  const allowed = Boolean(state.config?.screen_access_active);
  await fetch("/api/screen/permission", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope: allowed ? "revoke" : "session" }),
  });
});

el("micBtn").addEventListener("click", async () => {
  const button = el("micBtn");
  if (button.disabled) return;
  button.disabled = true;
  const operation = state.liveActive ? "stop" : "start";
  const pending = setTimeout(() => showToast(operation === "start" ? "Connecting voice…" : "Stopping voice…"), 800);
  try {
    const res = await fetch("/api/live/" + operation, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) showToast(data.error || "Could not " + operation + " voice", 3000);
  } catch {
    showToast("Could not reach Pulse. Check the connection.", 3000);
  } finally {
    clearTimeout(pending);
    button.disabled = false;
  }
});

el("composerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ta = el("composerInput");
  if (state.status !== "idle") {
    const val = ta.value.trim();
    if (!val) {
      await fetch("/api/stop", { method: "POST" });
      return;
    }
    ta.value = "";
    autoResizeComposer();
    appendMessage("user", val);
    await fetch("/api/steer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction: val }),
    });
    return;
  }
  const text = ta.value.trim();
  if (!text) return;
  ta.value = "";
  autoResizeComposer();
  appendMessage("user", text);
  const mode = state.config?.mode || "act";
  const res = await fetch("/api/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ goal: text, mode }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    appendMessage("error", err.detail || "Could not start task");
  }
});

el("approveBtn").addEventListener("click", () =>
  fetch("/api/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved: true }),
  })
);
el("denyBtn").addEventListener("click", () =>
  fetch("/api/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved: false }),
  })
);

/* Switches */
el("launchPillSwitch").addEventListener("click", () =>
  patchConfig({ floating_on_startup: !(state.config?.floating_on_startup !== false) })
);
function previewTopNotch(mode = "live", durationMs = 3200) {
  return fetch("/api/floating/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode, duration_ms: durationMs }),
  }).catch(() => {});
}

el("notchSoundSwitch")?.addEventListener("click", async () => {
  const next = !(state.config?.notch_sound_enabled !== false);
  await patchConfig({ notch_sound_enabled: next });
  if (next) {
    fetch("/api/sound/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cue: "notch_open" }),
    }).catch(() => {});
  }
});
document.querySelectorAll("#previewModeTabs .pv-tab").forEach((tab) =>
  tab.addEventListener("click", () => {
    const m = tab.dataset.pmode || "live";
    refreshNotchPreview(m);
    if (state.floating?.visible) previewTopNotch(m);
  })
);
document.querySelectorAll("#previewBgDots .pv-bg").forEach((dot) =>
  dot.addEventListener("click", () => {
    previewState.bg = dot.dataset.pbg || "color";
    document.querySelectorAll("#previewBgDots .pv-bg").forEach((b) =>
      b.classList.toggle("active", b === dot)
    );
    refreshNotchPreview();
  })
);
document.querySelectorAll("#waveThemeSwatches .wave-swatch").forEach((sw) =>
  sw.addEventListener("click", async () => {
    const wave = sw.dataset.wave || "cyan";
    syncWaveSwatches(wave);
    refreshNotchPreview("live");
    await patchConfig({ notch_wave_theme: wave });
    previewTopNotch("live");
  })
);
el("waveStyleSelect")?.addEventListener("change", async (e) => {
  refreshNotchPreview("live");
  await patchConfig({ notch_wave_style: e.target.value });
  previewTopNotch("live");
});
el("edgeStyleSelect")?.addEventListener("change", async (e) => {
  const m = previewState.mode === "tucked" ? "idle" : previewState.mode;
  refreshNotchPreview(m);
  await patchConfig({ notch_edge_style: e.target.value });
  previewTopNotch(m);
});
el("notchSizeSelect")?.addEventListener("change", async (e) => {
  const m = previewState.mode === "tucked" ? "idle" : previewState.mode;
  refreshNotchPreview(m);
  await patchConfig({ notch_size: e.target.value });
  previewTopNotch(m);
});
el("lipCurveSelect")?.addEventListener("change", async (e) => {
  refreshNotchPreview("tucked");
  await patchConfig({ notch_lip_curve: e.target.value });
  previewTopNotch("tucked");
});
el("opacityRange")?.addEventListener("input", (e) => {
  if (el("opacityDesc")) el("opacityDesc").textContent = `${e.target.value}%`;
  scheduleNotchPreview();
});
el("opacityRange")?.addEventListener("change", async (e) => {
  const m = previewState.mode === "tucked" ? "idle" : previewState.mode;
  await patchConfig({ floating_opacity: Number(e.target.value) / 100 });
  previewTopNotch(m);
});
el("autoHideSelect")?.addEventListener("change", async (e) => {
  const sec = Number(e.target.value);
  await patchConfig({ notch_auto_hide_s: sec });
  previewTopNotch("idle", sec > 0 ? Math.min(5000, Math.round(sec * 1000)) : 2600);
});
el("previewWavesBtn")?.addEventListener("click", async () => {
  const res = await previewTopNotch(previewState.mode || "live");
  if (res && res.ok) showToast("Previewing on top edge");
});
el("voiceRepliesSwitch")?.addEventListener("click", () =>
  patchConfig({ voice_replies_enabled: !(state.config?.voice_replies_enabled !== false) })
);
el("testVoiceBtn")?.addEventListener("click", async () => {
  showToast("Playing voice sample…");
  await fetch("/api/voice/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice: el("voiceSelect").value }),
  }).catch(() => {});
});
el("testSoundBtn")?.addEventListener("click", async () => {
  await fetch("/api/sound/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cue: "notch_open" }),
  }).catch(() => {});
});
el("soundToggleSwitch").addEventListener("click", () =>
  patchConfig({ sound_enabled: !(state.config?.sound_enabled !== false) })
);
el("dryRunSwitch").addEventListener("click", () =>
  patchConfig({ dry_run: !state.config?.dry_run })
);
el("redirectToggleSwitch").addEventListener("click", () =>
  patchConfig({ redirect_enabled: !state.config?.redirect_enabled })
);

/* Settings selects & theme */
el("themeBtn").addEventListener("click", () =>
  patchConfig({ theme: state.theme === "dark" ? "light" : "dark" })
);
el("themeSelect").addEventListener("change", (e) => patchConfig({ theme: e.target.value }));
el("hotkeySelect").addEventListener("change", (e) => patchConfig({ floating_hotkey: e.target.value }));
el("modelSpeedSelect").addEventListener("change", (e) => patchConfig({ reasoning_level: e.target.value }));
el("mouseSpeedSelect").addEventListener("change", (e) => patchConfig({ mouse_speed: e.target.value }));
el("voiceSelect").addEventListener("change", (e) => patchConfig({ voice_id: e.target.value }));
el("screenPermSelect").addEventListener("change", (e) => patchConfig({ screen_permission: e.target.value }));

el("saveInstructionsBtn").addEventListener("click", async () => {
  await patchConfig({ custom_instructions: el("instructionsInput").value });
  showToast("Saved instructions");
});

el("copyProxyBtn").addEventListener("click", () => {
  navigator.clipboard?.writeText(el("proxyUrlText").textContent).catch(() => {});
  showToast("Copied proxy URL");
});

async function runPoolScan() {
  const btn = el("scanPoolBtn");
  btn.disabled = true;
  btn.textContent = "Scanning…";
  try {
    const res = await fetch("/api/pool/scan", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.error || "Scan failed", 3000);
      return;
    }
    state.config = { ...(state.config || {}), model_pool: data };
    applyConfig(state.config);
    renderPool();
    showToast(`${data.alive_count} active · ${data.excluded_count} excluded`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Scan pool";
  }
}
el("scanPoolBtn").addEventListener("click", runPoolScan);

el("addProviderForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = el("newProvId").value.trim();
  const res = await fetch(`/api/providers/${encodeURIComponent(id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: el("newProvName").value.trim(),
      kind: el("newProvKind").value,
      base_url: el("newProvUrl").value.trim(),
      api_key: el("newProvKey").value.trim(),
      enabled: true,
    }),
  });
  if (res.ok) {
    applyConfig(await res.json());
    e.target.reset();
    renderProviders();
    showToast(`Added ${id}`);
  }
});

el("ruleForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = await fetch("/api/redirect/rules", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: el("ruleName").value.trim(),
      enabled: true,
      mode: el("ruleMode").value,
      match_provider: el("ruleMatchProvider").value,
      match_model: el("ruleMatchModel").value.trim(),
      target_provider: el("ruleTargetProvider").value,
      target_url: el("ruleTargetUrl").value.trim(),
      target_model: el("ruleTargetModel").value.trim(),
      target_api_key: el("ruleTargetKey").value.trim() || null,
    }),
  });
  if (res.ok) {
    applyConfig(await res.json());
    e.target.reset();
    renderRedirect();
    showToast("Rule added");
  }
});

el("clearTasksBtn").addEventListener("click", async () => {
  for (const t of state.tasks) {
    await fetch(`/api/tasks/${t.id}`, { method: "DELETE" });
  }
  await loadTasks();
  showToast("Cleared task memory");
});

const doQuit = async () => {
  await fetch("/api/quit", { method: "POST" }).catch(() => {});
  window.close();
};
el("quitBtn").addEventListener("click", doQuit);
let updateBusy = false;
let updateApproval = "";
async function pulseUpdate(action) {
  if (updateBusy) return;
  const status = el("updateStatus");
  const check = el("checkUpdateBtn"), install = el("installUpdateBtn"), rollback = el("rollbackBtn");
  if (action === "rollback" && !confirm("Restore the previous version on next launch?")) return;
  if (action === "install" && !confirm("Install this release on next launch? Only install releases from a source you trust.")) return;
  updateBusy = true;
  check.disabled = install.disabled = rollback.disabled = true;
  install.hidden = true;
  status.textContent = action === "install" ? "Verifying and preparing update…" : "Checking version…";
  try {
    const query = action === "install" ? "?approved=" + encodeURIComponent(updateApproval) : "";
    const res = await fetch("/api/updates/" + action + query, {method:"POST", headers:{"X-Pulse-Update":"1"}});
    const info = await res.json();
    if (!res.ok) throw new Error(info.detail || "Update check failed.");
    el("updateTitle").textContent = "Pulse " + info.running + " · " + info.source;
    check.hidden = info.pending;
    rollback.hidden = !info.previous;
    rollback.textContent = "Switch to " + info.previous;
    install.hidden = !info.available;
    if (info.pending) status.textContent = "Version " + info.selected + " is ready. Quit Pulse and reopen it to switch.";
    else if (info.available) {
      updateApproval = info.latest + "-" + info.digest;
      install.textContent = "Install " + info.latest + " on restart";
      status.textContent = ("Version " + info.latest + " available. " + info.notes).trim();
    } else if (action === "check") status.textContent = "You have the latest version from this source.";
    else status.textContent = info.source === "Online" ? "Check your configured release channel." : "Checks the updates folder inside Pulse.";
  } catch (err) {
    status.textContent = err.message;
  } finally {
    updateBusy = check.disabled = install.disabled = rollback.disabled = false;
  }
}
el("checkUpdateBtn").onclick = () => pulseUpdate("check");
el("installUpdateBtn").onclick = () => pulseUpdate("install");
el("rollbackBtn").onclick = () => pulseUpdate("rollback");
el("settingsQuitBtn").addEventListener("click", doQuit);

connectWS();
autoResizeComposer();

/* Boot Apple HIG Interruptible Spring Engine (ZERO idle rAF loops!) */
if (window.PulseFluid) {
  window.PulseFluid.hydrate(document);
  navMorph = window.PulseFluid.createMorphIndicator(
    document.querySelector(".nav"),
    ".nav-item",
    "active"
  );
  modeMorph = window.PulseFluid.createMorphIndicator(
    el("modeSegmented"),
    ".seg-btn",
    "active"
  );
  requestAnimationFrame(() => {
    navMorph.sync(true);
    modeMorph.sync(true);
  });
  window.addEventListener("resize", () => {
    navMorph.sync(true);
    modeMorph.sync(true);
  });
}
