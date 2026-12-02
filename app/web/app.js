/* my-rename web UI - no build step, no external dependencies. */
(() => {
  "use strict";

  const state = {
    status: null,
    settings: null,
    tab: "dashboard",
    dashActiveLoading: false,
    items: [],
    itemByPath: new Map(),
    rootItems: new Map(),
    rootGroups: new Map(),
    scan: null,
    selected: new Set(),
    groups: new Map(),
    matchGroupPaths: null,
    mediaLogText: "",
    probeLogText: "",
    previewLogText: "",
    overrides: new Map(),
    pollTimer: null,
    scanTasks: [],
    scanModes: new Map(),
    scanTargets: new Map(),
    scanFastRoots: new Set(),
    scanLogsOpen: new Set(),
    scanTargetPath: "",
    scanRunning: false,
    scanEpoch: 0,
    forceRescan: new Set(),
    reprobeBusy: false,
    pollBusy: false,
    previewBusy: false,
    scanSession: 0,
    planGroups: [],
    planApplied: false,
    conflictPolicies: {},
    reprobePaths: new Set(),
    failureReportItems: [],
    appliedPaths: new Set(),
    autoStates: {},
    itemIssues: {},
    restartLost: {},
    scanSort: "seen_desc",
    scanTabsByRoot: new Map(),
    scanCategoryByRoot: new Map(),
    scanSearchByRoot: new Map(),
    scanSearchModeByRoot: new Map(),
    expandAllByRoot: new Map(),
    scanPages: new Map(),
    scanStatusFilters: new Map(),
    // 设置页有未保存修改时，切回设置页不回填旧值（避免覆盖输入）
    settingsDirty: false,
    previewData: [],
    previewPage: 0,
    previewSort: "mtime_desc",
    previewWarnings: [],
    previewMode: "inplace",
    previewTarget: "",
    collapsedGroups: new Set(),
    expandedGroups: new Set(),
    collapsedSeasons: new Set(),
    expandedSeasons: new Set(),
    collapsedRoots: new Set(),
    matchScope: "file",
    plan: null,
    planPreviewed: false,
    matchPath: null,
    matchChoice: null,
    matchAuto: {},
    matchManualInitial: {},
    mediaCache: new Map(),
    batchId: null,
    cd2Status: null,
    cd2Verified: false,
    lastTemplateField: null,
    pathPickerMode: "dirs",
    pathPickerPurpose: "roots",
    pathPickerPath: "",
    pathPickerParent: "",
    pathPickerSelected: new Set(),
    pathPickerFile: "",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
  // 冗长引擎编码名 -> 通用简称（与后端 normalize_audio_label 对齐），
  // 用于探测缓存里已存在的长名（如 "MP2 (MPEG audio layer 2)"）。
  const shortAudioLabel = (label) => {
    let text = String(label || "").trim();
    if (!text) return "";
    text = text
      .replace(/MPEG\s*audio\s*layer\s*3|layer\s*iii/gi, "MP3")
      .replace(/MPEG\s*audio\s*layer\s*2|layer\s*ii\b/gi, "MP2")
      .replace(/he-?aac/gi, "AAC")
      .replace(/Dolby\s*Digital\s*Plus/gi, "DDP")
      .replace(/Dolby\s*Digital/gi, "DD")
      .replace(/DTS[- ]HD[ -]Master\s*Audio|DTS[- ]HD[ -]MA/gi, "DTS-HD.MA")
      .replace(/Windows\s*Media\s*Audio/gi, "WMA");
    if (text.includes("(")) text = text.replace(/\s*\([^)]*\)/g, "");
    return text.replace(/\s{2,}/g, " ").trim();
  };
  const basename = (path) => String(path || "").split("/").pop() || path;
  const dirname = (path) => {
    const parts = String(path || "").split("/");
    parts.pop();
    return parts.join("/") || "/";
  };
  // 后端 scanner._group_dir 会把 Season 子目录合并到剧集根目录作为状态键；
  // 前端读后端状态时必须用同一套键，否则跨季组读不到任何后端状态。
  const backendDirKey = (path) => {
    const dir = dirname(path);
    const base = dir.split("/").pop() || "";
    return /^(season|s)\s*0?\d+/i.test(base) ? dirname(dir) : dir;
  };
  const SCAN_CONFIG_KEY = "myrename.scanConfig";

  function itemAt(path) {
    return state.itemByPath.get(path);
  }

  function rebuildItemIndexes() {
    state.itemByPath = new Map();
    state.rootItems = new Map();
    state.rootGroups = new Map();
    for (const item of state.items || []) {
      state.itemByPath.set(item.path, item);
      const rootPath = item.rootPath || "";
      if (!state.rootItems.has(rootPath)) state.rootItems.set(rootPath, []);
      state.rootItems.get(rootPath).push(item);
      if (!state.rootGroups.has(rootPath)) state.rootGroups.set(rootPath, new Map());
      const groups = state.rootGroups.get(rootPath);
      const key = item.match && item.match.tmdb_id ? `tmdb:${item.match.tmdb_id}` : `dir:${dirname(item.path)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    }
  }

  function saveScanConfig() {
    try {
      localStorage.setItem(SCAN_CONFIG_KEY, JSON.stringify({
        modes: Array.from(state.scanModes.entries()),
        targets: Array.from(state.scanTargets.entries()),
        force: Array.from(state.forceRescan),
      }));
    } catch (_) {}
  }

  // 页面在后台时暂停轮询，避免持续请求；恢复可见后下一轮自然继续。
  const isPageVisible = () => !document.hidden;

  const OVERRIDES_KEY = "myrename.overrides.v1";
  const OVERRIDES_MAX = 2000;

  // SQLite 是跨设备主存储，localStorage 只在服务暂不可用时兜底。
  function persistOverrides() {
    if (state.overrides.size > OVERRIDES_MAX) {
      toast(`匹配规则超过 ${OVERRIDES_MAX} 条，请先清理不再使用的媒体库`, true);
      return;
    }
    const data = {};
    for (const [path, value] of state.overrides) data[path] = value;
    try { localStorage.setItem(OVERRIDES_KEY, JSON.stringify(data)); } catch (_) {}
    api("/api/overrides", { method: "PUT", body: { overrides: data } })
      .catch((error) => toast(`规则暂未同步到服务器，已保留在本机：${error.message}`, true));
  }

  function loadOverrides(overwrite = true) {
    try {
      const data = JSON.parse(localStorage.getItem(OVERRIDES_KEY) || "null");
      if (!data || typeof data !== "object") return;
      for (const [path, value] of Object.entries(data)) {
        if (value && typeof value === "object" && (overwrite || !state.overrides.has(path))) {
          state.overrides.set(path, value);
        }
      }
    } catch (_) {}
  }

  async function syncOverrides() {
    try {
      const data = await api("/api/overrides");
      const remote = data.overrides || {};
      const hasLocalOnly = Array.from(state.overrides.keys()).some((path) => !(path in remote));
      state.overrides = new Map(Object.entries(remote));
      loadOverrides(false);
      if (hasLocalOnly) persistOverrides();
    } catch (_) {
      // The local cache remains active when the API is temporarily unavailable.
    }
  }

  function setOverride(path, value, persist = true) {
    state.overrides.set(path, value);
    if (persist) persistOverrides();
  }

  function deleteOverride(path) {
    if (!state.overrides.delete(path)) return;
    persistOverrides();
  }

  function loadScanConfig() {
    try {
      const data = JSON.parse(localStorage.getItem(SCAN_CONFIG_KEY) || "null");
      if (!data) return;
      for (const [path, mode] of data.modes || []) state.scanModes.set(path, mode);
      for (const [path, target] of data.targets || []) state.scanTargets.set(path, target);
      for (const path of data.force || []) state.forceRescan.add(path);
    } catch (_) {}
  }

  const fmtSize = (bytes) => {
    const n = Number(bytes) || 0;
    if (n >= 1024 ** 4) return (n / 1024 ** 4).toFixed(2) + " TB";
    if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + " GB";
    if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(0) + " MB";
    return (n / 1024).toFixed(0) + " KB";
  };
  const fmtBitrate = (bps) => {
    const n = Number(bps) || 0;
    if (!n) return "—";
    if (n >= 1e6) return (n / 1e6).toFixed(1) + " Mbps";
    return Math.round(n / 1000) + " kbps";
  };
  const fmtDuration = (seconds) => {
    const total = Math.round(Number(seconds) || 0);
    if (!total) return "—";
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return [h, m, s].map((v, i) => (i === 0 ? String(v) : String(v).padStart(2, "0"))).join(":");
  };
  const fmtEta = (seconds) => {
    if (seconds === null || seconds === undefined) return "";
    const value = Math.max(0, Number(seconds) || 0);
    if (value < 60) return `约 ${Math.ceil(value)} 秒`;
    if (value < 3600) return `约 ${Math.ceil(value / 60)} 分钟`;
    return `约 ${(value / 3600).toFixed(1)} 小时`;
  };
  const fmtDate = (ts) => {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleString("zh-CN", { hour12: false });
  };
  const langName = (code) => ({
    zh: "中文", en: "英语", ja: "日语", ko: "韩语", fr: "法语", de: "德语",
    es: "西班牙语", ru: "俄语", th: "泰语", vi: "越南语", ms: "马来语", id: "印尼语",
  }[code] || code || "—");
  const mediaLabel = (type) => (type === "tv" ? "电视剧" : "电影");
  const jobStatusLabel = (status) => ({
    done: "完成", running: "运行中", queued: "排队", error: "失败", cancelled: "已取消",
  }[status] || status);
  const kindLabel = (kind) => ({ file: "文件", sidecar: "附属", folder: "文件夹" }[kind] || kind);
  const resultLabel = (result) => ({
    renamed: "已改名", would_rename: "将改名", same: "无需改", conflict: "目标冲突",
    missing: "源缺失", skipped: "跳过", error: "失败", restored: "已还原", ok: "可执行",
    undone: "已撤销",
  }[result] || result);
  const conflictPolicyLabel = (policy) => ({
    skip: "跳过", overwrite: "覆盖目标", rename: "两者都保留",
  }[policy] || policy);
  const conflictPolicies = ["skip", "overwrite", "rename"];

  // ------------------------------------------------------------------ API
  async function api(path, options = {}) {
    const opts = { ...options, headers: { ...(options.headers || {}) } };
    if (opts.body && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(path, opts);
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { detail: text }; }
    if (!response.ok) {
      throw new Error(data.detail || `HTTP ${response.status}`);
    }
    return data;
  }

  function toast(message, isError = false) {
    const wrap = $("#toast-wrap");
    if (!wrap) return;
    const node = document.createElement("div");
    node.className = "toast show" + (isError ? " err" : "");
    node.textContent = message;
    wrap.appendChild(node);
    // 最多同时保留 3 条，新的追加到底部，旧的先移除。
    while (wrap.children.length > 3) wrap.removeChild(wrap.firstChild);
    const ttl = isError ? 8000 : 3600;
    setTimeout(() => {
      node.classList.remove("show");
      setTimeout(() => node.remove(), 250);
    }, ttl);
  }

  function confirmDialog(message, options = {}) {
    const modal = $("#confirm-modal");
    if (!modal) return Promise.resolve(window.confirm(message));
    const okBtn = $("#btn-confirm-ok");
    const cancelBtn = $("#btn-confirm-cancel");
    const hint = $(".confirm-hint", modal);
    $("#confirm-title").textContent = options.title || "确认操作";
    $("#confirm-message").textContent = message;
    okBtn.textContent = options.okText || "确定";
    okBtn.classList.toggle("danger", !!options.danger);
    okBtn.classList.toggle("primary", !options.danger);
    if (hint) hint.textContent = options.danger ? "Esc 取消（危险操作，请点击确认）" : "Esc 取消 · Enter 确认";
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        okBtn.removeEventListener("click", onOk);
        cancelBtn.removeEventListener("click", onCancel);
        okBtn.removeEventListener("keydown", onOkKey);
        modal.removeEventListener("cancel", onEsc);
        modal.removeEventListener("click", onBackdrop);
        if (modal.open) modal.close();
        resolve(value);
      };
      const onOk = () => finish(true);
      const onCancel = () => finish(false);
      // 危险操作：回车不触发确认，避免误按（Esc 仍可取消）。
      const onOkKey = (event) => { if (options.danger && event.key === "Enter") event.preventDefault(); };
      const onEsc = (event) => { event.preventDefault(); finish(false); };
      const onBackdrop = (event) => { if (event.target === modal) finish(false); };
      okBtn.addEventListener("click", onOk);
      cancelBtn.addEventListener("click", onCancel);
      okBtn.addEventListener("keydown", onOkKey);
      modal.addEventListener("cancel", onEsc);
      modal.addEventListener("click", onBackdrop);
      modal.showModal();
      (options.danger ? cancelBtn : okBtn).focus();
    });
  }

  async function copyText(text, label = "内容") {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(String(text));
    } catch (_) {
      const area = document.createElement("textarea");
      area.value = String(text);
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); } catch (_) {}
      area.remove();
    }
    toast(`已复制${label}`);
  }

  function setBusy(button, busy, label) {
    if (!button) return;
    if (busy) {
      button.dataset.original = button.textContent;
      button.textContent = label || "处理中…";
      button.disabled = true;
    } else {
      button.textContent = button.dataset.original || button.textContent;
      button.disabled = false;
    }
  }

  // ------------------------------------------------------------------ navigation
  function showTab(name, updateHash = true) {
    state.tab = name;
    if (updateHash) {
      try { history.replaceState(null, "", "#" + name); } catch (_) {}
    }
    $$(".nav-item").forEach((btn) => {
      const active = btn.dataset.goto === name;
      btn.classList.toggle("active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    $$(".page").forEach((page) => page.classList.toggle("active", page.id === "page-" + name));
    if (name === "settings") {
      // 有未保存修改时不回填旧值，避免切页丢输入；保存后才会重置。
      if (!state.settingsDirty) fillSettings();
      restoreSettingsTab();
    }
    if (name === "cd2") loadCd2().catch((error) => toast(error.message, true));
    if (name === "dashboard") {
      loadStatus().catch(() => {});
      loadDashboardActive().catch(() => {});
    }
    updateSelection();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ------------------------------------------------------------------ settings tabs
  const SETTINGS_TAB_KEY = "myrename.settingsTab";
  const SETTINGS_TABS = ["tmdb", "probe", "scan", "template"];

  function applySettingsTab(name) {
    if (!SETTINGS_TABS.includes(name)) name = "tmdb";
    $$(".settings-tab").forEach((btn) => {
      const active = btn.dataset.settingsTab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.tabIndex = active ? 0 : -1;
    });
    $$("[data-settings-pane]").forEach((pane) => {
      const key = pane.dataset.settingsPane;
      pane.id = `settings-pane-${key}`;
      pane.setAttribute("role", "tabpanel");
      pane.setAttribute("aria-labelledby", `settings-tab-${key}`);
      pane.classList.toggle("hidden", key !== name);
    });
  }

  function readSavedSettingsTab() {
    try { return localStorage.getItem(SETTINGS_TAB_KEY) || "tmdb"; } catch (_) { return "tmdb"; }
  }

  function restoreSettingsTab() {
    applySettingsTab(readSavedSettingsTab());
  }

  function initSettingsTabs() {
    $$(".settings-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const name = btn.dataset.settingsTab;
        applySettingsTab(name);
        try { localStorage.setItem(SETTINGS_TAB_KEY, name); } catch (_) {}
      });
      btn.addEventListener("keydown", (event) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const tabs = $$(".settings-tab");
        const current = tabs.indexOf(btn);
        const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
          : (current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
        tabs[next].click();
        tabs[next].focus();
      });
    });
    restoreSettingsTab();
  }

  // ------------------------------------------------------------------ status
  async function loadStatus() {
    state.status = await api("/api/status");
    renderStatus();
  }

  async function loadDashboardActive() {
    if (state.dashActiveLoading) return;
    state.dashActiveLoading = true;
    try {
      const jobs = await api("/api/jobs?limit=30");
      const active = (jobs || []).filter((job) => job.kind === "scan" && ["queued", "running"].includes(job.status));
      const card = $("#dash-active-card");
      const list = $("#dash-active-list");
      if (!card || !list) return;
      if (!active.length) {
        card.classList.add("hidden");
        return;
      }
      card.classList.remove("hidden");
      $("#dash-active-count").textContent = active.length;
      list.innerHTML = active.map((job) => {
        const meta = job.meta || {};
        const total = Number(job.total || 0);
        const done = Number(job.done || 0);
        const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
        const paused = !!job.paused;
        const queueText = job.queue_position ? ` · 第 ${job.queue_position} 位` : "";
        const status = paused ? "已暂停" : (job.status === "queued" ? `排队中${queueText}` : "扫描中");
        const progressText = total ? `${done}/${total}` : `已发现 ${job.discovered || 0}`;
        const etaText = job.eta_seconds !== null && job.eta_seconds !== undefined ? `预计剩余 ${fmtEta(job.eta_seconds)}` : "等待可估算进度";
        const phases = Object.entries(job.phase_counts || {})
          .map(([key, count]) => `${statusText(key)} ${count}`).slice(0, 4).join(" · ");
        return `<div class="dash-active-row" data-dash-active="${esc(job.id)}">
          <div class="dash-active-head">
            <strong>${esc(meta.root_name || meta.root || job.id)}</strong>
            <span class="badge ${paused ? "warn" : ""}">${esc(status)}</span>
            <span class="muted">${meta.mode === "organize" ? "目录整理" : "原地"}</span>
            ${meta.auto ? `<span class="badge ok">自动整理</span>` : `<span class="badge">仅扫描</span>`}
            <button class="btn tiny ghost" data-dash-pause="${esc(job.id)}" data-paused="${paused ? "1" : "0"}" aria-label="${paused ? "继续" : "暂停"} ${esc(meta.root_name || meta.root || job.id)}">${paused ? "继续" : "暂停"}</button>
            <button class="btn tiny ghost" data-goto="scan">查看任务</button>
          </div>
          <div class="dash-active-path">${esc(meta.root || "")}</div>
          <div class="progress" role="progressbar" aria-label="${esc(meta.root_name || "扫描进度")}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><div class="progress-bar" style="width:${pct}%"></div></div>
          <div class="progress-meta"><span>${esc(progressText)}${phases ? ` · ${esc(phases)}` : ""}</span><span>${total ? `${pct}% · ` : "枚举中 · "}${esc(etaText)}</span></div>
          ${job.alert ? `<div class="probe-alert">${esc(job.alert)}</div>` : ""}
        </div>`;
      }).join("");
    } finally {
      state.dashActiveLoading = false;
    }
  }

  function showLog(title, text) {
    $("#log-title").textContent = title;
    const lines = String(text || "暂无日志").split("\n");
    $("#log-content").innerHTML = lines.map((line) => {
      const bad = /ProbeError|探测异常|Forbidden|403|超时|error/i.test(line);
      return `<div class="log-line${bad ? " error" : ""}">${esc(line) || " "}</div>`;
    }).join("");
    $("#log-modal").showModal();
  }

  function groupsForRoot(rootPath) {
    const grouped = state.rootGroups.get(rootPath) || new Map();
    return Array.from(grouped.entries()).map(([key, group]) => ({ key, group }));
  }

  function rootCategoryTab(rootPath) {
    return state.scanCategoryByRoot.get(rootPath) || "all";
  }

  function rootScanCounts(rootPath) {
    const groups = groupsForRoot(rootPath).map((entry) => entry.group);
    const category = rootCategoryTab(rootPath);
    const categoryGroups = category === "all" ? groups : groups.filter((group) => groupCategory(group) === category);
    const task = (state.scanTasks || []).find((entry) => entry.path === rootPath);
    const running = !!task && ["queued", "running"].includes(task.status);
    const buckets = { scanning: 0, pending: 0, done: 0 };
    for (const group of categoryGroups) {
      buckets[groupStatusBucket(group, running)] += 1;
    }
    const categories = {};
    for (const { value } of CATEGORY_TABS) categories[value] = 0;
    for (const group of groups) categories[groupCategory(group)] += 1;
    let tab = state.scanTabsByRoot.get(rootPath);
    if (!["scanning", "pending", "done"].includes(tab)) {
      if (!groups.length) tab = "scanning";
      else if (running && buckets.scanning) tab = "scanning";
      else tab = buckets.pending ? "pending" : "done";
    }
    return {
      groups: groups.length,
      categories,
      category,
      running,
      buckets,
      scanning: buckets.scanning,
      pending: buckets.pending,
      done: buckets.done,
      tab,
      search: state.scanSearchByRoot.get(rootPath) || "",
      searchMode: state.scanSearchModeByRoot.get(rootPath) || "fuzzy",
      expand: state.expandAllByRoot.get(rootPath) || "",
    };
  }

  function rootControlsHtml(rootPath) {
    const counts = rootScanCounts(rootPath);
    const retryable = (state.rootItems.get(rootPath) || []).filter((item) => retryableProbeError(item)).length;
    return `<div class="root-scan-controls" data-root-controls="${esc(rootPath)}">
      <div class="scan-tabs" role="tablist" aria-label="整理状态">
        <button class="scan-tab ${counts.tab === "scanning" ? "active" : ""}" data-root-status-tab="${esc(rootPath)}" data-value="scanning" role="tab" aria-selected="${counts.tab === "scanning"}">扫描识别中 <span class="root-scanning-count">${counts.scanning} 组</span></button>
        <button class="scan-tab ${counts.tab === "pending" ? "active" : ""}" data-root-status-tab="${esc(rootPath)}" data-value="pending" role="tab" aria-selected="${counts.tab === "pending"}">待处理 <span class="root-pending-count">${counts.pending} 组</span></button>
        <button class="scan-tab ${counts.tab === "done" ? "active" : ""}" data-root-status-tab="${esc(rootPath)}" data-value="done" role="tab" aria-selected="${counts.tab === "done"}">已整理 <span class="root-done-count">${counts.done} 组</span></button>
      </div>
      <div class="scan-tabs category-tabs" role="tablist" aria-label="媒体类型">
        <button class="scan-tab ${counts.category === "all" ? "active" : ""}" data-root-category-tab="${esc(rootPath)}" data-value="all" role="tab" aria-selected="${counts.category === "all"}">全部 <span class="root-all-count">${counts.groups} 组</span></button>
        ${CATEGORY_TABS.map(({ value, label }) => `<button class="scan-tab ${counts.category === value ? "active" : ""}" data-root-category-tab="${esc(rootPath)}" data-value="${value}" role="tab" aria-selected="${counts.category === value}">${label} <span class="root-${value}-count">${counts.categories[value]} 组</span></button>`).join("")}
      </div>
      <div class="scan-searchbar">
        <input class="input" data-root-search="${esc(rootPath)}" value="${esc(counts.search)}" placeholder="搜索片名 / 标题 / TMDB ID">
        <div class="scan-search-mode">
          <button type="button" class="${counts.searchMode === "exact" ? "active" : ""}" data-root-search-mode="${esc(rootPath)}" data-value="exact">精确</button>
          <button type="button" class="${counts.searchMode === "fuzzy" ? "active" : ""}" data-root-search-mode="${esc(rootPath)}" data-value="fuzzy">模糊</button>
        </div>
        <button type="button" class="btn tiny ghost" data-root-expand="${esc(rootPath)}">${counts.expand === "closed" ? "全部展开" : "全部折叠"}</button>
      </div>
    </div>`;
  }

  function updateRootScanControls() {
    for (const card of $$("[data-root-card]")) {
      const rootPath = card.dataset.rootCard;
      const controls = card.querySelector("[data-root-controls]");
      if (!controls) continue;
      const counts = rootScanCounts(rootPath);
      for (const key of ["scanning", "pending", "done"]) {
        const node = controls.querySelector(`.root-${key}-count`);
        if (node) node.textContent = `${counts[key]} 组`;
      }
      for (const { value } of CATEGORY_TABS) {
        const node = controls.querySelector(`.root-${value}-count`);
        if (node) node.textContent = `${counts.categories[value]} 组`;
      }
      const allNode = controls.querySelector(".root-all-count");
      if (allNode) allNode.textContent = `${counts.groups} 组`;
      controls.querySelectorAll("[data-root-status-tab]").forEach((button) => {
        const active = button.dataset.value === counts.tab;
        button.classList.toggle("active", active);
        button.setAttribute("aria-selected", active ? "true" : "false");
      });
      controls.querySelectorAll("[data-root-category-tab]").forEach((button) => {
        const active = button.dataset.value === counts.category;
        button.classList.toggle("active", active);
        button.setAttribute("aria-selected", active ? "true" : "false");
      });
      controls.querySelectorAll("[data-root-search-mode]").forEach((button) => {
        const active = button.dataset.value === counts.searchMode;
        button.classList.toggle("active", active);
        button.setAttribute("aria-pressed", active ? "true" : "false");
      });
      const input = controls.querySelector("[data-root-search]");
      if (input && document.activeElement !== input && input.value !== counts.search) input.value = counts.search;
      const expand = controls.querySelector("[data-root-expand]");
      if (expand) {
        const mode = state.expandAllByRoot.get(rootPath) || "";
        expand.textContent = mode === "open" ? "全部折叠"
          : mode === "closed" ? "全部展开"
          : (anyGroupsCollapsed(rootPath) ? "全部展开" : "全部折叠");
      }
    }
  }

  function renderSetupGuide(roots, stats) {
    const card = $("#setup-card");
    const hero = $("#dashboard-hero");
    if (!card || !hero) return;
    const returning = roots.length > 0 && (state.items.length > 0 || Number(stats.probe_cache || 0) > 0 || Number(stats.batches || 0) > 0);
    card.classList.toggle("hidden", returning);
    hero.classList.toggle("compact", returning);
    const prefs = (state.status && state.status.settings && state.status.settings.scan_prefs) || {};
    const targetsReady = roots.length > 0 && roots.every((root) => {
      const mode = state.scanModes.get(root.path) || (prefs[root.path] || {}).mode || "organize";
      return mode === "inplace" || !!(state.scanTargets.get(root.path) || (prefs[root.path] || {}).target_root);
    });
    const steps = [
      ["tmdb", !!state.status.settings.tmdb_configured, "Token 已配置，可测试连接", "填写 Token 并测试连接"],
      ["cd2", state.cd2Verified || roots.length > 0, "CD2 地址已验证或已有媒体库", "确认已有 CD2 地址可达"],
      ["roots", roots.length > 0, `已添加 ${roots.length} 个媒体库`, "选择需要整理的目录"],
      ["target", targetsReady, "所有媒体库均已确认整理方式与目标", "目录整理需逐库选择目标；原地模式不移动文件"],
      ["sample", state.items.length > 0 || Number(stats.probe_cache || 0) > 0, "已有扫描结果，请核对匹配和名称", "先仅扫描一个媒体库，检查匹配和最终名称"],
    ];
    for (const [key, ready, doneText, pendingText] of steps) {
      const item = card.querySelector(`[data-setup-step="${key}"]`);
      if (!item) continue;
      item.classList.toggle("done", ready);
      const text = item.querySelector("[data-setup-state]");
      if (text) text.textContent = ready ? doneText : pendingText;
    }
  }

  function syncGlobalPauseButton() {
    const button = $("#btn-pause-all");
    if (!button) return;
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    const resume = active.length > 0 && active.every((task) => task.paused);
    button.textContent = resume ? "全部继续" : "全部暂停";
    button.disabled = !active.length;
    button.setAttribute("aria-pressed", resume ? "true" : "false");
  }

  function renderStatus() {
    const status = state.status;
    if (!status) return;
    const ff = status.engines.ffprobe;
    const mi = status.engines.mediainfo;
    const ready = ff.available && mi.available;
    $("#engine-dot").className = "dot " + (ready ? "ok" : "warn");
    const ffv = (ff.version || "missing").replace(/^ffprobe\s+/, "");
    const miv = (mi.version || "missing").replace(/^MediaInfoLib\s*-\s*v?/, "");
    $("#engine-text").textContent = ready ? `ffprobe ${ffv} · MediaInfo ${miv}` : "探测引擎缺失";
    // 页头与应用信息页展示后端版本号（/api/status 返回 app.__version__）。
    const versionEl = $("#app-version");
    if (versionEl && status.version) versionEl.textContent = `v${status.version}`;
    const settingsVersion = $("#settings-version");
    if (settingsVersion && status.version) settingsVersion.textContent = `my-rename v${status.version}`;

    const roots = status.roots || [];
    const stats = status.stats || {};
    $("#dash-stats").innerHTML = `
      <div class="stat blue">
        <div class="k">TMDB</div>
        <div class="v">${status.settings.tmdb_configured ? "已连接" : "未配置"}</div>
        <div class="s">${status.settings.tmdb_configured ? "自动匹配已启用" : "仍可按文件名整理"}</div>
      </div>
      <div class="stat gold">
        <div class="k">探测缓存</div>
        <div class="v">${stats.probe_cache || 0}</div>
        <div class="s">按路径 + 大小 + mtime 命中</div>
      </div>
      <div class="stat violet">
        <div class="k">累计改名</div>
        <div class="v">${stats.renamed_ops || 0}</div>
        <div class="s">${stats.batches || 0} 个批次记录</div>
      </div>`;
    renderSetupGuide(roots, stats);

    const container = $("#scan-roots");
    if (!container) return;
    container.innerHTML = roots.map((root) => {
      const task = state.scanTasks.find((entry) => entry.path === root.path);
      const running = task && ["queued", "running"].includes(task.status);
      const mode = (running && task.mode) ? task.mode : (state.scanModes.get(root.path) || (task && task.mode) || "organize");
      const target = (running ? (task.targetRoot || state.scanTargets.get(root.path)) : state.scanTargets.get(root.path)) || "";
      const collapsed = state.collapsedRoots.has(root.path);
      const hasResults = state.items.some((item) => item.rootPath === root.path);
      const pct = task && task.total ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
      const discovered = task ? (task.discovered || 0) : 0;
      const stageText = task && task.status === "running" && task.scanStage ? activityText(task.scanStage) : "";
      const currentName = task && task.status === "running" && task.currentFile ? basename(task.currentFile) : "";
      const discoveredText = task && task.status === "running" && !task.total && discovered ? ` · 已发现 ${discovered} 个文件${segmentText(task.done || 0, task.total)}` : "";
      const etaText = task && task.status === "running" && task.etaSeconds !== null && task.etaSeconds !== undefined ? ` · 剩余 ${fmtEta(task.etaSeconds)}` : "";
      const status = task
        ? (task.error ? "失败" : task.paused ? "已暂停" : task.status === "running" ? `扫描中${stageText ? " · " + stageText : ""}${currentName ? " · " + currentName : ""}${discoveredText}${etaText}` : task.status === "done" ? "完成" : task.status === "cancelled" ? "已中断" : task.status === "queued" ? `排队中${task.queuePosition ? ` · 第 ${task.queuePosition} 位` : ""}` : task.status)
        : "未开始";
      return `<div class="scan-root-choice ${collapsed ? "collapsed" : ""}" data-root-card="${esc(root.path)}">
        <div class="scan-root-main">
          <button class="root-collapse" data-root-collapse="${esc(root.path)}" title="${collapsed ? "展开" : "收起"}" aria-label="${collapsed ? "展开" : "收起"} ${esc(root.name)}" aria-expanded="${!collapsed}">${collapsed ? "▸" : "▾"}</button>
          <span class="badge web">${esc((root.provider || "cd2").toUpperCase())}</span>
          <span class="scan-root-info"><span class="scan-root-name copyable" data-copy="${esc(root.name)}" data-copy-label="媒体库名称" title="点击复制名称">${esc(root.name)}</span><span class="scan-root-path copyable" data-copy="${esc(root.path)}" data-copy-label="路径" title="点击复制路径">${esc(root.path)}</span></span>
          <label class="root-inline-field"><span class="root-field-label">整理方式</span>
            <select data-scan-mode="${esc(root.path)}" ${running ? "disabled" : ""}>
              <option value="inplace" ${mode === "inplace" ? "selected" : ""}>原地</option>
              <option value="organize" ${mode === "organize" ? "selected" : ""}>目录整理</option>
            </select>
          </label>
          ${mode === "organize" ? `<label class="root-inline-field root-target-inline"><span class="root-field-label">目标目录</span>
            <input readonly value="${esc(target)}" placeholder="选择该媒体库的整理目标">
            <button class="btn tiny ghost" data-scan-target="${esc(root.path)}" ${running ? "disabled" : ""}>选择</button>
          </label>` : ""}
          <button class="scan-root-remove" data-scan-remove="${esc(root.path)}" title="删除媒体库" aria-label="删除媒体库 ${esc(root.name)}">×</button>
        </div>
        <div class="scan-root-actions">
          <label class="check"><input type="checkbox" data-scan-fast="${esc(root.path)}" ${state.scanFastRoots.has(root.path) ? "checked" : ""} ${running ? "disabled" : ""}> <span>快速</span></label>
          <button class="btn tiny primary" data-root-start="auto" data-root="${esc(root.path)}" ${running ? "disabled" : ""}>整理</button>
          <button class="btn tiny ghost" data-root-start="scan" data-root="${esc(root.path)}" ${running ? "disabled" : ""}>仅扫描</button>
          <button class="btn tiny ghost" data-root-pause="${task ? esc(task.jobId) : ""}" data-paused="${task && task.paused ? "1" : "0"}" ${running ? "" : "disabled"}>${task && task.paused ? "继续" : "暂停"}</button>
          <button class="btn tiny danger" data-root-cancel="${task ? esc(task.jobId) : ""}" ${running ? "" : "disabled"}>中断</button>
          <span class="scan-root-status" title="${esc(task && task.currentFile ? task.currentFile : status)}">${esc(status)}</span>
        </div>
        ${task ? `<div class="root-progress"><div class="progress" role="progressbar" aria-label="${esc(root.name)}进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><div class="progress-bar" style="width:${pct}%"></div></div><div class="progress-meta"><span>${task.total ? `已处理 ${task.done || 0} / ${task.total} 个文件` : `已发现 ${discovered} 个文件${segmentText(task.done || 0, task.total)}`}</span><span>${task.total ? `${pct}%` : "枚举中"}</span></div></div>` : ""}
        <div class="probe-alert ${task && task.alert ? "" : "hidden"}">${esc(task && task.alert || "")}</div>
        ${state.restartLost && state.restartLost[root.path] ? `<div class="probe-alert warn">服务重启导致上次扫描的中间状态丢失，请重新扫描</div>` : ""}
        ${collapsed ? "" : rootControlsHtml(root.path)}
        <div class="root-results ${collapsed ? "hidden" : ""}" data-root-results="${esc(root.path)}"></div>
      </div>`;
    }).join("") || `<div class="scan-empty"><div class="empty">还没有媒体库</div><button class="btn tiny ghost" id="btn-empty-pick">选择目录</button></div>`;
    const hasRoots = roots.length > 0;
    const hasActive = state.scanTasks.some((task) => ["queued", "running"].includes(task.status));
    if ($("#btn-scan-all")) $("#btn-scan-all").disabled = !hasRoots;
    if ($("#btn-scan-all-only")) $("#btn-scan-all-only").disabled = !hasRoots;
    if ($("#btn-cancel-all")) $("#btn-cancel-all").disabled = !hasActive;
    syncGlobalPauseButton();
    renderItems();
  }

  // ------------------------------------------------------------------ scan
  function bindScan() {
    $("#btn-scan-pick").addEventListener("click", () => openPathPicker("dirs").catch((error) => toast(error.message, true)));
    $("#btn-scan-all").addEventListener("click", () => startAllRoots(true).catch((error) => toast(error.message, true)));
    $("#btn-scan-all-only").addEventListener("click", () => startAllRoots(false).catch((error) => toast(error.message, true)));
    $("#btn-cancel-all").addEventListener("click", cancelAllRoots);
    $("#btn-pause-all").addEventListener("click", () => pauseAllRoots().catch((error) => toast(error.message, true)));
    $("#btn-probe-pick").addEventListener("click", () => openPathPicker("file").catch((error) => toast(error.message, true)));
    $("#btn-probe-pick-dir").addEventListener("click", () => openPathPicker("dirs", "preview").catch((error) => toast(error.message, true)));
    $("#btn-preview-target").addEventListener("click", () => openPathPicker("dirs", "target").catch((error) => toast(error.message, true)));
    $("#btn-preview-dir").addEventListener("click", previewDirectory);
    $("#btn-preview-cancel").addEventListener("click", () => {
      state.previewCancelRequested = true;
      $("#preview-state").textContent = "正在取消…";
    });
    $("#directory-preview").addEventListener("click", (event) => {
      const pager = event.target.closest("[data-preview-page]");
      if (pager) {
        state.previewPage = Math.max(0, (state.previewPage || 0) + Number(pager.dataset.previewPage || 0));
        renderPreview();
      }
    });
    $("#directory-preview").addEventListener("change", (event) => {
      if (event.target.id === "preview-sort") {
        state.previewSort = event.target.value;
        state.previewPage = 0;
        renderPreview();
      }
    });
    $("#btn-path-parent").addEventListener("click", () => {
      if (state.pathPickerParent) loadLocalPathDir(state.pathPickerParent);
    });
    $("#btn-path-add-current").addEventListener("click", () => {
      state.pathPickerSelected.add(state.pathPickerPath);
      toast("已加入当前目录");
    });
    $("#btn-path-cancel").addEventListener("click", () => $("#path-picker-modal").close());
    $("#btn-path-confirm").addEventListener("click", () => confirmPathPicker().catch((error) => toast(error.message, true)));
    $("#scan-roots").addEventListener("click", (event) => {
      const pauseButton = event.target.closest("[data-root-pause]");
      if (pauseButton) {
        const paused = pauseButton.dataset.paused === "1";
        api(`/api/jobs/${pauseButton.dataset.rootPause}/${paused ? "resume" : "pause"}`, { method: "POST", body: {} })
          .then(() => { toast(paused ? "已继续" : "已暂停"); pollTasks(); })
          .catch((error) => toast(error.message, true));
        return;
      }
      const cancelButton = event.target.closest("[data-root-cancel]");
      if (cancelButton) {
        const task = state.scanTasks.find((entry) => entry.jobId === cancelButton.dataset.rootCancel);
        if (task) {
          state.forceRescan.add(task.path);
          saveScanConfig();
        }
        cancelButton.disabled = true;
        cancelButton.textContent = "中断中…";
        api(`/api/jobs/${cancelButton.dataset.rootCancel}/cancel`, { method: "POST", body: {} })
          .then(() => { toast("已请求中断，下次扫描将全量重探"); pollTasks(); })
          .catch((error) => {
            toast(error.message, true);
            // 中断请求失败要恢复按钮，否则只有等下一次渲染才能再点。
            cancelButton.disabled = false;
            cancelButton.textContent = "中断";
          });
        return;
      }
      const collapseButton = event.target.closest("[data-root-collapse]");
      if (collapseButton) {
        const path = collapseButton.dataset.rootCollapse;
        if (state.collapsedRoots.has(path)) state.collapsedRoots.delete(path);
        else state.collapsedRoots.add(path);
        renderStatus();
        return;
      }
      const emptyPick = event.target.closest("#btn-empty-pick");
      if (emptyPick) {
        openPathPicker("dirs").catch((error) => toast(error.message, true));
        return;
      }
      const pageButton = event.target.closest("[data-scan-page]");
      if (pageButton) {
        const root = pageButton.dataset.scanPage;
        const key = `${root}|${pageButton.dataset.scanTabPage || state.scanTabsByRoot.get(root) || "scanning"}|${pageButton.dataset.scanCategoryPage || state.scanCategoryByRoot.get(root) || "movie"}`;
        const current = state.scanPages.get(key) || 0;
        state.scanPages.set(key, current + Number(pageButton.dataset.delta || 0));
        renderItems();
        return;
      }
      const selectButton = event.target.closest("[data-root-select]");
      if (selectButton) {
        selectVisibleGroups(selectButton.dataset.rootSelect);
        return;
      }
      const startButton = event.target.closest("[data-root-start]");
      if (startButton) {
        startRootScan(startButton.dataset.root, startButton.dataset.rootStart === "auto").catch((error) => toast(error.message, true));
        return;
      }
      const target = event.target.closest("[data-scan-target]");
      if (target) {
        event.preventDefault();
        state.scanTargetPath = target.dataset.scanTarget;
        openPathPicker("dirs", "scan-root-target").catch((error) => toast(error.message, true));
        return;
      }
      const remove = event.target.closest("[data-scan-remove]");
      if (remove) {
        event.preventDefault();
        event.stopPropagation();
        removeScanRoot(remove.dataset.scanRemove);
      }
    });
    let rootSearchTimers = new Map();
    $("#scan-roots").addEventListener("input", (event) => {
      const input = event.target.closest("[data-root-search]");
      if (!input) return;
      const rootPath = input.dataset.rootSearch;
      clearTimeout(rootSearchTimers.get(rootPath));
      const value = input.value;
      rootSearchTimers.set(rootPath, setTimeout(() => {
        state.scanSearchByRoot.set(rootPath, value);
        state.scanPages.clear();
        renderItems();
      }, 120));
    });
    $("#scan-roots").addEventListener("change", (event) => {
      const fast = event.target.closest("[data-scan-fast]");
      if (fast) {
        if (fast.checked) state.scanFastRoots.add(fast.dataset.scanFast);
        else state.scanFastRoots.delete(fast.dataset.scanFast);
        return;
      }
      const statusFilter = event.target.closest("[data-scan-status-filter]");
      if (statusFilter) {
        state.scanStatusFilters.set(statusFilter.dataset.scanStatusFilter, statusFilter.value);
        // 状态筛选与页签联动：选中的状态归属哪个页签就切过去，
        // 避免「待处理」页签下选「已整理」永远为空。
        if (statusFilter.value !== "all") {
          const tabFor = { done: "done", skipped: "done" };
          state.scanTabsByRoot.set(statusFilter.dataset.scanStatusFilter, tabFor[statusFilter.value] || "pending");
        }
        // pageKey 是 root|tab|category 组合，需按前缀清理，否则翻页残留
        const prefix = `${statusFilter.dataset.scanStatusFilter}|`;
        for (const key of Array.from(state.scanPages.keys())) {
          if (key.startsWith(prefix)) state.scanPages.delete(key);
        }
        renderItems();
        return;
      }
      const sort = event.target.closest("[data-scan-sort]");
      if (sort) {
        state.scanSort = sort.value;
        state.scanPages.clear();
        renderItems();
        return;
      }
      const mode = event.target.closest("[data-scan-mode]");
      if (mode) {
        state.scanModes.set(mode.dataset.scanMode, mode.value);
        saveScanConfig();
        renderStatus();
      }
    });
    $("#scan-roots").addEventListener("focusout", () => {
      if (state.pendingScanRender) {
        state.pendingScanRender = false;
        setTimeout(() => renderScan(false), 50);
      }
    });
    $("#btn-failure-close").addEventListener("click", () => $("#failure-modal").close());
    $("#btn-failure-download").addEventListener("click", () => downloadFailureReport(state.failureReportItems));
    $("#btn-plan").addEventListener("click", () => buildPlan());
    $("#selection-plan").addEventListener("click", () => buildPlan());
    $("#selection-clear").addEventListener("click", () => {
      state.selected.clear();
      renderItems();
      updateSelection();
    });
    $("#scan-roots").addEventListener("click", (event) => {
      const copyNode = event.target.closest("[data-copy]");
      if (copyNode) {
        event.preventDefault();
        event.stopPropagation();
        copyText(copyNode.dataset.copy, copyNode.dataset.copyLabel || "内容");
        return;
      }
      const statusTab = event.target.closest("[data-root-status-tab]");
      if (statusTab) {
        const rootPath = statusTab.dataset.rootStatusTab;
        state.scanTabsByRoot.set(rootPath, statusTab.dataset.value);
        state.scanPages.clear();
        renderStatus();
        return;
      }
      const categoryTab = event.target.closest("[data-root-category-tab]");
      if (categoryTab) {
        const rootPath = categoryTab.dataset.rootCategoryTab;
        state.scanCategoryByRoot.set(rootPath, categoryTab.dataset.value);
        state.scanPages.clear();
        renderStatus();
        return;
      }
      const searchMode = event.target.closest("[data-root-search-mode]");
      if (searchMode) {
        const rootPath = searchMode.dataset.rootSearchMode;
        state.scanSearchModeByRoot.set(rootPath, searchMode.dataset.value);
        state.scanPages.clear();
        renderStatus();
        return;
      }
      const expandButton = event.target.closest("[data-root-expand]");
      if (expandButton) {
        const rootPath = expandButton.dataset.rootExpand;
        const current = state.expandAllByRoot.get(rootPath) || "";
        const collapse = current === "open" || (!current && !anyGroupsCollapsed(rootPath));
        state.expandAllByRoot.set(rootPath, collapse ? "closed" : "open");
        renderStatus();
        return;
      }
      const rootToggle = event.target.closest("[data-root-toggle]");
      if (rootToggle) {
        const root = rootToggle.dataset.rootToggle;
        if (state.collapsedRoots.has(root)) state.collapsedRoots.delete(root);
        else state.collapsedRoots.add(root);
        renderItems();
        return;
      }
      const groupHead = event.target.closest(".media-group-head");
      if (groupHead && !event.target.closest("button, input, select, label, a")) {
        toggleGroupCollapse(groupHead.dataset.groupKey, groupHead.dataset.autoCollapsed === "1", groupHead.dataset.root || "");
        return;
      }
      const groupToggle = event.target.closest("[data-group-toggle]");
      if (groupToggle) {
        const row = groupToggle.closest("tr");
        toggleGroupCollapse(row.dataset.groupKey, row.dataset.autoCollapsed === "1", row.dataset.root || "");
        return;
      }
      const seasonToggle = event.target.closest("[data-season-toggle]");
      if (seasonToggle) {
        const id = seasonToggle.dataset.seasonToggle;
        // 季/版本开关只影响本季，不清除「全部展开」模式——否则批量
        // 浏览时点一季就把其他所有已展开的组全部收回。
        if (state.expandedSeasons.has(id)) state.expandedSeasons.delete(id);
        else state.expandedSeasons.add(id);
        renderItems();
        return;
      }
      const seasonAction = event.target.closest("[data-season-action]");
      if (seasonAction) {
        const group = state.groups.get(seasonAction.dataset.groupId) || [];
        const season = Number(seasonAction.dataset.season);
        const vkey = seasonAction.dataset.version;
        const paths = seasonVersionItems(group, season, vkey).map((item) => item.path);
        if (!paths.length) return;
        state.matchGroupPaths = paths;
        state.matchScope = vkey != null ? "version" : "season";
        if (seasonAction.dataset.seasonAction === "match") openMatch(paths[0]);
        if (seasonAction.dataset.seasonAction === "media") openMedia(paths[0]);
        return;
      }
      const groupAction = event.target.closest("[data-group-action]");
      if (groupAction) {
        const row = groupAction.closest("tr");
        const group = state.groups.get(row.dataset.groupId) || [];
        const first = group[0];
        if (first) {
          if (groupAction.dataset.groupAction === "reprobe") {
            reprobePaths(group.filter((item) => retryableProbeError(item)).map((item) => item.path))
              .catch((error) => toast(error.message, true));
            return;
          }
          if (groupAction.dataset.groupAction === "reprobe-missing") {
            const missingPaths = group
              .filter((item) => requiredMissing(item).length)
              .map((item) => item.path);
            reprobePaths(missingPaths).catch((error) => toast(error.message, true));
            return;
          }
          if (groupAction.dataset.groupAction === "plan") {
            const activeScan = state.scanTasks.find((entry) =>
              entry.path === first.rootPath && ["queued", "running"].includes(entry.status));
            if (activeScan) {
              toast("该媒体库正在扫描，请等扫描完成后再整理", true);
              return;
            }
            // Organize keeps the existing TMDB identity but offers the same
            // technical-field editor as matching before building the preview.
            state.matchGroupPaths = group.map((item) => item.path);
            state.matchScope = "organize";
            openMatch(first.path);
            return;
          }
          state.matchGroupPaths = group.map((item) => item.path);
          state.matchScope = "show";
          if (groupAction.dataset.groupAction === "match") openMatch(first.path);
          if (groupAction.dataset.groupAction === "media") openMedia(first.path);
        }
        return;
      }
      const seasonBox = event.target.closest("[data-season-select]");
      if (seasonBox) {
        const row = seasonBox.closest("tr");
        const group = state.groups.get(row.dataset.groupId) || [];
        const season = Number(row.dataset.season);
        const vkey = row.dataset.version;
        const paths = seasonVersionItems(group, season, vkey).map((item) => item.path);
        paths.forEach((path) => {
          if (seasonBox.checked) state.selected.add(path);
          else state.selected.delete(path);
        });
        renderItems();
        return;
      }
      const groupBox = event.target.closest("[data-group-select]");
      if (groupBox) {
        const row = groupBox.closest("tr");
        const group = state.groups.get(row.dataset.groupId) || [];
        group.forEach((item) => {
          // 已整理文件行级勾选框是 disabled，组级全选保持一致，不把死路径选进来。
          if (itemOrganized(item)) return;
          if (groupBox.checked) state.selected.add(item.path);
          else state.selected.delete(item.path);
        });
        renderItems();
        return;
      }
      const button = event.target.closest("[data-action]");
      if (button) {
        const path = button.closest("tr").dataset.path;
        if (button.dataset.action === "match") {
          state.matchGroupPaths = null;
          state.matchScope = "file";
          openMatch(path);
        }
        if (button.dataset.action === "reprobe") {
          reprobePaths([path]).catch((error) => toast(error.message, true));
          return;
        }
        if (button.dataset.action === "media") openMedia(path);
        return;
      }
      const checkbox = event.target.closest("[data-select]");
      if (checkbox) {
        const path = checkbox.closest("tr").dataset.path;
        if (checkbox.checked) state.selected.add(path); else state.selected.delete(path);
        updateSelection();
        // 勾选恰好补齐整组时同步组头勾选态，不必等下一次全量渲染。
        const tbody = checkbox.closest("tbody");
        const head = tbody && tbody.querySelector(".media-group-head[data-group-id]");
        if (head) {
          const group = state.groups.get(head.dataset.groupId) || [];
          const candidates = group.filter((item) => !itemOrganized(item));
          const box = head.querySelector("[data-group-select]");
          if (box) box.checked = candidates.length > 0 && candidates.every((item) => state.selected.has(item.path));
        }
      }
    });
  }

  async function removeScanRoot(path) {
    const active = state.scanTasks.find((task) => task.path === path && ["queued", "running"].includes(task.status));
    if (active) {
      toast("该媒体库正在扫描，请先中断再删除", true);
      return;
    }
    if (!(await confirmDialog(`从扫描列表删除媒体库？\n${path}\n\n不会删除云盘文件；该媒体库的扫描任务、旧结果和探测缓存会一并清理。`, { title: "移除媒体库", okText: "移除", danger: true }))) return;
    try {
      const current = await api("/api/settings");
      state.scanTargets.delete(path);
      state.scanModes.delete(path);
      state.scanFastRoots.delete(path);
      state.forceRescan.delete(path);
      const roots = (current.roots || []).filter((root) => root.path !== path);
      const data = await api("/api/settings", { method: "PUT", body: { roots } });
      state.settings = data.settings;
      clearRootScanState(path);
      saveScanConfig();
      await loadStatus();
      renderStatus();
      if (state.scanTasks.some((task) => ["queued", "running"].includes(task.status))) pollTasks();
      toast("媒体库已移除，扫描任务和探测缓存已清理");
    } catch (error) {
      toast(error.message, true);
    }
  }

  function renderScanTasks() {
    const box = $("#scan-tasks");
    if (!box) return;
    // 只显示进行中/出错的任务：完成、已中断的记录不再挂在列表里，
    // 结果直接看媒体库卡片即可。
    const tasks = state.scanTasks.filter((task) => !["done", "cancelled"].includes(task.status));
    if (!tasks.length) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = tasks.map((task) => {
      const pct = task.total > 0 ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
      const status = jobStatusLabel(task.status);
      const logsOpen = state.scanLogsOpen.has(task.path);
      const logs = (task.logs || []).slice(-200);
      return `<div class="scan-task">
        <span class="status-pill ${task.status === "done" ? "done" : task.status === "error" ? "error" : ""}">${esc(status)}</span>
        <span class="name" title="${esc(task.path)}">${esc(task.name)} <span class="muted">· ${task.mode === "organize" ? "目录整理" : "原地"}</span></span>
        <span class="bar"><i style="width:${pct}%"></i></span>
        <span class="muted">${task.done || 0}/${task.total || 0}</span>
        <button class="btn tiny ghost" data-task-logs="${esc(task.path)}" title="展开/收起任务日志">${logsOpen ? "收日志" : "日志"}</button>
      </div>${task.error ? `<div class="errtxt" style="font-size:10px">${esc(task.error)}</div>` : ""}${state.restartLost && state.restartLost[task.path] ? `<div class="probe-alert warn" style="font-size:10px">服务重启导致上次扫描的中间状态丢失，请重新扫描</div>` : ""}${logsOpen ? `<pre class="scan-log-box" data-scan-log-box>${esc(logs.join("\n") || "暂无日志")}</pre>` : ""}`;
    }).join("");
    box.querySelectorAll("[data-task-logs]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const path = btn.dataset.taskLogs;
        if (state.scanLogsOpen.has(path)) state.scanLogsOpen.delete(path);
        else state.scanLogsOpen.add(path);
        renderScanTasks();
        const open = box.querySelector("[data-scan-log-box]");
        if (open) open.scrollTop = open.scrollHeight;
      });
    });
    const openBox = box.querySelector("[data-scan-log-box]");
    if (openBox) openBox.scrollTop = openBox.scrollHeight;
  }

  function clearRootScanState(rootPath) {
    clearTimeout(state.pollTimer);
    state.scanEpoch += 1;
    state.scanTasks = state.scanTasks.filter((task) => task.path !== rootPath);
    const removed = new Set(
      state.items.filter((item) => item.rootPath === rootPath).map((item) => item.path)
    );
    state.items = state.items.filter((item) => item.rootPath !== rootPath);
    rebuildItemIndexes();
    for (const path of removed) {
      state.selected.delete(path);
      // 手动匹配 override 保留：重新扫描不应该清掉用户设的 TMDB/季集/
      // 技术字段——扫描只是重新识别，不是重置人工修正。
      state.reprobePaths.delete(path);
      if (state.itemIssues) delete state.itemIssues[path];
    }
    for (const key of Object.keys(state.autoStates)) {
      if (key === rootPath || key.startsWith(rootPath + "/")) delete state.autoStates[key];
    }
    for (const path of Array.from(state.appliedPaths)) {
      if (path === rootPath || path.startsWith(rootPath + "/")) state.appliedPaths.delete(path);
    }
    for (const key of Array.from(state.scanPages.keys())) {
      if (key.startsWith(rootPath + "|")) state.scanPages.delete(key);
    }
    state.scanStatusFilters.delete(rootPath);
    state.scanSearchByRoot.delete(rootPath);
    state.scanSearchModeByRoot.delete(rootPath);
    state.expandAllByRoot.delete(rootPath);
    state.scanTabsByRoot.delete(rootPath);
    state.scanCategoryByRoot.delete(rootPath);
    state.groups.clear();
    state.autoStats = null;
  }

  async function startRootScan(path, autoOrganize, schedulePoll = true, skipConfirm = false) {
    const root = (state.status && state.status.roots || []).find((entry) => entry.path === path);
    if (!root) return toast("媒体库不存在", true);
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    if (!active.length) state.scanSession += 1;
    const session = state.scanSession;
    const existing = state.scanTasks.find((task) => task.path === path);
    if (existing && ["queued", "running"].includes(existing.status)) return toast("该媒体库正在扫描", true);
    const mode = state.scanModes.get(path) || "organize";
    saveScanConfig();
    if (autoOrganize && mode === "organize" && !state.scanTargets.get(path)) {
      return toast(`请先为 ${root.name} 选择目录整理目标`, true);
    }
    const autoConfirm = `媒体库：${root.name}（1 个）\n整理方式：${mode === "organize" ? "目录整理" : "原地重命名"}\n目标目录：${mode === "organize" ? state.scanTargets.get(path) : "不移动文件"}\n\n仅自动执行完整分组、高置信或已手动确认匹配、必要字段完整且无冲突的项目。低置信度、冲突及超过 200 个文件的单组会保留在待确认；实际改动可在历史中撤销。`;
    if (autoOrganize && !skipConfirm && !(await confirmDialog(autoConfirm, { title: "开始整理？", okText: "整理", danger: true }))) return;
    const fast = state.scanFastRoots.has(path);
    const refresh = state.forceRescan.has(path);
    clearRootScanState(path);
    renderStatus();
    const data = await api("/api/scan", {
      method: "POST",
      body: { root: path, fast, mode, auto_organize: autoOrganize, target_root: state.scanTargets.get(path) || null, refresh },
    });
    state.forceRescan.delete(path);
    saveScanConfig();
    // 重新扫描成功启动后，清除服务重启导致的中间状态丢失标记。
    if (state.restartLost) delete state.restartLost[path];
    const task = {
      jobId: data.job_id, name: root.name, path, mode, auto: autoOrganize,
      targetRoot: state.scanTargets.get(path) || "",
      status: "queued", done: 0, total: 0, error: "", message: "", logs: [],
      stateVersions: { auto: 0, item: 0, issue: 0 },
      session,
    };
    state.scanTasks = state.scanTasks.filter((entry) => entry.path !== path).concat(task);
    state.scanRunning = true;
    renderStatus();
    if (schedulePoll) {
      // 上一条轮询链还在 in-flight 时 pollTasks() 会被 pollBusy 挡掉：
      // 此时轮询链发现 epoch 变了会直接退出，不再调度——必须补一条
      // 延时链，否则没有任何轮询在跑，进度卡死。
      if (state.pollBusy) {
        clearTimeout(state.pollTimer);
        state.pollTimer = setTimeout(pollTasks, 2000);
      } else {
        pollTasks();
      }
    }
  }

  async function startAllRoots(autoOrganize) {
    const roots = (state.status && state.status.roots) || [];
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    const candidates = roots.filter((root) => !active.some((task) => task.path === root.path));
    if (!candidates.length) return toast("没有可启动的媒体库", true);
    if (autoOrganize) {
      const missing = candidates.find((root) => (state.scanModes.get(root.path) || "organize") === "organize" && !state.scanTargets.get(root.path));
      if (missing) return toast(`请先为 ${missing.name} 选择目录整理目标`, true);
      const destinations = candidates.map((root) => {
        const mode = state.scanModes.get(root.path) || "organize";
        return `${root.name} → ${mode === "organize" ? state.scanTargets.get(root.path) : "原地重命名（不移动文件）"}`;
      }).join("\n");
      if (!(await confirmDialog(`将 ${candidates.length} 个媒体库加入自动整理队列：\n${destinations}\n\n仅自动执行完整分组、高置信或已手动确认匹配、必要字段完整且无冲突的项目；低置信度、冲突及超过 200 个文件的单组会保留在待确认。`, { title: "全部整理？", okText: "加入队列", danger: true }))) return;
    }
    for (const root of candidates) {
      await startRootScan(root.path, autoOrganize, true, true);
    }
    toast(`已将 ${candidates.length} 个媒体库加入任务队列`);
    pollTasks();
  }

  async function pauseAllRoots() {
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    if (!active.length) return toast("没有运行或排队中的任务");
    const resume = active.every((task) => task.paused);
    await api(`/api/jobs/${resume ? "resume-all" : "pause-all"}`, { method: "POST", body: {} });
    toast(resume ? "已继续全部任务" : "已暂停全部任务");
    pollTasks();
  }

  async function cancelAllRoots() {
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status) && task.jobId);
    if (!active.length) return toast("没有运行中的任务");
    for (const task of active) state.forceRescan.add(task.path);
    saveScanConfig();
    await Promise.all(active.map((task) => api(`/api/jobs/${task.jobId}/cancel`, { method: "POST", body: {} }).catch(() => null)));
    toast("已请求中断全部任务，下次扫描将全量重探");
    pollTasks();
  }

  // 非终态轮询重建 items 的数据源：运行中任务用增量 partial；已完成任务用
  // result.items。恢复历史加载的完成任务 partialItems 为空、只有 result，
  // 若只读 partial 会在有新任务运行时把已完成库的结果（含待确认）整库丢掉。
  function taskScanItems(task) {
    if (task.status === "done" && task.result && Array.isArray(task.result.items)) {
      return task.result.items;
    }
    return task.partialItems || [];
  }

  async function pollTasks() {
    if (state.pollBusy) return; // 多个入口触发时只保留一条轮询链，避免并发重复请求。
    if (!isPageVisible()) {
      // 后台标签页暂停请求，5 秒后重试自身，保持调度链不断。
      clearTimeout(state.pollTimer);
      state.pollTimer = setTimeout(pollTasks, 5000);
      return;
    }
    const epoch = state.scanEpoch;
    const running = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    let partialChanged = false;
    state.pollBusy = true;
    try {
      await Promise.all(running.map(async (task) => {
        const job = await api(`/api/jobs/${task.jobId}`);
        task.status = job.status;
        task.done = job.done || 0;
        task.total = job.total || 0;
        task.discovered = job.discovered || 0;
        task.paused = !!job.paused;
        task.alert = job.alert || "";
        task.error = job.error || "";
        task.message = job.message || "";
        task.logs = job.logs || [];
        task.currentFile = job.current_file || "";
        task.etaSeconds = job.eta_seconds;
        task.queuePosition = job.queue_position || 0;
        task.phaseCounts = job.phase_counts || {};
        if (job.status === "queued" || job.status === "running") {
          const since = task.partialCount || 0;
          const versions = task.stateVersions || { auto: 0, item: 0, issue: 0 };
          const query = new URLSearchParams({
            since: String(since), auto_since: String(versions.auto || 0),
            item_since: String(versions.item || 0), issue_since: String(versions.issue || 0),
          });
          const partial = await api(`/api/jobs/${task.jobId}/partial?${query}`);
          const fresh = partial.items || [];
          task.partialItems = (task.partialItems || []).concat(fresh);
          task.partialCount = task.partialItems.length;
          task.autoStates = Object.assign(task.autoStates || {}, partial.auto_states || {});
          task.itemStates = Object.assign(task.itemStates || {}, partial.item_states || {});
          task.itemIssues = Object.assign(task.itemIssues || {}, partial.item_issues || {});
          task.stateVersions = partial.state_versions || versions;
          task.scanStage = partial.scan_stage || "";
          // 服务重启导致内存态丢失时标记该媒体库，卡片提示用户重新扫描。
          if (partial.restart_lost === true && !(partial.items || []).length) {
            state.restartLost[task.path] = true;
          }
          if (fresh.length || Object.keys(partial.auto_states || {}).length || Object.keys(partial.item_states || {}).length || Object.keys(partial.item_issues || {}).length) partialChanged = true;
        }
      }));
      // 已完成但本页尚未取过 result 的任务：补取 result，供非终态分支重建
      // items 时保留该库结果（否则新任务一发现文件就会把旧库结果覆盖掉）。
      await Promise.all(state.scanTasks
        .filter((task) => task.status === "done" && !task.result)
        .map(async (task) => {
          try {
            const payload = await api(`/api/jobs/${task.jobId}/result`);
            task.result = payload.result || null;
            if (task.result) partialChanged = true;
          } catch (_) {}
        }));
      if (epoch !== state.scanEpoch) return;
      const done = state.scanTasks.filter((task) => task.status === "done");
      const terminal = state.scanTasks.every((task) => ["done", "error", "cancelled"].includes(task.status));
      const total = state.scanTasks.reduce((sum, task) => sum + (task.total || 0), 0);
      const current = state.scanTasks.reduce((sum, task) => sum + (task.done || 0), 0);
      renderScanTasks();
      if (!terminal) {
        const partialItems = [];
        const seenPartial = new Set();
        for (const task of state.scanTasks) {
          for (const item of taskScanItems(task)) {
            if (!state.appliedPaths.has(item.path) && !seenPartial.has(item.path)) {
              seenPartial.add(item.path);
              item.rootPath = task.path;
              partialItems.push(item);
            }
          }
        }
        if (partialItems.length) {
          const states = {};
          for (const task of state.scanTasks) {
            const resultStates = (task.result && task.result.item_states) || {};
            for (const item of taskScanItems(task)) {
              item.autoStatus = resultStates[item.path] || (task.itemStates || {})[item.path] || "";
            }
            Object.assign(states, task.autoStates || {}, (task.result && task.result.auto_states) || {});
            Object.assign(state.itemIssues, task.itemIssues || {}, (task.result && task.result.item_issues) || {});
          }
          state.autoStates = states;
          const stats = {
            total: partialItems.length,
            probed: partialItems.filter((item) => item.media).length,
            probe_failed: partialItems.filter((item) => item.error).length,
            matched: partialItems.filter((item) => item.match).length,
            needs_review: partialItems.filter((item) => !item.match).length,
            errors: partialItems.filter((item) => item.error).length,
            match_failed: partialItems.filter((item) => !item.match).length,
            truncated: false,
            elapsed: 0,
          };
          if (!partialChanged) {
            updateRootProgress();
            state.pollTimer = setTimeout(pollTasks, 2000);
            return;
          }
          state.items = partialItems;
          rebuildItemIndexes();
          const active = document.activeElement;
          if (active && active.closest("[data-root-results]") && ["SELECT", "INPUT", "TEXTAREA"].includes(active.tagName)) {
            state.pendingScanRender = true;
          } else {
            renderScan(false);
          }
        }
      }
      if (!terminal) {
        updateRootProgress();
        state.pollTimer = setTimeout(pollTasks, 2000);
        return;
      }
      const payloads = await Promise.all(done.map((task) => task.result
        ? Promise.resolve({ result: task.result })
        : api(`/api/jobs/${task.jobId}/result`)));
      if (epoch !== state.scanEpoch) return;
      const items = [];
      const seen = new Set();
      const stats = {
        total: 0, probed: 0, probe_failed: 0, matched: 0,
        needs_review: 0, errors: 0, match_failed: 0, truncated: false, elapsed: 0,
      };
      for (let index = 0; index < payloads.length; index += 1) {
        const payload = payloads[index];
        const result = payload.result || {};
        const task = done[index];
        if (task) task.result = result;
        Object.assign(state.autoStates, result.auto_states || {});
        // 闸门失败时后端会给缺字段/无法定位的文件写 item_issues，同步合并展示。
        Object.assign(state.itemIssues, result.item_issues || {});
        for (const item of result.items || []) item.autoStatus = (result.item_states || {})[item.path] || "";
        for (const item of result.items || []) {
          if (!seen.has(item.path)) {
            seen.add(item.path);
            item.mode = task ? task.mode : (result.mode || "inplace");
            item.rootPath = task ? task.path : (result.root || "");
            items.push(item);
          }
        }
        const source = result.stats || {};
        for (const key of ["total", "probed", "probe_failed", "matched", "needs_review", "errors", "match_failed"]) {
          stats[key] += Number(source[key] || 0);
        }
        stats.truncated = stats.truncated || !!source.truncated;
        stats.elapsed = Math.max(stats.elapsed, Number(source.elapsed || 0));
      }
      for (const task of state.scanTasks) {
        if (task.status === "done") continue;
        try {
          const partial = await api(`/api/jobs/${task.jobId}/partial`);
          if (epoch !== state.scanEpoch) return;
          for (const item of partial.items || []) {
            if (seen.has(item.path)) continue;
            seen.add(item.path);
            item.rootPath = task.path;
            item.mode = task.mode || item.mode || "inplace";
            item.autoStatus = (partial.item_states || {})[item.path] || "";
            items.push(item);
          }
          Object.assign(state.autoStates, partial.auto_states || {});
          task.autoStates = partial.auto_states || {};
          task.itemStates = partial.item_states || {};
          task.itemIssues = partial.item_issues || {};
          Object.assign(state.itemIssues, task.itemIssues);
          if (partial.restart_lost === true && !(partial.items || []).length) {
            state.restartLost[task.path] = true;
          }
          task.scanStage = partial.scan_stage || "";
        } catch (_) {}
      }
      const currentTasks = state.scanTasks.filter((task) => (task.session || 0) === state.scanSession);
      const currentItems = currentTasks.length
        ? items.filter((item) => currentTasks.some((task) => task.path === item.rootPath))
        : items;
      const auto = currentTasks.reduce((acc, task) => {
        const value = (task.result && task.result.auto) || {};
        acc.groups += value.groups || 0; acc.ok += value.ok || 0;
        acc.skipped += value.skipped || 0; acc.failed += value.failed || 0;
        acc.renamed += value.renamed || 0; acc.cleaned += value.cleaned || 0;
        return acc;
      }, { groups: 0, ok: 0, skipped: 0, failed: 0, renamed: 0, cleaned: 0 });
      state.autoStats = auto;
      state.items = items.filter((item) => !state.appliedPaths.has(item.path));
      rebuildItemIndexes();
      // 只清掉已不存在的文件的勾选；其它库勾选的文件（扫描结果里仍在）
      // 不能被某个库扫描结束连带清空。
      const livePaths = new Set(items.map((item) => item.path));
      for (const p of Array.from(state.selected)) {
        if (!livePaths.has(p)) state.selected.delete(p);
      }
      for (const task of state.scanTasks) {
        if (state.scanTabsByRoot.get(task.path) !== "scanning") continue;
        const counts = rootScanCounts(task.path);
        state.scanTabsByRoot.set(task.path, counts.pending ? "pending" : "done");
      }
      state.scanRunning = false;
      const backendStates = {};
      for (const task of state.scanTasks) {
        Object.assign(backendStates, (task.result && task.result.auto_states) || {}, task.autoStates || {});
      }
      reconcileAutoStates(backendStates);
      renderScan(true);
      if (stats.truncated) {
        toast("扫描达到绝对保护上限（100000 个文件），超出部分未扫描；请拆分目录后分批扫描", true);
      }
      loadStatus().catch(() => {});
      if (state.autoStats && state.autoStats.groups) {
        toast(`自动整理：成功 ${state.autoStats.ok} 组，跳过 ${state.autoStats.skipped + state.autoStats.failed} 组，改名 ${state.autoStats.renamed} 项，清理空目录 ${state.autoStats.cleaned}`);
      }
      if (state.autoStats && state.autoStats.groups && failureItems(currentItems).length) {
        showFailureModal(currentItems);
      }
      if (currentTasks.some((task) => task.status === "error")) {
        toast("部分媒体库扫描失败，请查看任务列表", true);
      }
    } catch (error) {
      if (epoch !== state.scanEpoch) return;
      const stillRunning = state.scanTasks.some((task) => ["queued", "running"].includes(task.status));
      if (stillRunning) {
        // 瞬时网络错误：保留任务状态，5 秒后重试，不中断轮询链。
        state.pollTimer = setTimeout(pollTasks, 5000);
        return;
      }
      state.scanRunning = false;
      reconcileAutoStates({});
      toast(error.message, true);
    } finally {
      state.pollBusy = false;
    }
  }

  function updateRootProgress() {
    syncGlobalPauseButton();
    for (const card of $$("[data-root-card]")) {
      const path = card.dataset.rootCard;
      const task = state.scanTasks.find((entry) => entry.path === path);
      if (!task) continue;
      const pct = task.total ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
      const discovered = task.discovered || 0;
      const stageText = task.status === "running" && task.scanStage ? activityText(task.scanStage) : "";
      const currentName = task.status === "running" && task.currentFile ? basename(task.currentFile) : "";
      const discoveredText = task.status === "running" && !task.total && discovered ? ` · 已发现 ${discovered} 个文件${segmentText(task.done || 0, task.total)}` : "";
      const etaText = task.status === "running" && task.etaSeconds !== null && task.etaSeconds !== undefined ? ` · 剩余 ${fmtEta(task.etaSeconds)}` : "";
      const status = task.error ? "失败" : task.paused ? "已暂停" : task.status === "running" ? `扫描中${stageText ? " · " + stageText : ""}${currentName ? " · " + currentName : ""}${discoveredText}${etaText}` : task.status === "done" ? "完成" : task.status === "queued" ? `排队中${task.queuePosition ? ` · 第 ${task.queuePosition} 位` : ""}` : task.status;
      const statusNode = card.querySelector(".scan-root-status");
      if (statusNode) statusNode.textContent = status;
      const bar = card.querySelector(".root-progress .progress-bar");
      if (bar) {
        bar.style.width = `${pct}%`;
        if (bar.parentElement) bar.parentElement.setAttribute("aria-valuenow", String(pct));
      }
      const pauseButton = card.querySelector("[data-root-pause]");
      if (pauseButton) {
        pauseButton.dataset.paused = task.paused ? "1" : "0";
        pauseButton.textContent = task.paused ? "继续" : "暂停";
      }
      const meta = card.querySelector(".root-progress .progress-meta");
      if (meta) meta.innerHTML = `<span>${task.total ? `已处理 ${task.done || 0} / ${task.total} 个文件` : `已发现 ${discovered} 个文件${segmentText(task.done || 0, task.total)}`}</span><span>${task.total ? `${pct}%` : "枚举中"}</span>`;
      const alert = card.querySelector(".probe-alert");
      if (alert) {
        alert.textContent = task.alert || "";
        alert.classList.toggle("hidden", !task.alert);
      }
    }
  }

  function renderScan(full = false) {
    if (full && state.status) renderStatus();
    else renderItems();
  }

  function visibleGroupItems(rootPath = "") {
    const items = [];
    document.querySelectorAll(".media-group-head[data-group-id]").forEach((head) => {
      if (rootPath && head.dataset.root !== rootPath) return;
      const group = state.groups.get(head.dataset.groupId) || [];
      for (const item of group) {
        if (!itemOrganized(item)) items.push(item);
      }
    });
    return items;
  }

  function selectVisibleGroups(rootPath) {
    const items = visibleGroupItems(rootPath);
    const all = items.length > 0 && items.every((item) => state.selected.has(item.path));
    items.forEach((item) => all ? state.selected.delete(item.path) : state.selected.add(item.path));
    renderItems();
  }

  function requiredMissing(item) {
    // Organized items are read-only finals: their chosen values (e.g. a
    // manually picked 片源) are already baked into the new name, and the
    // override draft was cleared on success — they must not count as
    // missing again.
    if (item.organized || item.autoStatus === "done" || state.appliedPaths.has(item.path)) return [];
    const release = item.release || {};
    const manual = (state.overrides.get(item.path) || {}).manual || {};
    const media = item.media || {};
    const video = media.video || {};
    const hdr = video.hdr || {};
    const best = (media.audios || [])[media.best_audio_index] || (media.audios || [])[0] || {};
    const match = item.match || {};
    const missing = [];
    if (!match.title) missing.push("TMDB 标题");
    if (!match.year) missing.push("TMDB 年份");
    if ((match.media_type || release.media_type) === "tv") {
      if (release.season == null) missing.push("季");
      if (release.episode == null) missing.push("集");
    }
    if (!(manual.source || sourceLabel(release))) missing.push("片源");
    if (!(manual.resolution || video.resolution)) missing.push("分辨率");
    if (!(manual.video_codec_short || video.codec_short || video.codec)) missing.push("视频编码");
    if (!(manual.hdr || hdr.display || hdr.label || hdr.sdr)) missing.push("HDR");
    if (!(manual.bit_depth_tag || video.bit_depth)) missing.push("色深");
    if (!(manual.fps_tag || video.fps_text || video.fps)) missing.push("帧率");
    if (!(manual.audio || best.label)) missing.push("音频");
    return missing;
  }

  function failureItems(items = state.items) {
    const rows = [];
    for (const item of items) {
      const missing = requiredMissing(item);
      if (missing.length) rows.push({ item, missing });
    }
    return rows;
  }

  function downloadFailureReport(items = state.items) {
    const failures = failureItems(items);
    if (!failures.length) return toast("没有失败文件");
    const lines = [
      "my-rename 失败汇总",
      `生成时间: ${new Date().toLocaleString()}`,
      `文件数: ${failures.length}`,
      "",
    ];
    let currentGroup = "";
    for (const { item, missing } of failures) {
      const groupPath = dirname(item.path);
      if (groupPath !== currentGroup) {
        currentGroup = groupPath;
        lines.push(`[目录] ${groupPath}`);
      }
      lines.push(`  文件: ${item.name}`);
      lines.push(`  路径: ${item.path}`);
      lines.push(`  缺失: ${missing.join("、")}`);
      if (item.match && item.match.title) lines.push(`  TMDB: ${item.match.title} (${item.match.tmdb_id || ""})`);
      lines.push("");
    }
    const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `my-rename-failures-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function showFailureModal(items) {
    const failures = failureItems(items);
    if (!failures.length) return;
    state.failureReportItems = items;
    $("#failure-title").textContent = `缺少必要字段（${failures.length} 个文件）`;
    $("#failure-list").innerHTML = failures.map(({ item, missing }) => `
      <div class="failure-row">
        <div class="failure-name">${esc(item.name)}</div>
        <div class="failure-path">${esc(item.path)}</div>
        <div class="failure-missing">${missing.map((field) => `<span class="badge err">${esc(field)}</span>`).join("")}</div>
      </div>`).join("");
    $("#failure-modal").showModal();
  }

  function groupMediaType(group) {
    const first = group[0] || {};
    return (first.match && first.match.media_type) || (first.release && first.release.media_type) || "movie";
  }

  const CATEGORY_TABS = [
    { value: "movie", label: "电影" },
    { value: "tv", label: "电视剧" },
    { value: "anime", label: "动漫" },
    { value: "variety", label: "综艺" },
    { value: "documentary", label: "纪录片" },
  ];
  const CATEGORY_LABELS = Object.fromEntries(CATEGORY_TABS.map((item) => [item.value, item.label]));
  // skipped（自动跳过）不算已整理：文件没有被移动，必须保留整理/匹配
  // 入口，否则用户没有任何 UI 手段重试，只能重新扫描。
  const DONE_STATUSES = new Set(["done"]);
  const ACTIVE_STATUSES = new Set(["queued", "organizing"]);

  function categoryLabel(value) {
    return CATEGORY_LABELS[value] || "电影";
  }

  // Keep this aligned with renamer._category_parts (top-level only).
  function groupCategory(group) {
    const rep = group.find((item) => item.match) || group[0] || {};
    const match = rep.match || {};
    const release = rep.release || {};
    const mediaType = match.media_type || release.media_type || "movie";
    const ids = new Set((match.genre_ids || []).map((value) => Number(value)));
    const genres = (match.genres || []).join(" ").toLowerCase();
    const keywords = (match.keywords || []).join(" ").toLowerCase();
    const showType = String(match.show_type || "").toLowerCase();
    const documentary = ids.has(99) || /纪录|documentary/.test(genres) || showType === "documentary";
    const animation = !documentary && (ids.has(16) || /动画|animation|anime/.test(genres));
    const variety = !animation && !documentary && (
      ids.has(10764)
      || ids.has(10767)
      || /真人秀|脱口秀|综艺|reality|talk|variety/.test(genres)
      || ["reality", "talk show", "variety"].includes(showType)
      || (
        showType === "scripted"
        && (ids.has(35) || /喜剧|comedy/.test(genres))
        && (ids.has(10763) || /新闻|news/.test(genres))
      )
      || (
        /stand-up comedy/.test(keywords)
        && (ids.has(35) || /喜剧|comedy/.test(genres))
      )
    );
    if (documentary) return "documentary";
    if (animation) return "anime";
    if (variety) return "variety";
    return mediaType === "tv" ? "tv" : "movie";
  }

  const PENDING_STATUSES = new Set(["review", "incomplete", "probe_error", "error", "conflict", "skipped"]);

  function retryableProbeError(item) {
    if (!item) return false;
    if (item.error) return item.error_kind !== "permanent";
    return !!state.itemIssues[item.path] && item.error_kind !== "permanent";
  }

  function groupMatchesStatus(group, filter) {
    if (filter === "all") return true;
    if (filter === "missing_fields") return group.some((item) => requiredMissing(item).length > 0);
    if (filter === "permanent_error") return group.some((item) => item.error_kind === "permanent");
    if (filter === "retryable_error") return group.some((item) => item.error && retryableProbeError(item));
    if (filter === "probe_error") return group.some((item) => !!item.error);
    if (filter === "review") return groupStatusFor(group) === "review" || group.some((item) => !item.match);
    if (filter === "matched") return group.every((item) => !!item.match);
    return groupStatusFor(group) === filter;
  }

  function groupStatusBucket(group, running) {
    if (groupOrganized(group)) return "done";
    const status = groupStatusFor(group);
    if (DONE_STATUSES.has(status)) return "done";
    // A recognized/matched group has already passed recognition; only `probing`
    // means the group is still incomplete.  Scan-only completed groups belong in
    // 待处理 so they can be organized, not in 扫描识别中.
    if (status === "recognized" || status === "matched") return "pending";
    if (running && !PENDING_STATUSES.has(status) && !ACTIVE_STATUSES.has(status)) return "scanning";
    return "pending";
  }

  function itemOrganized(item) {
    return !!item && (!!item.organized || DONE_STATUSES.has(item.autoStatus || ""));
  }

  function groupOrganized(group) {
    if (group.length > 0 && group.every(itemOrganized)) return true;
    // 跨季合并组会覆盖多个目录（Season 1/2/…），只有每个目录都已整理才算完成。
    const statuses = groupBackendStatuses(group);
    return statuses.length > 0 && statuses.every((status) => DONE_STATUSES.has(status) || status === "skipped");
  }

  // 收集组内所有 item 所属目录（去重）的后端组状态，跨季组不再只看第一集目录。
  function groupBackendStatuses(group) {
    const dirs = new Set();
    for (const item of group) {
      const dir = dirname(item.path || "");
      if (dir) dirs.add(dir);
      const bdir = backendDirKey(item.path || "");
      if (bdir) dirs.add(bdir);
    }
    const statuses = [];
    for (const dir of dirs) {
      const auto = (state.autoStates || {})[dir];
      if (auto && auto.status) statuses.push(auto.status);
    }
    return statuses;
  }

  // 扫描终态后对账：前端本地写入的 queued/organizing/probing 条目，若后端
  // 结果里没有对应键（部分成功路径会移除组键），按文件事实重算——全部已
  // 整理则置 done，否则删除残留条目，避免徽标永久卡在「整理中」。
  function reconcileAutoStates(backendStates) {
    const active = new Set(["queued", "organizing", "probing"]);
    for (const [dir, value] of Object.entries(state.autoStates || {})) {
      if (!value || !active.has(value.status)) continue;
      if (backendStates && backendStates[dir]) continue;
      const items = (state.items || []).filter((item) =>
        dirname(item.path || "") === dir || backendDirKey(item.path || "") === dir);
      if (items.length && items.every((item) => itemOrganized(item))) {
        state.autoStates[dir] = { status: "done", total: items.length };
      } else if (!state.scanRunning) {
        delete state.autoStates[dir];
      }
    }
  }

  function groupTitleFor(group) {
    const rep = group.find((item) => item.match && item.match.poster_url) || group.find((item) => item.match) || group[0] || {};
    return (rep.match && rep.match.title) || (rep.candidates && rep.candidates[0] && rep.candidates[0].title) || basename(displayDir(rep)) || rep.name || "";
  }

  function groupMatchesSearch(group, rootPath) {
    const query = String(state.scanSearchByRoot.get(rootPath) || "").trim().toLowerCase();
    if (!query) return true;
    const rep = group.find((item) => item.match) || group[0] || {};
    const match = rep.match || {};
    const titles = [
      match.title, match.original_title,
      ...(rep.candidates || []).flatMap((candidate) => [candidate.title, candidate.original_title]),
      groupTitleFor(group),
    ].filter(Boolean).map((value) => String(value).trim().toLowerCase());
    if ((state.scanSearchModeByRoot.get(rootPath) || "fuzzy") === "exact") {
      if (titles.includes(query)) return true;
      return /^\d+$/.test(query) && String(match.tmdb_id || "") === query;
    }
    return titles.some((title) => title.includes(query));
  }

  function groupStatusFor(group) {
    const statuses = groupBackendStatuses(group);
    if (statuses.length) {
      // 聚合规则：进行中优先展示；全部终态（done/skipped）才算完成；
      // 异常态按 conflict > incomplete > probe_error > error > review 取最严重的一个。
      if (statuses.includes("organizing")) return "organizing";
      if (statuses.includes("queued")) return "queued";
      if (statuses.every((status) => status === "done" || status === "skipped")) return "done";
      for (const status of ["conflict", "incomplete", "probe_error", "error", "review"]) {
        if (statuses.includes(status)) return status;
      }
      return statuses[0];
    }
    return group.every((item) => !!item.match) ? "matched" : "review";
  }

  function scanGroupMap() {
    const groups = new Map();
    for (const item of state.items || []) {
      const key = item.match && item.match.tmdb_id ? `tmdb:${item.match.tmdb_id}` : `dir:${dirname(item.path)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    }
    return groups;
  }

  function anyGroupsCollapsed(rootPath) {
    for (const { key, group } of groupsForRoot(rootPath)) {
      const tv = groupMediaType(group) === "tv";
      const representative = group.find((item) => item.match) || group[0];
      const match = representative && representative.match;
      const complete = group.every((item) => requiredMissing(item).length === 0);
      const auto = !!(tv && match && complete && (match.score || 0) >= 0.999);
      if (groupCollapsed(key, auto, rootPath)) return true;
    }
    return false;
  }

  function renderItems() {
    rebuildItemIndexes();
    state.groups = new Map();
    let index = 0;
    const containers = $$("[data-root-results]");
    for (const container of containers) {
      const rootPath = container.dataset.rootResults;
      const rootItems = state.rootItems.get(rootPath) || [];
      if (!rootItems.length) {
        container.innerHTML = `<div class="empty root-empty">暂无扫描结果</div>`;
        continue;
      }
      const grouped = state.rootGroups.get(rootPath) || new Map();
      const entries = Array.from(grouped.entries()).map(([key, group]) => ({
        key, group,
        time: Math.max(...group.map((item) => Number(item.seen_at || item.mtime || 0))),
        mtime: Math.max(...group.map((item) => Number(item.mtime || 0))),
        name: group[0] ? group[0].name : "",
      }));
      const sort = state.scanSort || "mtime_desc";
      entries.sort((a, b) => {
        if (sort === "seen_asc") return a.time - b.time || a.name.localeCompare(b.name, "zh");
        if (sort === "mtime_desc") return b.mtime - a.mtime || a.name.localeCompare(b.name, "zh");
        if (sort === "name") return a.name.localeCompare(b.name, "zh");
        return b.time - a.time || a.name.localeCompare(b.name, "zh");
      });
      const counts = rootScanCounts(rootPath);
      const tab = counts.tab;
      const category = counts.category;
      const searchedEntries = entries.filter(({ group }) => groupMatchesSearch(group, rootPath));
      const tabEntries = searchedEntries.filter(({ group }) => {
        if (category !== "all" && groupCategory(group) !== category) return false;
        return groupStatusBucket(group, counts.running) === tab;
      });
      const statusFilter = state.scanStatusFilters.get(rootPath) || "all";
      const filteredEntries = tabEntries.filter(({ group }) => groupMatchesStatus(group, statusFilter));
      const viewItems = filteredEntries.flatMap(({ group }) => group);
      const viewMatched = viewItems.filter((item) => !!item.match).length;
      const viewFailed = viewItems.length - viewMatched;
      const pageSize = 10;
      const totalPages = Math.max(1, Math.ceil(filteredEntries.length / pageSize));
      const pageKey = `${rootPath}|${tab}|${category}`;
      let page = state.scanPages.get(pageKey) || 0;
      page = Math.max(0, Math.min(page, totalPages - 1));
      state.scanPages.set(pageKey, page);
      const pageEntries = filteredEntries.slice(page * pageSize, (page + 1) * pageSize);
      let rows = "";
      for (const { key, group } of pageEntries) {
        const id = `g${index++}`;
        state.groups.set(id, group);
        rows += groupHtml(id, key, group);
      }
      if (!rows) rows = `<tbody><tr><td colspan="8"><div class="empty">没有符合筛选条件的分组</div></td></tr></tbody>`;
      const pager = filteredEntries.length ? `<div class="pager">
        <button class="btn tiny ghost" data-scan-page="${esc(rootPath)}" data-scan-tab-page="${tab}" data-scan-category-page="${category}" data-delta="-1" ${page === 0 ? "disabled" : ""}>上一页</button>
        <span>第 ${page + 1} / ${totalPages} 页 · 共 ${filteredEntries.length} 组</span>
        <button class="btn tiny ghost" data-scan-page="${esc(rootPath)}" data-scan-tab-page="${tab}" data-scan-category-page="${category}" data-delta="1" ${page >= totalPages - 1 ? "disabled" : ""}>下一页</button>
      </div>` : "";
      container.innerHTML = `
        <div class="root-results-head">
          <div class="chips">
            <span class="chip">结果<strong>${viewItems.length}</strong> 个文件</span>
            <span class="chip ok">已匹配<strong>${viewMatched}</strong> 个文件</span>
            ${viewFailed ? `<span class="chip warn">未匹配<strong>${viewFailed}</strong> 个文件</span>` : ""}
            ${(state.scanTasks || []).some((t) => t.path === rootPath && t.result && t.result.stats && t.result.stats.truncated) ? `<span class="chip warn" title="扫描达到绝对保护上限（100000 个文件），超出部分未扫描；请拆分目录或分批扫描">已截断</span>` : ""}
          </div>
          <div class="inline-actions">
            <select data-scan-status-filter="${esc(rootPath)}" class="input short" aria-label="按待处理原因筛选">
              <option value="all" ${statusFilter === "all" ? "selected" : ""}>全部状态</option>
              <option value="review" ${statusFilter === "review" ? "selected" : ""}>缺匹配 / 待确认</option>
              <option value="missing_fields" ${statusFilter === "missing_fields" ? "selected" : ""}>缺少必要字段</option>
              <option value="conflict" ${statusFilter === "conflict" ? "selected" : ""}>目标冲突</option>
              <option value="retryable_error" ${statusFilter === "retryable_error" ? "selected" : ""}>可重试错误</option>
              <option value="permanent_error" ${statusFilter === "permanent_error" ? "selected" : ""}>永久错误（勿批量重试）</option>
              <option value="probing" ${statusFilter === "probing" ? "selected" : ""}>探测中</option>
              <option value="recognized" ${statusFilter === "recognized" ? "selected" : ""}>已识别</option>
              <option value="matched" ${statusFilter === "matched" ? "selected" : ""}>已匹配</option>
              <option value="queued" ${statusFilter === "queued" ? "selected" : ""}>已确认待整理</option>
              <option value="organizing" ${statusFilter === "organizing" ? "selected" : ""}>整理中</option>
              <option value="done" ${statusFilter === "done" ? "selected" : ""}>已整理</option>
              <option value="incomplete" ${statusFilter === "incomplete" ? "selected" : ""}>待补全</option>
              <option value="probe_error" ${statusFilter === "probe_error" ? "selected" : ""}>全部探测异常</option>
              <option value="skipped" ${statusFilter === "skipped" ? "selected" : ""}>已跳过</option>
              <option value="error" ${statusFilter === "error" ? "selected" : ""}>整理失败</option>
            </select>
            <select data-scan-sort="${esc(rootPath)}" class="input short">
              <option value="seen_desc" ${sort === "seen_desc" ? "selected" : ""}>识别时间倒序</option>
              <option value="seen_asc" ${sort === "seen_asc" ? "selected" : ""}>识别时间正序</option>
              <option value="mtime_desc" ${sort === "mtime_desc" ? "selected" : ""}>修改时间倒序</option>
              <option value="name" ${sort === "name" ? "selected" : ""}>名称</option>
            </select>
            <button class="btn tiny ghost" data-root-select="${esc(rootPath)}">全选本页</button>
          </div>
        </div>
        <div class="table-wrap">
          <table class="items-table">
            <thead><tr><th class="col-check"></th><th colspan="6">原文件名 → 新名称（路径在下方）</th><th class="col-act"></th></tr></thead>
            ${rows}
          </table>
        </div>${pager}`;
      container.querySelectorAll("[data-group-id]").forEach((row) => {
        const group = state.groups.get(row.dataset.groupId) || [];
        const box = row.querySelector("[data-group-select]");
        if (!box) return;
        const count = group.filter((item) => state.selected.has(item.path)).length;
        box.checked = group.length > 0 && count === group.length;
        box.indeterminate = count > 0 && count < group.length;
      });
      container.querySelectorAll(".season-head").forEach((row) => {
        const group = state.groups.get(row.dataset.groupId) || [];
        const season = Number(row.dataset.season);
        const seasonItems = seasonVersionItems(group, season, row.dataset.version);
        const box = row.querySelector("[data-season-select]");
        if (!box) return;
        const count = seasonItems.filter((item) => state.selected.has(item.path)).length;
        box.checked = seasonItems.length > 0 && count === seasonItems.length;
        box.indeterminate = count > 0 && count < seasonItems.length;
      });
    }
    updateRootScanControls();
    updateSelection();
  }

  function effectiveSeason(item) {
    const override = state.overrides.get(item.path) || {};
    const value = override.season != null ? override.season : (item.release && item.release.season);
    const n = Number(value);
    return Number.isFinite(n) ? n : -1;
  }

  function effectiveEpisode(item) {
    const override = state.overrides.get(item.path) || {};
    const value = override.episode != null ? override.episode : (item.release && item.release.episode);
    const n = Number(value);
    return Number.isFinite(n) ? n : 999999;
  }

  function parentOfSeason(path) {
    const parent = dirname(path);
    const name = basename(parent).toLowerCase();
    return /^(season|s)\s*0?\d+|第.*季/.test(name) ? dirname(parent) : parent;
  }

  function displayDir(item) {
    const type = (item.match && item.match.media_type) || (item.release && item.release.media_type);
    return type === "tv" ? parentOfSeason(item.path) : dirname(item.path);
  }

  // 分段展示：扫描不再截断（全量流式），这里只用单段大小给用户一个
  // 可感知的进度刻度（第 N 段），数据来自设置 max_scan_files。
  function segmentText(done, total) {
    if (total || !done) return "";
    const seg = Math.max(1, Number((state.settings && state.settings.max_scan_files) || 5000));
    return ` · 第 ${Math.floor((done - 1) / seg) + 1} 段`;
  }

  function activityText(stage) {
    return ({ probing: "正在探测", recognizing: "正在识别", organizing: "正在整理" })[stage] || "";
  }

  function statusText(status) {
    return ({
      organizing: "整理中", queued: "已确认待整理", done: "已整理", skipped: "已跳过", review: "待确认", incomplete: "待补全", probe_error: "探测异常", error: "整理失败", conflict: "目标冲突",
      recognized: "已识别", probing: "探测中",
    })[status] || status || "";
  }

  function groupCollapsed(key, autoCollapsed, rootPath = "") {
    const expandMode = state.expandAllByRoot.get(rootPath) || "";
    if (expandMode === "open") return false;
    if (expandMode === "closed") return true;
    if (state.expandedGroups.has(key)) return false;
    if (state.collapsedGroups.has(key)) return true;
    // 默认全部折叠（含电影）：展开组只展示到季/版本子组一层，
    // 文件仍收在季里，需要再点一次季才展开到末级。
    return true;
  }

  // 组的自动折叠判定（与 groupHtml 内逻辑一致），供退出全局展开模式时
  // 固化逐组状态使用。
  function groupAutoCollapsed(group) {
    const tv = groupMediaType(group) === "tv";
    const representative = group.find((item) => item.match) || group[0];
    const match = representative && representative.match;
    const complete = group.every((item) => requiredMissing(item).length === 0);
    return !!(tv && match && complete && (match.score || 0) >= 0.999);
  }

  function toggleGroupCollapse(key, autoCollapsed, rootPath = "") {
    // 先算目标状态再改任何状态：全局展开模式下被点的组是展开的，
    // 点击意图是折叠它。
    const wasCollapsed = groupCollapsed(key, autoCollapsed, rootPath);
    if (state.expandAllByRoot.get(rootPath)) {
      // 退出全局展开/折叠前，把其它组的当前可见状态固化成逐组状态：
      // 否则它们回落到默认折叠，「全部展开」点一个组头会把其它组全收起。
      for (const { key: gkey, group } of groupsForRoot(rootPath)) {
        if (gkey === key) continue;
        if (groupCollapsed(gkey, groupAutoCollapsed(group), rootPath)) state.collapsedGroups.add(gkey);
        else state.expandedGroups.add(gkey);
      }
      state.expandAllByRoot.delete(rootPath);
    }
    if (wasCollapsed) {
      state.collapsedGroups.delete(key);
      state.expandedGroups.add(key);
    } else {
      state.expandedGroups.delete(key);
      state.collapsedGroups.add(key);
    }
    renderItems();
  }

  // 一季内若存在多个版本签名，按版本拆子组渲染：每个版本有自己的徽标与
  // 「匹配本版本」入口，手动补全只作用于该版本，避免跨版本覆盖。
  function renderSeasonFiles(id, key, season, seasonItems, alt, rootExpand) {
    const versions = versionGroups(seasonItems);
    if (versions.size <= 1) return seasonItems.map((item) => fileRow(item, true, alt)).join("");
    // 版本拆分键 = 片源|分辨率|编码|HDR|帧率（文件名解析 hint）。
    // 徽标必须直接展示这些分量并高亮差异：否则两个版本可能只差在
    // 片源 hint，而探测徽标完全一样，用户看不出区别。
    const versionComps = Array.from(versions.keys()).map((vk) => vk.split("|"));
    // 差异字段判定「双向」：分量在任意两个版本间不同，则该分量在所有
    // 版本的徽标上都高亮。旧逻辑只对「与版本 1 不同」生效，版本 1 的
    // 差异字段永远不高亮，看不出它在区分什么。
    const compLen = Math.max(0, ...versionComps.map((c) => c.length));
    const diffByIndex = Array.from({ length: compLen }, (_, i) =>
      new Set(versionComps.map((c) => c[i] || "")).size > 1);
    let html = "";
    let index = 0;
    for (const [vk, items] of versions) {
      index += 1;
      // 展开状态用稳定组键（dir:/tmdb:），位置性 id（g0/g1）在切 tab、
      // 翻页、筛选后会指向别的组，导致展开状态错乱。
      const versionId = `${key}:s${season}:v${index}`;
      const vCollapsed = !state.expandedSeasons.has(versionId);
      const comps = vk.split("|");
      const tags = comps
        .map((c, i) => {
          if (!c) return null;
          // fps 分量（versionKey 第 5 位）展示时补「fps」后缀，与探测徽标一致
          const text = i === 4
            ? (/fps$/i.test(c) ? c : (fpsTag(c) || `${c}fps`))
            : c;
          return { text, diff: !!diffByIndex[i] };
        })
        .filter(Boolean);
      const tagHtml = tags.length
        ? tags.map((t) => `<span class="badge${t.diff ? " diff" : ""}" title="版本拆分字段${t.diff ? "（版本间差异）" : ""}">${esc(t.text)}</span>`).join("")
        : `<span class="badge">默认版本</span>`;
      html += `<tr class="season-head version-head" data-season-id="${esc(versionId)}" data-group-id="${id}" data-season="${season}" data-version="${esc(vk)}">
        <td colspan="8">
          <button class="season-toggle" data-season-toggle="${esc(versionId)}">${vCollapsed ? "▸" : "▾"} 版本 ${index}</button>
          <input type="checkbox" data-season-select aria-label="选择版本 ${index}" class="season-check"${items.every(itemOrganized) ? " disabled" : ""}>
          <span class="badge group-file-count">${items.length} 个文件</span>
          ${tagHtml}
          <span class="season-actions">
            <button class="btn tiny ghost" data-season-action="match" data-group-id="${id}" data-season="${season}" data-version="${esc(vk)}"${items.every(itemOrganized) ? " disabled" : ""}>匹配本版本</button>
          </span>
        </td>
      </tr>`;
      if (!vCollapsed) html += items.map((item) => fileRow(item, true, alt, false, true)).join("");
    }
    return html;
  }

  function groupHtml(id, key, group) {
    const alt = Number(String(id).replace(/\D/g, "")) % 2 === 1;
    const representative = group.find((item) => item.match && item.match.poster_url) || group.find((item) => item.match) || group[0];
    const groupPath = displayDir(representative);
    const match = representative.match || null;
    const candidates = representative.candidates || [];
    const media = representative.media || {};
    const video = media.video || {};
    const hdr = video.hdr || {};
    const release = representative.release || {};
    const title = match?.title || (candidates[0] && candidates[0].title) || basename(groupPath) || "未命名";
    const year = match?.year || release.year || "";
    const isTv = (match?.media_type || release.media_type || "movie") === "tv";
    const type = categoryLabel(groupCategory(group));
    const missingRows = group
      .map((item) => ({ item, missing: requiredMissing(item) }))
      .filter((row) => row.missing.length && row.item.error_kind !== "permanent");
    // 永久探测错误的文件不计入「补探缺字段」（重探无意义），但数量仍
    // 在 tooltip 里提示，引导用户到文件行单独处理。
    const permanentCount = group.filter((item) => item.error_kind === "permanent" && requiredMissing(item).length).length;
    const missingFields = Array.from(new Set(missingRows.flatMap((row) => row.missing)));
    // 徽标只写字段名会让用户去检查代表集（信息完整）后困惑：
    // 明确列出组内是哪几个文件缺什么字段。
    const missingDetail = missingRows.length
      ? `${missingFields.join("、")} —— 组内 ${missingRows.length} 个文件缺失：\n${
          missingRows.slice(0, 3).map((row) => `${basename(row.item.path)}：${row.missing.join("、")}`).join("\n")
        }${missingRows.length > 3 ? `\n… 等共 ${missingRows.length} 个文件` : ""}${permanentCount ? `\n另有 ${permanentCount} 个永久探测错误文件（重探无意义，请在文件行单独处理）` : ""}`
      : "";
    const poster = match && match.poster_url
      ? `<img class="tmdb-poster group-poster" loading="lazy" decoding="async" src="${esc(posterSrc(match.poster_url, "w92"))}" onerror="this.onerror=null;this.src='${esc(match.poster_url)}'" alt="">`
      : `<div class="tmdb-poster group-poster"></div>`;
    const bestAudio = (media.audios || [])[media.best_audio_index] || (media.audios || [])[0] || {};
    const badges = [];
    // Keep this order aligned with the default template fields.
    const srcLabel = group.map((row) => effectiveSource(row)).find(Boolean) || "";
    if (srcLabel) badges.push(`<span class="badge src" title="片源，仅展示">${esc(srcLabel)}</span>`);
    if (video.resolution) badges.push(`<span class="badge res">${esc(video.resolution)}</span>`);
    if (video.codec_short || video.codec) badges.push(`<span class="badge codec">${esc(video.codec_short || video.codec)}</span>`);
    if (hdr.display) badges.push(`<span class="badge ${hdr.dolby_vision ? "dv" : "hdr"}">${esc(hdr.display)}</span>`);
    if (video.bit_depth) badges.push(`<span class="badge">${esc(video.bit_depth)}bit</span>`);
    if (video.fps_text || video.fps) badges.push(`<span class="badge">${esc(fpsTag(video.fps_text || video.fps))}</span>`);
    const score = match ? (missingFields.length ? "字段缺失" : Math.round((match.score || 0) * 100) + "%") : "";
    if (bestAudio.label) badges.push(`<span class="badge audio">${esc(shortAudioLabel(bestAudio.label))}</span>`);
    if (match && (match.platforms || []).length) badges.push(`<span class="badge web" title="TMDB 播放平台">${esc(match.platforms.join(" / "))}</span>`);
    const versionsBySeason = isTv ? versionSummary(group) : new Map();
    const multiVersionSeasons = Array.from(versionsBySeason.entries()).filter(([, count]) => count > 1);
    if (multiVersionSeasons.length) {
      const detail = multiVersionSeasons.map(([season, count]) => `${season >= 0 ? `Season ${season}` : "未分季"}: ${count} 个版本`).join("；");
      badges.push(`<span class="badge web" title="${esc(detail)}；各季内按版本子组分别匹配/补全">多版本</span>`);
    }
    if (media.container) badges.push(`<span class="badge">${esc(media.container)}</span>`);
    if (missingFields.length) badges.push(`<span class="badge err" title="${esc(missingDetail)}">缺 ${esc(missingFields.join("/"))}</span>`);
    const matchLine = match
      ? `${type} · ${year || "年份未知"} <span class="score">${score}</span>`
      : candidates.length
        ? `待确认 · ${esc(candidates[0].title || "")} 等 ${candidates.length} 个候选`
        : "未匹配 · 可手动搜索";
    // Movies stay expanded: one movie can have multiple versions/files.
    const autoCollapsed = !!(isTv && match && !missingFields.length && !multiVersionSeasons.length && (match.score || 0) >= 0.999);
    const rootPath = representative.rootPath || (group[0] && group[0].rootPath) || "";
    const probing = group.some((item) => state.reprobePaths.has(item.path));
    const collapsed = groupCollapsed(key, autoCollapsed, rootPath);
    const autoState = state.autoStates[dirname(representative.path)] || null;
    // 跨季合并组覆盖多个目录：徽标状态按目录聚合，而不是只看第一集所在目录。
    const autoStatus = groupBackendStatuses(group).length ? groupStatusFor(group) : (autoState && autoState.status) || "";
    // 组仍在探测/识别中：所有操作留到【待处理】解决，组头/季头只留「信息」。
    const groupProbing = autoStatus === "probing" || groupBackendStatuses(group).includes("probing");
    let autoProgress = "";
    if (autoStatus === "probing" || autoStatus === "organizing") {
      // 进度按组内各目录的后端状态求和；优先取后端键（show 目录），
      // 没有后端条目时才用前端本地键（season 目录），避免重复计数。
      const keys = new Set();
      for (const item of group) {
        const bkey = backendDirKey(item.path || "");
        keys.add(state.autoStates[bkey] ? bkey : dirname(item.path || ""));
      }
      let done = 0;
      let total = 0;
      for (const key of keys) {
        const entry = state.autoStates[key];
        if (entry && (entry.status === "probing" || entry.status === "organizing") && entry.total) {
          done += Math.min(entry.done || 0, entry.total);
          total += entry.total;
        }
      }
      if (!total && autoState && autoState.total) {
        done = Math.min(autoState.done || 0, autoState.total);
        total = autoState.total;
      }
      if (total) autoProgress = ` ${done}/${total}`;
    }
    const autoCurrent = autoState && autoState.current ? autoState.current : "";
    // 所属媒体库的扫描任务暂停时，探测中/整理中/排队中文案追加提示：
    // 队列 worker 与扫描共用暂停信号，暂停时 queued 组不会开始整理。
    const rootTask = state.scanTasks.find((task) => task.path === rootPath);
    const pausedHint = rootTask && rootTask.paused && (autoStatus === "probing" || autoStatus === "organizing" || autoStatus === "queued") ? "（已暂停）" : "";
    const organized = groupOrganized(group);

    // Group seasons once: the header badge and the expanded body must agree.
    const seasons = new Map();
    if (isTv) {
      for (const item of group) {
        const season = effectiveSeason(item);
        if (!seasons.has(season)) seasons.set(season, []);
        seasons.get(season).push(item);
      }
      for (const items of seasons.values()) {
        items.sort((a, b) => effectiveEpisode(a) - effectiveEpisode(b) || a.name.localeCompare(b.name, "zh"));
      }
    }
    const orderedSeasons = Array.from(seasons.entries()).sort((a, b) => a[0] - b[0]);
    const namedSeasonCount = orderedSeasons.filter(([season]) => season >= 0).length;
    const hasUnknownSeason = orderedSeasons.some(([season]) => season < 0);
    const seasonText = isTv
      ? (namedSeasonCount
        ? `${namedSeasonCount} 季${hasUnknownSeason ? " + 未分季" : ""}`
        : "未分季")
      : "";
    const countText = `${group.length} 个文件`;
    let fileRows = "";
    if (!collapsed) {
      if (isTv) {
        for (const [season, seasonItems] of orderedSeasons) {
          // 展开状态用稳定组键：与组头徽标/数据键一致，跨渲染稳定
          const seasonId = `${key}:s${season}`;
          const rootExpand = state.expandAllByRoot.get(rootPath) || "";
          const seasonCollapsed = !state.expandedSeasons.has(seasonId);
          const label = season >= 0 ? `Season ${season}` : "未分季";
          fileRows += `<tr class="season-head" data-season-id="${esc(seasonId)}" data-group-id="${id}" data-season="${season}">
            <td colspan="8">
              <button class="season-toggle" data-season-toggle="${esc(seasonId)}">${seasonCollapsed ? "▸" : "▾"} ${esc(label)}</button>
              <input type="checkbox" data-season-select aria-label="选择 ${esc(label)}" class="season-check"${seasonItems.every(itemOrganized) ? " disabled" : ""}>
              <span class="badge group-file-count">${seasonItems.length} 个文件</span>
              ${(versionsBySeason.get(season) || 1) > 1 ? `<span class="badge web">${versionsBySeason.get(season)} 版本</span>` : ""}
              ${groupProbing ? "" : `<span class="season-actions">
                <button class="btn tiny ghost" data-season-action="match" data-group-id="${id}" data-season="${season}"${seasonItems.every(itemOrganized) ? " disabled" : ""}>匹配本季</button>
              </span>`}
            </td>
          </tr>`;
          if (!seasonCollapsed) fileRows += renderSeasonFiles(id, key, season, seasonItems, alt, rootExpand);
        }
      } else {
        fileRows = group.map((item) => fileRow(item, false, alt, true)).join("");
      }
    }
    return `<tbody class="media-block${alt ? " alt" : ""}"><tr class="media-group-head" data-group-id="${id}" data-group-key="${esc(key)}" data-root="${esc(rootPath)}" data-auto-collapsed="${autoCollapsed ? "1" : "0"}">
      <td colspan="8">
        <div class="media-group-head-inner">
          <button class="group-collapse" data-group-toggle title="${collapsed ? "展开" : "收起"}" aria-label="${collapsed ? "展开" : "收起"} ${esc(title)}" aria-expanded="${!collapsed}">${collapsed ? "▸" : "▾"}</button>
          <input type="checkbox" data-group-select aria-label="选择本组 ${esc(title)}"${organized ? " disabled" : ""}>
          ${poster}
          <div class="media-group-main">
            <div class="group-title copyable" data-copy="${esc(title)}" data-copy-label="标题" title="点击复制标题">${esc(title)}${match && match.tmdb_id ? `<span class="group-tmdb-id copyable" data-copy="${match.tmdb_id}" data-copy-label="TMDB ID" title="点击复制 TMDB ID">TMDB ${match.tmdb_id}</span>` : ""}<span class="badge group-file-count">${seasonText ? `${esc(seasonText)} · ` : ""}${countText}</span></div>
            <div class="group-meta">${matchLine}</div>
            <div class="group-path copyable" data-copy="${esc(groupPath)}" data-copy-label="路径" title="点击复制路径">${esc(groupPath)}</div>
            <div class="badge-row">${badges.join("")}${autoStatus ? `<span class="badge status ${esc(autoStatus)}" title="${esc(autoCurrent)}">${statusText(autoStatus)}${esc(autoProgress)}${pausedHint}</span>` : (!representative.error && !state.itemIssues[representative.path] ? "" : `<span class="badge err" title="${esc(representative.error || state.itemIssues[representative.path] || "")}">探测异常</span>`)}</div>
          </div>
          <div class="group-actions">
            ${(function () {
              if (groupProbing) return `<button class="btn tiny ghost" data-group-action="media">信息</button>`;
              const buttons = [];
              // 「重试可恢复错误」并入「补探缺字段」：探测失败（可重试）的
              // 文件必然缺字段，单独按钮是冗余；永久错误文件跳过批量重探
              // （用文件行上的「重探」单独处理）。
              const reprobeable = missingRows.filter((row) => row.item.error_kind !== "permanent");
              if (reprobeable.length) buttons.push(`<button class="btn tiny ghost" data-group-action="reprobe-missing" ${state.reprobeBusy ? "disabled" : ""}>${probing ? "探测中…" : `补探缺字段（${reprobeable.length}）`}</button>`);
              buttons.push(`<button class="btn tiny ghost" data-group-action="plan" ${organized ? "disabled" : ""} ${state.scanTasks.some((task) => task.path === rootPath && ["queued", "running"].includes(task.status)) ? "disabled" : ""}>整理本组</button>`);
              buttons.push(`<button class="btn tiny ghost" data-group-action="match"${organized ? " disabled" : ""}>${isTv ? "整剧匹配" : "匹配"}</button>`);
              buttons.push(`<button class="btn tiny ghost" data-group-action="media">信息</button>`);
              return buttons.join("");
            })()}
          </div>
        </div>
      </td>
    </tr>` + fileRows + `</tbody>`;
  }

  function fileRow(item, seasonFile = false, alt = false, hideActions = false, versionFile = false) {
    const selected = state.selected.has(item.path);
    const newName = item.proposed || "";
    const same = newName === item.name;
    const oldDir = dirname(item.path);
    const newDir = item.proposed_folder || (newName ? oldDir : "");
    // 扫描闸门失败的补全提示（后端 item_issues），与 item.error 一样可重新探测。
    const issue = (state.itemIssues || {})[item.path];
    return `<tr class="group-file ${seasonFile ? "season-file" : ""}${versionFile ? " version-file" : ""}${alt ? " alt" : ""}" data-path="${esc(item.path)}">
      <td class="col-check"><input type="checkbox" data-select aria-label="选择文件 ${esc(item.name)}" ${selected ? "checked" : ""}${itemOrganized(item) ? " disabled" : ""}></td>
      <td colspan="6">
        <div class="file-lines">
          <div class="file-name-line old"><span class="fl-label">原文件名：</span><span class="copyable" data-copy="${esc(item.name)}" data-copy-label="原文件名" title="点击复制原文件名">${esc(item.name)}</span>${item.autoStatus && item.autoStatus !== "recognized" ? `<span class="file-status ${esc(item.autoStatus)}">${statusText(item.autoStatus)}</span>` : ""}${issue ? `<span class="badge warn" title="${esc(issue)}">补全</span>` : ""}${(() => { const miss = requiredMissing(item); return miss.length ? `<span class="badge warn" title="${esc(miss.join("、"))}">缺 ${esc(miss.join("/"))}</span>` : ""; })()}${item.error ? `<span class="badge err" title="${esc(item.error)}">探测失败</span>` : ""}</div>
          ${item.error ? `<div class="file-error-line" title="${esc(item.error)}">探测失败：${esc(item.error.length > 160 ? item.error.slice(0, 160) + "…" : item.error)}</div>` : ""}
          <div class="file-name-line new ${same ? "same" : ""}"><span class="fl-label">新文件名：</span>${newName ? `<span class="copyable" data-copy="${esc(newName)}" data-copy-label="新文件名" title="点击复制新文件名">${esc(newName)}</span>` : `<span class="muted">需要 TMDB 匹配</span>`}</div>
          <div class="file-target-line"><span class="fl-label">新目录：</span>${newDir ? `<span class="copyable" data-copy="${esc(newDir)}" data-copy-label="新目录" title="点击复制新目录">${esc(newDir)}</span>` : `<span class="muted">待定</span>`}</div>
          <div class="file-path-line"><span class="fl-label">原目录：</span><span class="copyable" data-copy="${esc(oldDir)}" data-copy-label="原目录" title="点击复制原目录">${esc(oldDir)}</span><span class="file-time" title="文件大小 · 扫描识别时间（本工具时钟）">${item.size ? fmtSize(item.size) + " · " : ""}${item.seen_at ? fmtDate(item.seen_at) : ""}</span></div>
        </div>
      </td>
      <td class="col-act">${hideActions ? "" : `${item.error || issue ? `<button class="btn ghost" data-action="reprobe" ${state.reprobeBusy ? "disabled" : ""}>${state.reprobePaths.has(item.path) ? "探测中…" : "重探"}</button>` : ""}<button class="btn ghost" data-action="match">匹配</button><button class="btn ghost" data-action="media">信息</button>`}</td>
    </tr>`;
  }

  function updateSelection() {
    const selectedItems = Array.from(state.selected)
      .map((path) => itemAt(path))
      .filter((item) => item && !itemOrganized(item));
    const selectedPaths = selectedItems.map((item) => item.path);
    const groupCount = selectedGroups(selectedPaths).length;
    const count = $("#selected-count");
    if (count) count.textContent = selectedItems.length;
    const bytes = selectedItems.reduce((sum, item) => sum + (item.size || 0), 0);
    const media = $("#selected-media");
    if (media) media.textContent = selectedItems.length ? `· ${fmtSize(bytes)}` : "";
    const planButton = $("#btn-plan");
    if (planButton) {
      planButton.disabled = selectedItems.length === 0 || state.scanRunning;
      planButton.textContent = selectedItems.length ? `整理选中 (${selectedItems.length})` : "整理选中";
    }
    const bar = $("#selection-bar");
    if (bar) {
      const show = state.tab === "scan" && selectedItems.length > 0;
      bar.classList.toggle("hidden", !show);
      document.body.classList.toggle("has-selection", show);
      if (show) {
        $("#selection-count").textContent = selectedItems.length;
        $("#selection-groups").textContent = groupCount;
        const barPlan = $("#selection-plan");
        if (barPlan) barPlan.disabled = state.scanRunning;
      }
    }
  }

  // ------------------------------------------------------------------ match modal
  const MANUAL_FIELDS = [
    ["match-source", "source"], ["match-resolution", "resolution"],
    ["match-codec", "video_codec_short"], ["match-hdr", "hdr"],
    ["match-bit-depth", "bit_depth_tag"], ["match-fps", "fps_tag"],
    ["match-audio", "audio"],
  ];

  function ensureSelectValue(id, value) {
    const select = $("#" + id);
    if (![...select.options].some((option) => option.value === value)) {
      select.add(new Option(value, value));
    }
    select.value = value;
  }

  // HDR / 音频多选 chips：选中多个值逗号合并存进隐藏字段
  // （如 DV P7.HDR10,HDR10+），命名/徽标按原字符串写入新文件名。
  const HDR_PRESETS = ["SDR", "HDR10", "HDR10+", "HLG", "DV P5", "DV P8.HDR10", "DV P8.HLG", "DV P7.HDR10", "DV", "HDR Vivid"];

  function chipFieldCandidates(id) {
    const parts = String($("#" + id).value || "").split(",").map((s) => s.trim()).filter(Boolean);
    if (id === "match-hdr") return [...new Set([...HDR_PRESETS, (state.matchAuto || {}).hdr || "", ...parts])].filter(Boolean);
    // 音频：候选 = 各目标文件探测出的音频标签 + 当前值；自定义输入另加。
    const targets = state.matchGroupPaths && state.matchGroupPaths.length ? state.matchGroupPaths : (state.matchPath ? [state.matchPath] : []);
    const probed = [];
    for (const path of targets) {
      const row = itemAt(path) || {};
      const audios = (row.media || {}).audios || [];
      for (const au of audios) if (au && au.label) probed.push(au.label);
    }
    const auto = (state.matchAuto || {}).audio || "";
    return [...new Set([...parts, ...probed, auto ? [auto] : []].flat())].filter(Boolean);
  }

  function renderChipField(id) {
    const box = $("#" + id + "-chips");
    const field = $("#" + id);
    if (!box || !field) return;
    const selected = String(field.value || "").split(",").map((s) => s.trim()).filter(Boolean);
    const all = chipFieldCandidates(id);
    box.innerHTML = all.map((v) =>
      `<button type="button" class="chip-toggle${selected.includes(v) ? " on" : ""}" data-chip="${esc(v)}" title="${selected.includes(v) ? "点击取消" : "点击选中"}">${esc(v)}</button>`
    ).join("");
    box.querySelectorAll("[data-chip]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const v = btn.dataset.chip;
        const cur = String(field.value || "").split(",").map((s) => s.trim()).filter(Boolean);
        const next = cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v];
        field.value = next.join(",");
        renderChipField(id);
        field.classList.add("dirty");
        state.matchDirty = true;
        updateMatchDirtySummary();
      });
    });
  }

  // 匹配弹窗「本次将覆盖哪些字段」实时摘要 + 混合字段提示。
  function updateMatchDirtySummary() {
    const box = $("#match-dirty-summary");
    if (!box) return;
    const initial = state.matchManualInitial || {};
    const labels = [];
    for (const [id, key] of MANUAL_FIELDS) {
      const el = $("#" + id);
      if (!el) continue;
      const changed = el.value.trim() !== String(initial[key] || "");
      el.classList.toggle("dirty", changed);
      if (changed) {
        const field = el.closest(".field");
        const labelEl = field && typeof field.querySelector === "function" ? field.querySelector("span") : null;
        labels.push(labelEl ? (labelEl.dataset.baseLabel || labelEl.textContent) : key);
      }
    }
    const scopeSize = (state.matchGroupPaths || (state.matchPath ? [state.matchPath] : [])).length;
    box.hidden = !labels.length && scopeSize <= 1;
    box.textContent = labels.length
      ? `本次将只覆盖：${labels.join("、")}（应用到范围内全部文件；未列出的字段各文件保留原值）`
      : "未修改技术字段——只保存匹配信息，不改任何文件的技术字段";
  }

  function fillManualFields(manual, item, targets = null) {
    const release = (item && item.release) || {};
    const media = (item && item.media) || {};
    const video = media.video || {};
    const hdr = video.hdr || {};
    const best = (media.audios || [])[media.best_audio_index] || (media.audios || [])[0] || {};
    const auto = {
      source: sourceLabel(release),
      resolution: video.resolution || "",
      video_codec_short: video.codec_short || video.codec || "",
      hdr: hdr.label || hdr.display || (media.video ? "SDR" : ""),
      bit_depth_tag: video.bit_depth ? `${video.bit_depth}bit` : "",
      fps_tag: fpsTag(video.fps_text || video.fps),
      audio: best.label || "",
    };
    // 多文件范围（整剧/整季/多版本）：逐字段检测范围内各文件的实际值是否
    // 一致。不一致的字段标注「混合」，初始值置空——不改动就不会覆盖，
    // 消除“预填代表值看起来像要全量覆盖”的误导。
    const mixed = new Set();
    if (targets && targets.length > 1) {
      for (const [id, key] of MANUAL_FIELDS) {
        const values = new Set();
        for (const path of targets) {
          const row = itemAt(path) || {};
          const rv = (row.release || {});
          const md = (row.media || {});
          const vd = md.video || {};
          const hd = vd.hdr || {};
          const au = (md.audios || [])[md.best_audio_index] || (md.audios || [])[0] || {};
          const own = (state.overrides.get(path) || {}).manual || {};
          const value = own[key] || ({
            source: sourceLabel(rv),
            resolution: vd.resolution || "",
            video_codec_short: vd.codec_short || vd.codec || "",
            hdr: hd.label || hd.display || (md.video ? "SDR" : ""),
            bit_depth_tag: vd.bit_depth ? `${vd.bit_depth}bit` : "",
            fps_tag: fpsTag(vd.fps_text || vd.fps),
            audio: au.label || "",
          })[key] || "";
          values.add(String(value));
        }
        if (values.size > 1) mixed.add(key);
      }
    }
    state.matchMixed = mixed;
    state.matchAuto = auto;
    state.matchManualInitial = {};
    for (const [id, key] of MANUAL_FIELDS) {
      const field = $("#" + id).closest(".field");
      const isMixed = mixed.has(key);
      const value = isMixed ? "" : ((manual && manual[key]) || auto[key] || "");
      if (id === "match-hdr" || id === "match-audio") {
        $("#" + id).value = value;
        renderChipField(id);
      } else if (value) {
        ensureSelectValue(id, value);
      } else {
        $("#" + id).value = "";
      }
      if (field) {
        field.classList.toggle("mixed", isMixed);
        const labelEl = typeof field.querySelector === "function" ? field.querySelector("span") : null;
        const baseLabel = labelEl ? labelEl.dataset.baseLabel || labelEl.textContent : "";
        if (labelEl) {
          labelEl.dataset.baseLabel = baseLabel.replace(/（混合·保留原值）$/, "");
          labelEl.textContent = isMixed ? `${labelEl.dataset.baseLabel}（混合·保留原值）` : labelEl.dataset.baseLabel;
        }
      }
      state.matchManualInitial[key] = $("#" + id).value;
      $("#" + id).classList.remove("dirty");
    }
    updateMatchDirtySummary();
  }

  // Only controls the user actually changed become a group-wide edit. This keeps
  // version-specific fields on every other file intact when a show/season is saved.
  // null means "return this field to each file's own auto-detected value".
  function readManualFieldEdits() {
    const edits = {};
    const auto = state.matchAuto || {};
    const initial = state.matchManualInitial || {};
    const mixed = state.matchMixed || new Set();
    for (const [id, key] of MANUAL_FIELDS) {
      const value = $("#" + id).value.trim();
      if (value === String(initial[key] || "")) continue;
      // 混合字段初始为空：用户明确选择任何值（哪怕与代表值相同）都是
      // 「统一为该值」的意图，不能转成 null（各文件保留原值）。
      if (mixed.has(key)) {
        if (value) edits[key] = value;
        continue;
      }
      edits[key] = value && value !== (auto[key] || "") ? value : null;
    }
    return edits;
  }

  function mergeManualEdits(current, edits) {
    const manual = { ...(current || {}) };
    for (const [key, value] of Object.entries(edits || {})) {
      if (value == null || value === "") delete manual[key];
      else manual[key] = value;
    }
    return manual;
  }

  function openMatch(path) {
    const item = itemAt(path);
    if (!item) return;
    if (!state.matchGroupPaths) state.matchGroupPaths = null;
    state.matchPath = path;
    state.matchChoice = null;
    const release = item.release || {};
    const override = state.overrides.get(path) || {};
    const match = item.match || {};
    const editedTargetCount = (state.matchGroupPaths || [path]).length;
    const showScope = state.matchScope === "show";
    const seasonScope = state.matchScope === "season";
    const versionScope = state.matchScope === "version";
    const organizeScope = state.matchScope === "organize";
    const groupLabel = (match.media_type || release.media_type) === "tv" ? "整剧匹配" : "本组匹配";
    $("#match-eyebrow").textContent = organizeScope ? "ORGANIZE FIELDS" : "TMDB MATCH";
    // 多文件范围（整剧/整季/多版本）标题显示组名而不是代表集文件名：
    // 单个文件名会让人以为这次匹配只作用于这个文件。
    const groupRep = (state.matchGroupPaths || []).map((p) => itemAt(p)).find(Boolean) || item;
    const groupDir = displayDir(groupRep || item);
    $("#match-title").textContent = organizeScope
      ? `${basename(displayDir(item))} · 整理字段`
      : (state.matchGroupPaths && state.matchGroupPaths.length > 1)
        ? `${basename(groupDir)}（${editedTargetCount} 个文件）`
        : item.name;
    $("#match-tmdb-id").value = match.tmdb_id || override.tmdb_id || "";
    $("#match-query").value = override.title || match.title || release.title || "";
    $("#match-type").value = override.media_type || match.media_type || release.media_type || "movie";
    $("#match-year").value = override.year || match.year || release.year || "";
    $("#match-scope").textContent = organizeScope
      ? `整理本组 · ${editedTargetCount} 个文件`
      : showScope
        ? `${groupLabel} · ${editedTargetCount} 个文件`
        : seasonScope
          ? `单季匹配 · Season ${override.season || release.season || "?"} · ${editedTargetCount} 个文件`
          : versionScope
            ? `单版本匹配 · ${editedTargetCount} 个文件`
            : "单文件匹配";
    $("#match-season").value = override.season != null ? override.season : (release.season != null ? release.season : "");
    $("#match-episode").value = override.episode != null ? override.episode : (release.episode != null ? release.episode : "");
    $("#match-season").closest(".field").classList.toggle("hidden", showScope || organizeScope);
    $("#match-episode").closest(".field").classList.toggle("hidden", showScope || seasonScope || versionScope || organizeScope);
    $("#match-title-override").value = override.title || "";
    for (const id of ["match-id-search", "match-query-search", "match-identity-fields"]) {
      $("#" + id).classList.toggle("hidden", organizeScope);
    }
    const manualBox = $("#match-manual-fields");
    manualBox.classList.remove("hidden");
    $("#match-manual-title").textContent = organizeScope ? "整理必要字段" : "手动补全必要字段";
    $("#match-manual-hint").textContent = organizeScope
      ? "保持当前 TMDB 匹配；仅应用本次修改的字段"
      : (showScope || seasonScope || versionScope)
        ? "只有你改动过的字段才会覆盖到范围内所有文件；未改动的字段各文件保留原值（标注「混合」的字段各文件本就不一致）"
        : "留空使用自动识别";
    fillManualFields(override.manual || {}, item, state.matchGroupPaths || [path]);
    $("#match-results").innerHTML = "";
    $("#match-results").classList.toggle("hidden", organizeScope);
    const selected = $("#match-selected");
    selected.classList.toggle("hidden", !organizeScope);
    selected.innerHTML = organizeScope
      ? `当前匹配：<strong>${esc(override.title || match.title || release.title || "未匹配")}</strong>（${match.year || override.year || release.year || "年份未知"}${match.tmdb_id || override.tmdb_id ? ` · TMDB ${match.tmdb_id || override.tmdb_id}` : ""}，仅修改整理字段）`
      : "";
    $("#btn-match-clear").classList.toggle("hidden", organizeScope);
    $("#btn-match-save").textContent = organizeScope ? "生成整理预览" : "保存并整理";
    $("#match-modal").showModal();
    if (!state.matchDirtyBound) {
      state.matchDirtyBound = true;
      $("#match-manual-fields").addEventListener("change", updateMatchDirtySummary);
      $("#match-manual-fields").addEventListener("input", updateMatchDirtySummary);
    }
    if (organizeScope) return;
    if (state.status && state.status.settings.tmdb_configured) searchMatch();
    else $("#match-results").innerHTML = `<div class="hint">未配置 TMDB Token，可以在设置里填写，或直接手动覆盖标题与季集。</div>`;
  }

  async function searchMatch() {
    const query = $("#match-query").value.trim();
    if (!query) return;
    const type = $("#match-type").value;
    const year = $("#match-year").value;
    const url = `/api/tmdb/search?q=${encodeURIComponent(query)}&type=${type}${year ? "&year=" + year : ""}`;
    const box = $("#match-results");
    box.innerHTML = `<div class="hint">搜索中…</div>`;
    try {
      const results = await api(url);
      if (!results.length) {
        box.innerHTML = `<div class="hint">没有结果。可以换一个片名、去掉年份，或切换电影/电视剧再试。</div>`;
        return;
      }
      box.innerHTML = results.map((item) => `
        <div class="match-result" data-tmdb="${item.tmdb_id}" data-type="${esc(item.media_type)}">
          ${item.poster_url ? `<img loading="lazy" src="${esc(posterSrc(item.poster_url, "w92"))}" alt="">` : `<div class="tmdb-poster"></div>`}
          <div style="min-width:0">
            <div class="mt">${esc(item.title)} <span class="muted">${item.year || ""}</span></div>
            <div class="my">${esc(item.original_title || "")} · ${item.media_type === "tv" ? "电视剧" : "电影"} · TMDB ${item.tmdb_id}</div>
            <div class="mo">${esc(item.overview || "")}</div>
          </div>
          <button class="btn tiny ghost" style="align-self:center">选它</button>
        </div>`).join("");
      box.querySelectorAll(".match-result").forEach((node) => {
        node.addEventListener("click", () => {
          const candidate = results.find((item) => String(item.tmdb_id) === node.dataset.tmdb);
          if (candidate) chooseMatch(candidate);
        });
      });
    } catch (error) {
      box.innerHTML = `<div class="errtxt">${esc(error.message)}</div>`;
    }
  }

  async function lookupMatchById() {
    const tmdbId = Number($("#match-tmdb-id").value);
    const type = $("#match-type").value;
    if (!Number.isInteger(tmdbId) || tmdbId <= 0) return toast("请输入有效的 TMDB ID", true);
    const box = $("#match-results");
    box.innerHTML = `<div class="hint">按 TMDB ID 查询中…</div>`;
    try {
      const item = await api(`/api/tmdb/lookup?tmdb_id=${tmdbId}&media_type=${encodeURIComponent(type)}`);
      box.innerHTML = `<div class="match-result" data-tmdb="${item.tmdb_id}" data-type="${esc(item.media_type)}">
        ${item.poster_url ? `<img loading="lazy" src="${esc(posterSrc(item.poster_url, "w92"))}" alt="">` : `<div class="tmdb-poster"></div>`}
        <div style="min-width:0"><div class="mt">${esc(item.title)} <span class="muted">${item.year || ""}</span></div>
        <div class="my">${esc(item.original_title || "")} · ${item.media_type === "tv" ? "电视剧" : "电影"} · TMDB ${item.tmdb_id}</div>
        <div class="mo">${esc(item.overview || "")}</div></div>
        <button class="btn tiny ghost" style="align-self:center">确认</button></div>`;
      box.querySelector(".match-result").addEventListener("click", () => chooseMatch(item));
      chooseMatch(item);
    } catch (error) {
      box.innerHTML = `<div class="errtxt">${esc(error.message)}</div>`;
    }
  }

  function chooseMatch(candidate) {
    state.matchChoice = candidate;
    $$("#match-results .match-result").forEach((node) => node.classList.remove("selected"));
    const node = $(`#match-results .match-result[data-tmdb="${candidate.tmdb_id}"]`);
    if (node) node.classList.add("selected");
    const selected = $("#match-selected");
    selected.classList.remove("hidden");
    selected.innerHTML = `已选择：<strong>${esc(candidate.title)}</strong>（${candidate.media_type === "tv" ? "电视剧" : "电影"}，${candidate.year || "年份未知"}）`;
    if (candidate.media_type === "tv" && !$("#match-type").value) $("#match-type").value = "tv";
  }

  async function refreshProposed(row) {
    if (!row) return;
    const release = row.release || {};
    const match = row.match || {};
    const override = state.overrides.get(row.path) || {};
    try {
      const data = await api("/api/propose", {
        method: "POST",
        body: {
          path: row.path,
          media: row.media || {},
          release,
          mode: row.mode || "inplace",
          tmdb_id: override.tmdb_id || match.tmdb_id || null,
          media_type: override.media_type || match.media_type || release.media_type || "movie",
          title: override.title || match.title || null,
          year: override.year || match.year || release.year || null,
          season: override.season != null ? override.season : (release.season != null ? release.season : null),
          episode: override.episode != null ? override.episode : (release.episode != null ? release.episode : null),
          episode_title: match.episode_title || null,
          manual: override.manual || {},
        },
      });
      if (data.proposed) row.proposed = data.proposed;
    } catch (_) {
      // keep the previous name; the plan endpoint will validate again
    }
  }

  // A whole show can contain hundreds of files. Refresh names with a small
  // bounded pool instead of issuing every /api/propose request at once.
  async function refreshProposedBatch(targets) {
    const paths = Array.from(new Set(targets || []));
    let cursor = 0;
    const workers = Array.from({ length: Math.min(6, paths.length) }, async () => {
      while (cursor < paths.length) {
        const path = paths[cursor++];
        await refreshProposed(itemAt(path));
      }
    });
    await Promise.all(workers);
  }

  async function reprobePaths(paths) {
    const unique = Array.from(new Set(paths || []));
    if (!unique.length) return toast("没有需要重新探测的文件");
    if (state.reprobeBusy) return toast("正在重新探测，请稍候");
    state.reprobeBusy = true;
    state.reprobePaths = new Set(unique);
    let ok = 0;
    const failures = [];
    toast(`开始重新探测 ${unique.length} 个文件…`);
    renderItems();
    try {
      for (let index = 0; index < unique.length; index += 1) {
        const path = unique[index];
        const row = itemAt(path);
        if (!row) {
          failures.push({ name: basename(path), error: "文件已不在当前结果中" });
          continue;
        }
        row.autoStatus = "probing";
        renderItems();
        try {
          // The remote probe can take tens of seconds (ffprobe timeout retries);
          // keep the row in "探测中" until the request actually finishes.
          const data = await api("/api/probe", { method: "POST", body: { path, refresh: true } });
          row.media = data.media || {};
          row.release = data.release || row.release;
          row.error = "";
          row.autoStatus = row.match ? "recognized" : "review";
          await refreshProposed(row);
          // 重新探测成功后清除该文件的补全提示（item_issues）。
          if (state.itemIssues) delete state.itemIssues[path];
          ok += 1;
          toast(`重新探测 ${index + 1}/${unique.length}：${row.name}`);
        } catch (error) {
          row.autoStatus = row.match ? "recognized" : "review";
          failures.push({ name: row.name, error: error.message || "未知错误" });
          toast(`重新探测 ${index + 1}/${unique.length} 失败：${error.message || "未知错误"}`, true);
        }
        renderItems();
      }
    } finally {
      state.reprobeBusy = false;
      state.reprobePaths.clear();
    }
    // 不在这里清理 state.autoStates：整个删表会连带其他媒体库和
    // backendDirKey（剧集根目录）键全部丢失。残留条目由扫描终态的
    // reconcileAutoStates 统一对账。
    renderItems();
    if (failures.length) {
      const first = failures[0];
      const detail = String(first.error || "");
      toast(
        `重新探测完成：成功 ${ok}，失败 ${failures.length}。${first.name}：${detail.length > 120 ? detail.slice(0, 120) + "…" : detail}`,
        true,
      );
    } else {
      toast(`重新探测完成：${ok} 个文件`);
    }
  }

  async function queueConfirmedGroup(paths, defer = false) {
    const first = itemAt(paths[0]);
    if (!first) return "noop";
    const task = state.scanTasks.find((entry) =>
      entry.path === first.rootPath && ["queued", "running"].includes(entry.status));
    // 跨季合并组覆盖多个目录：按 dirname 拆分，每个目录单独提交一次队列请求。
    // 跨季合并组：入队/标记必须用后端组键（Season 合并到剧集根目录），
    // 否则本地 queued 键与后端 done 键并存，徽标卡在「已确认待整理」。
    const dirGroups = new Map();
    for (const path of paths) {
      const dir = backendDirKey(path);
      if (!dirGroups.has(dir)) dirGroups.set(dir, []);
      dirGroups.get(dir).push(path);
    }
    const items = paths.map((path) => {
      const row = itemAt(path) || {};
      const override = state.overrides.get(path) || {};
      const match = row.match || {};
      return {
        path,
        mode: row.mode || (task && task.mode) || "inplace",
        tmdb_id: override.tmdb_id || match.tmdb_id || null,
        media_type: override.media_type || match.media_type || (row.release && row.release.media_type) || "movie",
        season: override.season != null ? override.season : (row.release && row.release.season != null ? row.release.season : null),
        episode: override.episode != null ? override.episode : (row.release && row.release.episode != null ? row.release.episode : null),
        title: override.title || null,
        year: override.year || null,
        manual: override.manual || {},
      };
    });
    const targetRoot = (task && task.targetRoot) || state.scanTargets.get(first.rootPath) || "";

    const mark = (status) => {
      for (const [dir, dirPaths] of dirGroups) {
        state.autoStates[dir] = { status, total: dirPaths.length };
      }
      paths.forEach((path) => {
        const row = itemAt(path);
        if (row) row.autoStatus = status;
      });
      renderItems();
    };

    mark("queued");

    if (task && task.auto) {
      // 每个目录单独入队；任一目录失败视为整体失败，全部成功才返回 queued。
      let scanEnded = false;
      let queuedCount = 0;
      try {
        for (const [dir, dirPaths] of dirGroups) {
          const dirItems = items.filter((item) => backendDirKey(item.path) === dir);
          try {
            await api(`/api/jobs/${task.jobId}/queue`, { method: "POST", body: { items: dirItems, defer } });
            queuedCount += 1;
          } catch (error) {
            // The scan may have just finished; fall through to a direct group apply.
            if (/已在整理队列|已整理/.test(error.message || "")) {
              queuedCount += 1;
              continue;
            }
            if (/扫描任务已结束|已结束/.test(error.message || "")) {
              scanEnded = true;
              break;
            }
            throw error;
          }
        }
        if (!scanEnded) {
          mark("queued");
          toast(defer ? "已确认，等本组识别完成后整理" : "已确认，加入整理队列");
          return "queued";
        }
      } catch (error) {
        mark("error");
        toast(`加入整理队列失败（${basename(first.path)} 所在目录等 ${dirGroups.size - queuedCount} 个目录）：` + error.message, true);
        return "error";
      }
    }

    if (items.some((item) => item.mode === "organize") && !targetRoot) {
      mark("error");
      toast("目录整理需要先选择目标目录", true);
      return "error";
    }
    mark("organizing");
    const progressId = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`).replace(/[^a-zA-Z0-9]/g, "");
    let progressTimer = null;
    const stopProgress = () => {
      if (progressTimer) {
        clearInterval(progressTimer);
        progressTimer = null;
      }
    };
    const pollProgress = async () => {
      if (document.hidden) return;
      try {
        const p = await api(`/api/apply-progress/${progressId}`);
        if (p && p.status === "organizing") {
          for (const [dir, dirPaths] of dirGroups) {
            state.autoStates[dir] = {
              status: "organizing",
              done: p.done || 0,
              total: p.total || dirPaths.length,
              current: p.current || "",
            };
          }
          paths.forEach((path) => {
            const row = itemAt(path);
            if (row) row.autoStatus = "organizing";
          });
          renderItems();
        }
      } catch (_) {
        // The apply may finish/clean up before the poll; ignore.
      }
    };
    progressTimer = setInterval(pollProgress, 500);
    try {
      const data = await api("/api/groups/apply", {
        method: "POST",
        body: { items, target_root: targetRoot || null, progress_id: progressId },
      });
      stopProgress();
      if (!data.ok) {
        if (data.reason === "conflict") {
          mark("conflict");
          toast("目标位置已存在同名文件——请展开该组点「整理本组」，在预览中选择覆盖或保留");
          return "error";
        }
        mark(data.reason === "incomplete" ? "incomplete" : "error");
        toast(data.reason === "incomplete" ? "信息不完整，请补全必要字段" : "整理未执行", true);
        return "error";
      }
      mark("done");
      const renamed = new Set((data.result?.results || []).filter((r) => r.result === "renamed").map((r) => r.source));
      renamed.forEach((path) => {
        deleteOverride(path);
        state.appliedPaths.add(path);
        const row = itemAt(path);
        if (row) {
          row.organized = true;
          row.autoStatus = "done";
        }
      });
      for (const [dir, dirPaths] of dirGroups) {
        state.autoStates[dir] = { status: "done", total: dirPaths.length };
      }
      renderItems();
      updateSelection();
      toast("已确认并完成整理");
      return "queued";
    } catch (error) {
      stopProgress();
      mark("error");
      toast("整理失败：" + error.message, true);
      return "error";
    } finally {
      stopProgress();
    }
  }

  async function saveMatch() {
    const path = state.matchPath;
    if (!path) return;
    const editedTargets = state.matchGroupPaths ? [...state.matchGroupPaths] : [path];
    const item = itemAt(path);
    const season = $("#match-season").value;
    const episode = $("#match-episode").value;
    const titleOverride = $("#match-title-override").value.trim();
    const type = $("#match-type").value;
    const year = $("#match-year").value;
    const manualEdits = readManualFieldEdits();
    const deferGroup = state.matchScope !== "file";
    const scope = state.matchScope || (editedTargets.length > 1 ? "show" : "file");
    const immediateGroupKey = dirname(editedTargets[0]);
    state.matchGroupPaths = null;
    state.matchScope = "file";
    $("#match-modal").close();
    if (scope === "organize") {
      // 整理本组只合并技术字段改动，TMDB ID、标题、年份和季集保持原样。
      for (const target of editedTargets) {
        const existing = state.overrides.get(target) || {};
        setOverride(target, {
          ...existing,
          manual: mergeManualEdits(existing.manual, manualEdits),
        }, false);
      }
      persistOverrides();
      await refreshProposedBatch(editedTargets);
      const groupItems = editedTargets.map((target) => itemAt(target)).filter(Boolean);
      await previewGroupPlan(groupItems);
      return;
    }
    const preDirs = new Map();
    for (const target of editedTargets) {
      const dir = backendDirKey(target);
      preDirs.set(dir, (preDirs.get(dir) || 0) + 1);
    }
    for (const [dir, count] of preDirs) {
      state.autoStates[dir] = { status: "queued", total: count };
    }
    editedTargets.forEach((target) => {
      const row = itemAt(target);
      if (row) row.autoStatus = "queued";
    });
    renderItems();
    updateSelection();
    toast("已保存，正在更新匹配并加入整理队列…");
    let queueResult = "noop";
    if (state.matchChoice) {
      let candidate = state.matchChoice;
      if (candidate.tmdb_id) {
        try {
          candidate = await api(`/api/tmdb/lookup?tmdb_id=${candidate.tmdb_id}&media_type=${encodeURIComponent(candidate.media_type || type)}`);
          state.matchChoice = candidate;
        } catch (_) {
          // Keep the search result; the plan endpoint will enrich again.
        }
      }
      const targets = editedTargets;
      const seasonScope = scope === "season";
      const showScope = scope === "show";
      const versionScope = scope === "version";
      for (const target of targets) {
        const row = itemAt(target);
        const existing = state.overrides.get(target) || {};
        setOverride(target, {
          ...existing,
          tmdb_id: candidate.tmdb_id,
          media_type: candidate.media_type,
          source_title: (row && row.release && row.release.title) || existing.source_title || undefined,
          title: titleOverride || undefined,
          year: candidate.year || (year ? Number(year) : undefined),
          season: seasonScope
            ? (season === "" ? undefined : Number(season))
            : (showScope || versionScope ? existing.season : (season === "" ? undefined : Number(season))),
          episode: showScope || seasonScope || versionScope
            ? existing.episode
            : (episode === "" ? undefined : Number(episode)),
          manual: mergeManualEdits(existing.manual, manualEdits),
        }, false);
        if (row) {
          row.match = { ...candidate, title: titleOverride || candidate.title, score: 1 };
          row.match_error = "";
        }
      }
      persistOverrides();
      await refreshProposedBatch(targets);
    } else {
      const hasEdits = titleOverride || season !== "" || episode !== "" || year !== "" || Object.keys(manualEdits).length;
      const targets = editedTargets;
      const seasonScope = scope === "season";
      const showScope = scope === "show";
      const versionScope = scope === "version";
      if (hasEdits) {
        for (const target of targets) {
          const existing = state.overrides.get(target) || {};
          setOverride(target, {
            ...existing,
            media_type: type,
            title: titleOverride || undefined,
            year: year ? Number(year) : undefined,
            season: seasonScope
              ? (season === "" ? undefined : Number(season))
              : (showScope || versionScope ? existing.season : (season === "" ? undefined : Number(season))),
            episode: showScope || seasonScope || versionScope
              ? existing.episode
              : (episode === "" ? undefined : Number(episode)),
            manual: mergeManualEdits(existing.manual, manualEdits),
          }, false);
        }
        persistOverrides();
      } else if (scope !== "show" && scope !== "season") {
        targets.forEach((target) => deleteOverride(target));
      }
      // 整剧/整季无编辑时保留各文件已有 override（含版本子组补全）。
      await refreshProposedBatch(targets);
    }
    queueResult = await queueConfirmedGroup(editedTargets, deferGroup);
    renderItems();
    updateSelection();
    if (queueResult === "noop") toast("匹配已更新");
  }

  // ------------------------------------------------------------------ plan
  function planItemsFor(paths) {
    return paths.map((path) => {
      const item = itemAt(path) || {};
      const release = item.release || {};
      const match = item.match || {};
      const override = state.overrides.get(path) || {};
      return {
        path,
        mode: item.mode || "inplace",
        tmdb_id: override.tmdb_id || match.tmdb_id || undefined,
        media_type: override.media_type || match.media_type || release.media_type || "movie",
        season: override.season != null ? override.season : (release.season != null ? release.season : undefined),
        episode: override.episode != null ? override.episode : (release.episode != null ? release.episode : undefined),
        title: override.title || undefined,
        year: override.year || undefined,
        manual: override.manual || {},
      };
    });
  }

  function selectedGroups(paths) {
    const groups = new Map();
    for (const path of paths) {
      const item = itemAt(path);
      if (!item) continue;
      const match = item.match || {};
      const key = match.tmdb_id ? `tmdb:${match.tmdb_id}|${item.rootPath || ""}` : `dir:${dirname(item.path)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(path);
    }
    return Array.from(groups.values());
  }

  function groupTargetRoot(groupItems) {
    const first = groupItems[0] || {};
    return (first.rootPath && state.scanTargets.get(first.rootPath)) || "";
  }

  function combinePlans(entries) {
    if (entries.length === 1) return entries[0].plan;
    const summary = { ok: 0, same: 0, conflict: 0, files: 0, sidecars: 0, folders: 0 };
    for (const { plan } of entries) {
      const value = plan.summary || {};
      for (const key of Object.keys(summary)) summary[key] += Number(value[key] || 0);
    }
    const warnings = [...new Set(entries.flatMap(({ plan }) => plan.warnings || []))];
    const ops = entries.flatMap(({ plan }) => plan.ops || []);
    const modes = new Set(entries.map(({ plan }) => (plan.settings || {}).rename_mode).filter(Boolean));
    return {
      id: "multi",
      settings: { rename_mode: modes.size === 1 ? [...modes][0] : "mixed" },
      summary,
      warnings,
      ops,
    };
  }

  async function previewPlans(groups) {
    if (state.previewBusy) return;
    const prepared = groups
      .map((groupItems) => groupItems.filter((item) => item && !itemOrganized(item)))
      .filter((groupItems) => groupItems.length);
    if (!prepared.length) {
      toast("选中的分组都已整理，无需重复整理");
      return;
    }
    for (const groupItems of prepared) {
      if (groupItems.some((item) => (item.mode || "inplace") === "organize") && !groupTargetRoot(groupItems)) {
        const first = groupItems[0] || {};
        const root = (state.status && state.status.roots || []).find((entry) => entry.path === first.rootPath);
        toast(`请先为 ${root ? root.name : first.rootPath || "该媒体库"} 选择目标目录`, true);
        return;
      }
    }
    const allItems = prepared.flat();
    if (allItems.some((item) => requiredMissing(item).length)) {
      showFailureModal(allItems);
      return;
    }
    const allPaths = allItems.map((item) => item.path);
    // 合并而非替换：对某组点「整理本组」不应该丢掉用户在别处勾选的文件。
    for (const p of allPaths) state.selected.add(p);
    updateSelection();
    state.previewBusy = true;
    toast(`正在生成预览（${prepared.length} 组）…`);
    const entries = [];
    try {
      for (let index = 0; index < prepared.length; index += 1) {
        const groupItems = prepared[index];
        const paths = groupItems.map((item) => item.path);
        const targetRoot = groupTargetRoot(groupItems);
        if (prepared.length > 1) toast(`正在生成预览 ${index + 1}/${prepared.length}…`);
        const plan = await api("/api/plan", {
          method: "POST",
          body: { items: planItemsFor(paths), target_root: targetRoot || null },
        });
        entries.push({ plan, sources: paths, targetRoot });
      }
      state.planGroups = entries;
      state.planApplied = false;
      state.plan = combinePlans(entries);
      renderPlan(state.plan);
      $("#plan-modal").showModal();
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.previewBusy = false;
    }
  }

  async function previewGroupPlan(groupItems) {
    await previewPlans([groupItems]);
  }

  async function buildPlan() {
    const itemFor = (path) => itemAt(path) || {};
    const paths = Array.from(state.selected).filter((path) => {
      const row = itemFor(path);
      return row.path && !itemOrganized(row);
    });
    if (!paths.length) {
      toast("选中的分组都已整理，无需重复整理");
      return;
    }
    const groups = selectedGroups(paths)
      .map((groupPaths) => groupPaths.map((path) => itemFor(path)).filter((item) => item.path))
      .filter((groupItems) => groupItems.length);
    await previewPlans(groups);
  }

  function renderPlanRows(plan) {
    const summary = (plan && plan.summary) || {};
    const anyConflictResolved = Object.values(state.conflictPolicies)
      .some((value) => value === "overwrite" || value === "rename");
    const rows = (plan.ops || []).map((op) => {
      let statusClass = op.status === "ok" ? "done" : op.status === "conflict" ? "error" : "undone";
      let statusText = op.status;
      let reason = op.reason || "";
      const policy = state.conflictPolicies[op.source];
      if (op.status === "conflict" && op.kind === "file" && (policy === "overwrite" || policy === "rename")) {
        statusClass = "warn";
        statusText = policy === "overwrite" ? "覆盖目标" : "两者都保留";
        reason = policy === "overwrite"
          ? "执行时将覆盖已有目标文件（旧文件未备份，无法撤销恢复）"
          : "执行时两者都保留，目标自动加序号";
      }
      return `<tr data-op-source="${esc(op.source)}">
        <td>${esc(kindLabel(op.kind))}${op.mode ? `<div class="muted" style="font-size:10px">${op.mode === "organize" ? "目录整理" : "原地"}</div>` : ""}</td>
        <td class="src" title="${esc(op.source)}">${esc(basename(op.source))}</td>
        <td class="dst" title="${esc(op.target)}">${esc(basename(op.target))}<div class="muted" style="font-size:10px">${esc(dirname(op.target))}</div></td>
        <td><span class="status-pill ${statusClass}">${esc(resultLabel(statusText))}</span>${reason ? `<div class="errtxt" style="font-size:10px">${esc(reason)}</div>` : ""}</td>
      </tr>`;
    }).join("");
    $("#plan-body").innerHTML = rows || `<tr><td colspan="4"><div class="empty">没有可执行的操作。</div></td></tr>`;
    $("#btn-apply").disabled = !((summary.ok || 0) > 0 || anyConflictResolved);
  }

  function renderPlanConflicts(conflicts) {
    const wrap = $("#plan-conflicts");
    if (!wrap) return;
    if (!conflicts.length) {
      wrap.classList.add("hidden");
      wrap.innerHTML = "";
      return;
    }
    const policyOptions = (op, index) => conflictPolicies.map((policy) => `
      <label class="plan-conflict-policy">
        <input type="radio" name="conflict-${index}" value="${policy}" data-source="${esc(op.source)}" ${policy === "skip" ? "checked" : ""}>
        <span>${esc(conflictPolicyLabel(policy))}</span>
      </label>`).join("");
    wrap.classList.remove("hidden");
    wrap.innerHTML = `
      <div class="plan-conflicts-head">
        <div class="plan-conflicts-title">冲突文件（${conflicts.length} 个）</div>
        <div class="plan-conflicts-setall">
          <span>全部设为</span>
          ${conflictPolicies.map((policy) => `<button type="button" class="btn ghost" data-set-all="${policy}">${esc(conflictPolicyLabel(policy))}</button>`).join("")}
        </div>
      </div>
      <div class="plan-conflicts-hint hint">以下文件的目标位置已存在同名文件，请逐条选择处理方式。</div>
      <div class="warnbox plan-conflicts-warn">选择「覆盖目标」会直接替换已有文件，且无法通过历史撤销恢复。</div>
      <div class="plan-conflicts-list">
        ${conflicts.map((op, index) => `
          <div class="plan-conflict-row" data-op-source="${esc(op.source)}">
            <div class="plan-conflict-file" title="${esc(op.source)}">
              <div class="plan-conflict-name">${esc(basename(op.source))}</div>
              <div class="plan-conflict-target">${esc(dirname(op.target))}</div>
            </div>
            <div class="plan-conflict-policies">${policyOptions(op, index)}</div>
          </div>`).join("")}
      </div>`;
  }

  function renderPlan(plan) {
    const summary = plan.summary || {};
    const planMode = plan.settings && plan.settings.rename_mode;
    const mode = planMode === "mixed" ? "混合模式" : planMode === "organize" ? "目录整理" : "原地重命名";
    const organizeMode = planMode === "organize" || planMode === "mixed";
    const planTitle = $("#plan-title");
    if (planTitle) planTitle.textContent = organizeMode ? "整理预览" : "改名预览";
    const confirmLabel = $("#plan-confirm-label");
    if (confirmLabel) confirmLabel.textContent = organizeMode ? "我已确认以上整理 / 迁移操作" : "我已确认，只改名称、不移动文件";
    $("#btn-apply").textContent = organizeMode ? "执行整理" : "执行改名";
    $("#plan-chips").innerHTML = `
      <span class="chip">${esc(mode)}</span>
      <span class="chip ok">可改<strong>${summary.ok || 0}</strong></span>
      ${summary.same ? `<span class="chip">无需改<strong>${summary.same}</strong></span>` : ""}
      ${summary.conflict ? `<span class="chip warn">冲突<strong>${summary.conflict}</strong></span>` : ""}
      ${summary.files ? `<span class="chip">文件<strong>${summary.files}</strong></span>` : ""}
      ${summary.sidecars ? `<span class="chip">附属<strong>${summary.sidecars}</strong></span>` : ""}
      ${summary.folders ? `<span class="chip">文件夹<strong>${summary.folders}</strong></span>` : ""}`;
    $("#plan-warnings").innerHTML = (plan.warnings || []).length
      ? `<div class="warnbox">${plan.warnings.slice(0, 8).map(esc).join("<br>")}${plan.warnings.length > 8 ? "<br>…" : ""}</div>`
      : "";
    state.conflictPolicies = {};
    const conflicts = (plan.ops || []).filter((op) => op.status === "conflict" && op.kind === "file");
    renderPlanConflicts(conflicts);
    renderPlanRows(plan);
    state.planPreviewed = true;
    state.planApplied = false;
    $("#plan-confirm").checked = false;
    $("#plan-confirm").disabled = false;
    $("#btn-dry-run").disabled = false;
    $("#apply-results").innerHTML = `<div class="hint">核对当前名称 → 新名称；勾选确认后可直接执行。需要再次核对可点「预览（不改盘）」。</div>`;
  }

  async function runApply(dryRun) {
    if (!state.plan || state.planApplied) return;
    if (!dryRun && !$("#plan-confirm").checked) {
      toast("请先勾选确认项", true);
      return;
    }
    const entries = state.planGroups && state.planGroups.length
      ? state.planGroups
      : [{ plan: state.plan, sources: Array.from(state.selected), targetRoot: null }];
    if (!entries.length) return;
    const buttons = [$("#btn-dry-run"), $("#btn-apply")];
    buttons.forEach((button) => { button.disabled = true; });
    const original = $("#btn-apply").textContent;
    $("#btn-apply").textContent = dryRun ? "预览中…" : "执行中…";
    const totals = {
      summary: { renamed: 0, would_rename: 0, error: 0, conflict: 0, same: 0 },
      results: [],
      cleaned_dirs: [],
    };
    let lastError = "";
    try {
      for (const entry of entries) {
        const plan = entry.plan;
        const sources = entry.sources && entry.sources.length
          ? entry.sources
          : (plan.ops || []).filter((op) => op.status === "ok").map((op) => op.source);
        try {
          const result = await api("/api/apply", {
            method: "POST",
            body: {
              plan_id: plan.id,
              sources,
              dry_run: dryRun,
              confirm: !dryRun,
              conflict_policies: Object.keys(state.conflictPolicies).length
                ? state.conflictPolicies
                : undefined,
            },
          });
          const summary = result.summary || {};
          for (const key of Object.keys(totals.summary)) {
            totals.summary[key] += Number(summary[key] || 0);
          }
          totals.results.push(...(result.results || []));
          totals.cleaned_dirs.push(...(result.cleaned_dirs || []));
          if (!dryRun && summary.renamed > 0) {
            const renamed = new Set(
              (result.results || [])
                .filter((row) => row.result === "renamed")
                .map((row) => row.source)
            );
            renamed.forEach((path) => {
              deleteOverride(path);
              state.appliedPaths.add(path);
              const row = itemAt(path);
              if (row) {
                row.organized = true;
                row.autoStatus = "done";
              }
            });
            // 跨季组覆盖多个目录：按目录分别标记整理结果，聚合状态才准确。
            const dirs = new Set(sources.map((path) => dirname(path)).filter(Boolean));
            for (const dir of dirs) {
              const dirSources = sources.filter((path) => dirname(path) === dir);
              state.autoStates[dir] = {
                status: dirSources.every((path) => renamed.has(path)) ? "done" : "incomplete",
                total: dirSources.length,
              };
            }
          }
        } catch (error) {
          lastError = error.message || "";
          totals.summary.error += 1;
          totals.results.push({ result: "error", source: sources[0] || "", target: "", error: lastError });
        }
      }
      renderApply(totals, dryRun);
      if (dryRun) {
        toast("预览完成，没有修改云盘");
      } else {
        state.planApplied = true;
        state.selected.clear();
        if (totals.summary.renamed > 0) {
          toast(`已整理完成：改名 ${totals.summary.renamed} 项`);
        } else if (lastError) {
          toast(`整理失败：${lastError}`, true);
        } else {
          toast("整理完成");
        }
        loadStatus().catch(() => {});
        renderItems();
        updateSelection();
      }
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
      $("#btn-apply").textContent = original;
      $("#btn-dry-run").disabled = state.planApplied;
      $("#btn-apply").disabled = state.planApplied
        || !((state.plan && state.plan.summary && state.plan.summary.ok) > 0);
    }
  }

  function renderApply(result, dryRun) {
    const summary = result.summary || {};
    $("#apply-results").innerHTML = `
      <div class="apply-summary">
        <span class="chip ${dryRun ? "" : "ok"}">${dryRun ? "预览" : "执行"}完成</span>
        ${summary.renamed ? `<span class="chip ok">已改名<strong>${summary.renamed}</strong></span>` : ""}
        ${summary.would_rename ? `<span class="chip ok">将改名<strong>${summary.would_rename}</strong></span>` : ""}
        ${summary.conflict ? `<span class="chip warn">冲突<strong>${summary.conflict}</strong></span>` : ""}
        ${summary.error ? `<span class="chip warn">失败<strong>${summary.error}</strong></span>` : ""}
        ${summary.same ? `<span class="chip">无需改<strong>${summary.same}</strong></span>` : ""}
        ${(result.cleaned_dirs || []).length ? `<span class="chip">清理空目录<strong>${result.cleaned_dirs.length}</strong></span>` : ""}
      </div>
      <div class="result-list">${(result.results || []).map((row) => `
        <div class="result-item"><div class="st ${esc(row.result)}${row.result === "renamed" && row.error ? " warn" : ""}">${esc(resultLabel(row.result))}</div>
        <div>${esc(basename(row.target))}${row.error ? `<div class="${row.result === "renamed" ? "warntxt" : "errtxt"}">${esc(row.error)}</div>` : ""}</div></div>`).join("") || `<div class="empty">没有结果</div>`}</div>
      ${dryRun ? `<div class="hint" style="margin-top:10px">这是预览，没有对云盘做任何修改。核对无误后勾选下方确认项，再点「执行」即可。</div>` : ""}`;
  }

  // ------------------------------------------------------------------ media
  async function openMedia(path) {
    const item = itemAt(path);
    const modal = $("#media-modal");
    $("#media-title").textContent = basename(path);
    $("#media-body").innerHTML = `<div class="empty">正在读取媒体信息…</div>`;
    state.mediaLogText = `[media] ${path}\n[media] 读取媒体信息…`;
    modal.showModal();
    try {
      let media = item && item.media;
      let release = item && item.release;
      if (!media) {
        state.mediaLogText += "\n[media] 调用 CD2/ffprobe 探测…";
        const data = await api("/api/probe", { method: "POST", body: { path } });
        media = data.media;
        release = data.release;
        if (item) item.error = "";
        state.mediaCache.set(path, media);
      } else {
        state.mediaLogText += "\n[media] 使用扫描阶段缓存的媒体信息";
      }
      const engineText = media.probe_engines ? `ffprobe ${media.probe_engines.ffprobe || "?"} · MediaInfo ${media.probe_engines.mediainfo || "?"}` : "";
      state.mediaLogText += `\n[media] 完成 · ${media.container || "?"} · ${media.video?.resolution || "?"} · HDR ${media.video?.hdr?.display || "SDR"}`;
      if (engineText) state.mediaLogText += `\n[media] ${engineText}`;
      if (media.warnings?.length) state.mediaLogText += `\n[media] 警告：${media.warnings.join("；")}`;
      $("#media-body").innerHTML = mediaHtml(media, release, path, item && item.match, item && item.error);
    } catch (error) {
      $("#media-body").innerHTML = `<div class="errtxt">${esc((item && item.error) || error.message)}</div>`;
    }
  }

  function posterSrc(url, size = "") {
    const prefix = "https://image.tmdb.org/t/p/";
    if (!url || !url.startsWith(prefix)) return url;
    const rest = url.slice(prefix.length);
    const slash = rest.indexOf("/");
    if (slash < 0) return url;
    const path = rest.slice(slash);
    return `/api/tmdb/image?size=${encodeURIComponent(size || rest.slice(0, slash))}&path=${encodeURIComponent(path)}`;
  }

  function fpsTag(value) {
    const fps = Number(value);
    if (!Number.isFinite(fps) || fps <= 0) return "";
    const common = [24, 25, 30, 48, 50, 60, 100, 120];
    const nearest = common.reduce((best, candidate) =>
      Math.abs(candidate - fps) < Math.abs(best - fps) ? candidate : best, common[0]);
    const tolerance = 0.08 + fps * 0.002;
    return `${Math.abs(nearest - fps) <= tolerance ? nearest : Math.round(fps)}fps`;
  }

  function sourceLabel(release) {
    if (!release) return "";
    if (release.remux && (release.source === "BluRay" || !release.source)) return "BluRay Remux";
    return release.source || "";
  }

  // Keep this fingerprint aligned with naming.version_signature(). The backend
  // uses filename-parsed hints (not probe results or manual overrides) when it
  // creates per-version season folders, so the UI must nest files the same way.
  function versionKey(item) {
    const release = (item && item.release) || {};
    return [
      release.source || "",
      release.resolution_hint || "",
      release.video_codec_hint || "",
      (release.hdr_hints || []).join(","),
      release.fps_hint || "",
    ].join("|");
  }

  function versionGroups(items) {
    const versions = new Map();
    for (const item of items || []) {
      const key = versionKey(item);
      if (!versions.has(key)) versions.set(key, []);
      versions.get(key).push(item);
    }
    return versions;
  }

  function versionSummary(group) {
    const seasons = new Map();
    for (const item of group || []) {
      const season = effectiveSeason(item);
      if (!seasons.has(season)) seasons.set(season, new Set());
      seasons.get(season).add(versionKey(item));
    }
    return new Map(Array.from(seasons.entries(), ([season, keys]) => [season, keys.size]));
  }

  function seasonVersionItems(group, season, vkey = null) {
    return (group || []).filter((item) =>
      effectiveSeason(item) === season && (vkey == null || versionKey(item) === vkey));
  }

  // 片源徽标/展示的有效值：手动选择 > 文件名解析 > 新文件名（已整理条目
  // 的 override 会被清除，但手动片源已写进新文件名）。
  const SOURCE_TOKENS = ["BluRay Remux", "WEB-DL", "WEBRip", "BluRay", "HDTV", "HDRip", "DVDRip", "Remux"];
  function effectiveSource(item) {
    if (!item) return "";
    const manual = (state.overrides.get(item.path) || {}).manual || {};
    if (manual.source) return manual.source;
    const rel = sourceLabel(item.release || {});
    if (rel) return rel;
    const name = String(item.proposed || "");
    for (const token of SOURCE_TOKENS) {
      if (name.includes(token)) return token;
    }
    return "";
  }

  function mediaHtml(media, release, path, match = null, itemError = "") {
    const mediaMissing = !media;
    const missingFields = requiredMissing({ path, media: media || {}, release: release || {}, match: match || {} });
    media = media || {};
    const video = media.video || {};
    const hdr = video.hdr || {};
    const dv = hdr.dolby_vision || {};
    const best = (media.audios || [])[media.best_audio_index];
    const hasVividTrack = (media.audios || []).some((audio) => audio.audio_vivid);
    const rawMedia = { ...media, release: release || null, source: sourceLabel(release), remux: !!(release && release.remux) };
    delete rawMedia.subtitles;
    const rowForPath = itemAt(path);
    const mediaSrc = rowForPath ? effectiveSource(rowForPath) : sourceLabel(release);
    const badges = [];
    if (video.resolution) badges.push(`<span class="badge res">${esc(video.resolution)}</span>`);
    if (video.codec_short || video.codec) badges.push(`<span class="badge codec">${esc(video.codec_short || video.codec)}</span>`);
    if (mediaSrc) badges.push(`<span class="badge src" title="片源，仅展示">${esc(mediaSrc)}</span>`);
    if (hdr.display) badges.push(`<span class="badge ${dv.profile ? "dv" : "hdr"}">${esc(hdr.display)}</span>`);
    if (best && best.label) badges.push(`<span class="badge audio">${esc(shortAudioLabel(best.label))}</span>`);
    if (media.audio_vivid && !hasVividTrack) badges.push(`<span class="badge audio">Audio Vivid</span>`);
    if (media.container) badges.push(`<span class="badge">${esc(media.container)}</span>`);
    if (missingFields.length) badges.push(`<span class="badge err" title="${esc(missingFields.join("、"))}">缺 ${esc(missingFields.join("/"))}</span>`);
    if (release && release.group) badges.push(`<span class="badge src">${esc(release.group)}</span>`);

    const errorSection = itemError ? `<div class="media-section error-detail">
      <h3>探测异常原因</h3>
      <div class="errtxt">${esc(itemError)}</div>
    </div>` : "";
    const tmdbSection = match ? `<div class="media-section tmdb-detail">
      <h3>TMDB 接口信息</h3>
      <div class="tmdb-detail-grid">
        ${match.poster_url ? `<img loading="lazy" src="${esc(posterSrc(match.poster_url, "w154"))}" onerror="this.onerror=null;this.src='${esc(match.poster_url)}'" alt="">` : `<div class="tmdb-poster"></div>`}
        <div>
          <div class="tmdb-detail-title">${esc(match.title || "")} <span class="muted">${match.year || ""}</span></div>
          <div class="tmdb-detail-meta">${esc(match.media_type === "tv" ? "电视剧" : "电影")} · TMDB ${match.tmdb_id || "—"} · 匹配度 ${missingFields.length ? "字段缺失" : `${Math.round((match.score || 0) * 100)}%`}</div>
          ${(match.platforms || []).length ? `<div class="tmdb-detail-meta">播放平台：${esc(match.platforms.join(" / "))}</div>` : ""}
          <div class="tmdb-detail-meta">${esc(match.original_title || "")}</div>
          <div class="badge-row">${(match.genres || []).map((g) => `<span class="badge">${esc(g)}</span>`).join("")}${(match.origin_country || []).map((c) => `<span class="badge">${esc(c)}</span>`).join("")}</div>
          <p class="tmdb-overview">${esc(match.overview || "暂无简介")}</p>
          <a class="hint" href="https://www.themoviedb.org/${match.media_type === "tv" ? "tv" : "movie"}/${match.tmdb_id}" target="_blank" rel="noopener">打开 TMDB 页面</a>
          <details><summary>TMDB JSON</summary><pre class="json">${esc(JSON.stringify(match, null, 2))}</pre></details>
        </div>
      </div>
    </div>` : `<div class="media-section"><h3>TMDB 接口信息</h3><div class="empty">未匹配 TMDB</div></div>`;
    const hdrDetails = [];
    if (dv.profile) hdrDetails.push(`Profile ${dv.profile}${dv.level ? " · Level " + dv.level : ""}`);
    if (dv.compatibility) hdrDetails.push(`兼容 ${dv.compatibility}`);
    if (dv.settings) hdrDetails.push(dv.settings);
    if (hdr.hdr_vivid) hdrDetails.push("HDR Vivid");
    if (hdr.hdr10_plus) hdrDetails.push("HDR10+");
    if (hdr.transfer) hdrDetails.push("transfer " + hdr.transfer);
    if (hdr.max_cll) hdrDetails.push(`MaxCLL ${hdr.max_cll}`);
    const seasonEpisode = (release && release.season != null && release.episode != null)
      ? `S${String(release.season).padStart(2, "0")}E${String(release.episode).padStart(2, "0")}`
      : "—";
    const platforms = (match && match.platforms) || [];
    const platform = platforms.length ? platforms[0] : "—";
    const missingSet = new Set(missingFields);
    const grid = [
      ["标题", match && match.title ? match.title : "—", match && match.year ? String(match.year) : "TMDB"],
      ["年份", match && match.year ? String(match.year) : "—", "TMDB"],
      ["季集", seasonEpisode, "文件名解析"],
      ["平台 / webSource", platform, platforms.length > 1 ? platforms.join(" / ") : "TMDB networks"],
      ["片源", mediaSrc || "—", ((rowForPath && ((state.overrides.get(path) || {}).manual || {}).source) ? "手动选择" : "文件名解析")],
      ["分辨率", video.resolution || "—", `${video.width || "?"} × ${video.height || "?"}`],
      ["视频编码", video.codec_short || video.codec || "—", `${video.codec || ""} · ${video.profile || ""}`.trim()],
      ["HDR", hdr.display || "SDR", hdrDetails.join(" · ") || hdr.label || "SDR"],
      ["色深", video.bit_depth ? video.bit_depth + "bit" : "—", "bit_depth_tag"],
      ["帧率", fpsTag(video.fps_text || video.fps) || "—", video.fps_text ? video.fps_text + " fps 原始值" : ""],
      ["音频", best && best.label ? best.label : "—", best ? (best.codec_display || best.codec || "") : ""],
      ["容器 / 大小", media.container || "—", fmtSize(media.size)],
    ].map(([k, v, s]) => {
      const missing = k === "标题" ? missingSet.has("TMDB 标题")
        : k === "年份" ? missingSet.has("TMDB 年份")
        : k === "季集" ? (missingSet.has("季") || missingSet.has("集"))
        : missingSet.has(k);
      return `<div class="kv${missing ? " missing" : ""}"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="s muted" style="font-size:10px">${esc(s)}</div></div>`;
    }).join("");

    const audioRows = (media.audios || []).map((audio, index) => {
      const flags = [];
      if (audio.atmos) flags.push(`<span class="badge dv">Atmos</span>`);
      if (audio.dtsx) flags.push(`<span class="badge dv">DTS:X</span>`);
      if (audio.audio_vivid) flags.push(`<span class="badge audio">Audio Vivid</span>`);
      if (audio.default) flags.push(`<span class="badge">默认</span>`);
      if (index === media.best_audio_index) flags.push(`<span class="badge res">首选</span>`);
      return `<tr>
        <td>${index + 1}</td>
        <td>${esc(audio.codec_display || audio.codec)}</td>
        <td>${esc(shortAudioLabel(audio.label))}</td>
        <td>${esc(audio.channel_layout || audio.channels || "")}</td>
        <td>${esc(langName(audio.language))}</td>
        <td>${fmtBitrate(audio.bitrate)}</td>
        <td>${audio.sample_rate ? (audio.sample_rate / 1000) + " kHz" : ""}</td>
        <td>${flags.join(" ")}</td>
        <td class="muted">${esc(audio.title || "")}</td>
      </tr>`;
    }).join("");

    const evidence = media.evidence ? Object.entries(media.evidence).map(([k, v]) => `<span class="badge">${esc(k)} ← ${esc(v)}</span>`).join(" ") : "";
    const warnings = (media.warnings || []).map((warning) => `<div class="warnbox">${esc(warning)}</div>`).join("");

    return `
      <div class="media-hero">
        <div>
          <div class="eyebrow">${esc(media.container || "MEDIA")} · ${esc(video.codec || "")}</div>
          <h2>${esc(basename(path || media.path))}</h2>
          <div class="path">${esc(path || media.path)}</div>
          <div class="badge-row" style="margin-top:10px">${badges.join("")}</div>
        </div>
      </div>
      ${warnings}
      <div class="media-grid naming-grid">${grid}</div>
      ${tmdbSection}
      ${mediaMissing ? `<div class="errtxt">没有 ffprobe / MediaInfo 媒体信息</div>` : ""}
      <div class="media-section"><h3>视频</h3>
        <table class="mini-table"><tbody>
          <tr><th>编码</th><td>${esc(video.codec)} ${esc(video.codec_short)} · ${esc(video.profile || "")} ${esc(video.level ? "L" + video.level : "")}</td>
              <th>色彩</th><td>${esc(video.color_primaries || "—")} / ${esc(video.color_transfer || "—")} / ${esc(video.color_space || "—")}</td></tr>
          <tr><th>扫描</th><td>${esc(video.scan_type || "—")}</td><th>位深</th><td>${video.bit_depth ? video.bit_depth + " bit" : "—"}</td></tr>
        </tbody></table>
      </div>
      <div class="media-section"><h3>音轨 ${media.audios && media.audios.length ? "(" + media.audios.length + ")" : ""}</h3>
        <div class="table-wrap"><table class="mini-table"><thead><tr><th>#</th><th>格式</th><th>标识</th><th>声道</th><th>语言</th><th>码率</th><th>采样</th><th>特性</th><th>标题</th></tr></thead>
        <tbody>${audioRows || `<tr><td colspan="9"><div class="empty">没有音轨信息${media.audio_vivid ? "，但容器签名检测到 Audio Vivid" : ""}</div></td></tr>`}</tbody></table></div>
      </div>
      ${media.audio_vivid ? `<div class="media-section"><h3>Audio Vivid</h3><div class="badge-row"><span class="badge audio">Audio Vivid</span><span class="badge">AVS3-P3 / av3a</span>${(media.audio_vivid_evidence || []).map((item) => `<span class="badge">${esc(item)}</span>`).join("")}</div><p class="hint">来自容器签名 / 轨道元数据，只识别，不解码、不转码。</p></div>` : ""}
      ${evidence ? `<div class="media-section"><h3>判定来源</h3><div class="badge-row">${evidence}</div></div>` : ""}
      <div class="media-section"><h3>ffprobe / MediaInfo 原始信息</h3>
        <details><summary>媒体 JSON</summary><pre class="json">${esc(JSON.stringify(rawMedia, null, 2))}</pre></details>
      </div>`;
  }

  async function previewDirectory() {
    const path = $("#probe-path").value.trim();
    const mode = $("#preview-mode").value;
    const targetRoot = $("#preview-target").value.trim();
    if (!path) return toast("先选择或填写一个目录", true);
    if (mode === "organize" && !targetRoot) return toast("目录整理模式需要先选择目标目录", true);
    const button = $("#btn-preview-dir");
    setBusy(button, true, "扫描中…");
    const cancelButton = $("#btn-preview-cancel");
    cancelButton.classList.remove("hidden");
    state.previewCancelRequested = false;
    state.previewJobId = null;
    $("#directory-preview").innerHTML = "";
    state.previewLogText = `[preview] ${path}\n[preview] 创建扫描任务…`;
    $("#preview-state").textContent = "创建扫描任务…";
    try {
      const created = await api("/api/scan", {
        method: "POST",
        body: { root: path, fast: false, mode },
      });
      const jobId = created.job_id;
      state.previewJobId = jobId;
      let job = null;
      for (let attempt = 0; attempt < 3600; attempt += 1) {
        if (state.previewCancelRequested) {
          await api(`/api/jobs/${jobId}/cancel`, { method: "POST", body: {} }).catch(() => null);
          throw new Error("已取消预览");
        }
        job = await api(`/api/jobs/${jobId}`);
        const total = job.total || 0;
        $("#preview-state").textContent = `${job.message || "扫描中"} ${total ? `${job.done}/${total}` : ""}`;
        const latest = (job.logs || []).slice(-4).join("\n");
        if (latest) state.previewLogText = `[preview] ${path}\n${latest}`;
        if (["done", "error", "cancelled"].includes(job.status)) break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      if (!job || job.status !== "done") throw new Error(job?.error || "扫描失败或取消");
      const payload = await api(`/api/jobs/${jobId}/result`);
      const result = payload.result || {};
      const items = result.items || [];
      if (!items.length) throw new Error("目录中没有可预览的视频文件");
      const requests = items.map((item) => {
        const match = item.match || {};
        return {
          path: item.path,
          mode,
          tmdb_id: match.tmdb_id || null,
          media_type: match.media_type || (item.release && item.release.media_type) || null,
          season: item.release?.season ?? null,
          episode: item.release?.episode ?? null,
          title: match.title || null,
          year: match.year || null,
          episode_title: match.episode_title || null,
        };
      });
      const plan = await api("/api/plan", {
        method: "POST",
        body: { items: requests, target_root: mode === "organize" ? targetRoot : null },
      });
      const ops = (plan.ops || []).filter((op) => op.kind === "file");
      const bySource = new Map(ops.map((op) => [op.source, op]));
      state.previewData = items.map((item) => {
        const op = bySource.get(item.path);
        return { item, op };
      });
      state.previewPage = 0;
      state.previewSort = "mtime_desc";
      state.previewWarnings = plan.warnings || [];
      state.previewMode = mode;
      state.previewTarget = targetRoot;
      renderPreview();
      $("#preview-state").textContent = "预览完成";
      state.previewLogText += `\n[preview] 最终路径预览完成${plan.warnings?.length ? ` · 警告 ${plan.warnings.length} 条` : ""}`;
    } catch (error) {
      if (state.previewCancelRequested) {
        $("#preview-state").textContent = "预览已取消";
        toast("已取消目录预览，扫描任务已中断");
      } else {
        $("#preview-state").textContent = error.message;
        toast(error.message, true);
      }
    } finally {
      setBusy(button, false);
      state.previewCancelRequested = false;
      state.previewJobId = null;
      $("#btn-preview-cancel").classList.add("hidden");
    }
  }

  function renderPreview() {
    const data = state.previewData || [];
    if (!data.length) {
      $("#directory-preview").innerHTML = "";
      return;
    }
    const sort = state.previewSort || "mtime_desc";
    const sorted = [...data].sort((a, b) => {
      if (sort === "mtime_asc") return Number(a.item.mtime || 0) - Number(b.item.mtime || 0) || a.item.name.localeCompare(b.item.name, "zh");
      if (sort === "name") return a.item.name.localeCompare(b.item.name, "zh");
      return Number(b.item.mtime || 0) - Number(a.item.mtime || 0) || a.item.name.localeCompare(b.item.name, "zh");
    });
    const pageSize = 20;
    const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize));
    const page = Math.max(0, Math.min(state.previewPage || 0, totalPages - 1));
    state.previewPage = page;
    const rows = sorted.slice(page * pageSize, (page + 1) * pageSize).map(({ item, op }) => {
      const name = op ? basename(op.target) : item.name;
      const target = op ? op.target : "未生成（缺少 TMDB 匹配）";
      const status = op ? (op.status === "ok" ? "可执行" : op.status) : "跳过";
      const when = item.seen_at ? fmtDate(item.seen_at) : "—";
      return `<tr><td>${esc(item.name)}</td><td>${esc(name)}</td><td class="src" title="${esc(target)}">${esc(target)}</td><td>${esc(when)}</td><td><span class="status-pill ${op && op.status === "ok" ? "done" : "warn"}">${esc(status)}</span></td></tr>`;
    }).join("");
    const pager = totalPages > 1 ? `<div class="pager">
      <button class="btn tiny ghost" data-preview-page="-1" ${page === 0 ? "disabled" : ""}>上一页</button>
      <span>第 ${page + 1} / ${totalPages} 页</span>
      <button class="btn tiny ghost" data-preview-page="1" ${page >= totalPages - 1 ? "disabled" : ""}>下一页</button>
    </div>` : "";
    $("#directory-preview").innerHTML = `
      <div class="card">
        <div class="card-head">
          <div><h3>最终路径预览</h3><p>${data.length} 个文件 · ${state.previewMode === "organize" ? "目录整理" : "原地重命名"} · 不会执行改名</p></div>
          <select id="preview-sort" class="input short">
            <option value="mtime_desc" ${sort === "mtime_desc" ? "selected" : ""}>时间倒序</option>
            <option value="mtime_asc" ${sort === "mtime_asc" ? "selected" : ""}>时间正序</option>
            <option value="name" ${sort === "name" ? "selected" : ""}>名称</option>
          </select>
        </div>
        <div class="table-wrap"><table class="items-table">
          <thead><tr><th>源文件</th><th>最终文件名</th><th>最终完整路径</th><th>识别时间</th><th>状态</th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>
        ${pager}
        ${state.previewWarnings?.length ? `<details style="margin-top:10px"><summary>警告 ${state.previewWarnings.length} 条</summary><pre class="json">${esc(state.previewWarnings.join("\n"))}</pre></details>` : ""}
      </div>`;
  }

  async function probePath() {
    const path = $("#probe-path").value.trim();
    if (!path) return toast("先填写或选择文件路径", true);
    state.probeLogText = `[probe] ${path}\n[probe] 正在通过 CD2 下载 URL 探测…`;
    $("#probe-result").innerHTML = `<div class="empty">正在探测…</div>`;
    try {
      const data = await api("/api/probe", { method: "POST", body: { path } });
      state.mediaCache.set(path, data.media);
      const media = data.media;
      const hdr = media.video?.hdr?.display || "SDR";
      state.probeLogText += `\n[probe] 完成 · ${media.container || "?"} · ${media.video?.resolution || "?"} · HDR ${hdr}`;
      if (media.warnings?.length) state.probeLogText += `\n[probe] 警告：${media.warnings.join("；")}`;
      $("#probe-result").innerHTML = `<div class="card">${mediaHtml(media, data.release, path, null)}</div>`;
    } catch (error) {
      state.probeLogText += `\n[probe] 失败：${error.message}`;
      $("#probe-result").innerHTML = `<div class="card"><div class="errtxt">${esc(error.message)}</div></div>`;
    }
  }

  // ------------------------------------------------------------------ source path picker
  function cd2Root() {
    return (state.cd2Status && state.cd2Status.root) || "/cloud";
  }

  async function openPathPicker(mode, purpose = "roots") {
    state.pathPickerMode = mode;
    state.pathPickerPurpose = purpose;
    state.pathPickerSelected.clear();
    state.pathPickerFile = "";
    state.cd2Status = await api("/api/cd2/status");
    $("#path-picker-title").textContent = mode === "file" ? "选择媒体文件" : "选择扫描目录";
    $("#path-picker-hint").textContent = mode === "file"
      ? "从 CD2 网盘目录逐级浏览；选择视频文件后映射到本地挂载路径。"
      : "从 CD2 网盘目录逐级浏览；可勾选多个目录，选中后映射到本地挂载路径。";
    $("#btn-path-confirm").textContent = mode === "file" ? "使用此文件" : "添加所选目录";
    $("#btn-path-add-current").classList.toggle("hidden", mode === "file");
    await loadLocalPathDir(cd2Root(), true);
    $("#path-picker-modal").showModal();
  }

  async function loadLocalPathDir(path, fallback = false) {
    // 只更新显示，不提交 state.pathPickerPath：请求失败后
    // 「选择目标 / 添加当前目录」不会用到不可访问的路径。
    $("#path-picker-path").textContent = path;
    $("#path-picker-list").innerHTML = `<div class="hint">读取中…</div>`;
    try {
      const includeFiles = state.pathPickerMode === "file";
      const data = await api(`/api/cd2/browse?path=${encodeURIComponent(path)}&files=${includeFiles ? "1" : "0"}&refresh=1`);
      state.pathPickerPath = data.path;
      state.pathPickerParent = data.parent || "";
      $("#path-picker-path").textContent = data.path;
      const items = data.items || [];
      $("#path-picker-list").innerHTML = items.length ? items.map((item) => {
        if (item.is_dir) {
          if (state.pathPickerMode === "file") {
            return `<div class="path-pick-row"><button data-path-browse="${esc(item.path)}">📁 ${esc(item.name)}<div class="mf-path">${esc(item.path)}</div></button></div>`;
          }
          const checked = state.pathPickerSelected.has(item.path) ? "checked" : "";
          return `<div class="path-pick-row">
            <input type="checkbox" data-path-check="${esc(item.path)}" ${checked}>
            <button data-path-browse="${esc(item.path)}">📁 ${esc(item.name)}<div class="mf-path">${esc(item.path)}</div></button>
          </div>`;
        }
        const selected = state.pathPickerFile === item.path ? " selected" : "";
        return `<div class="path-pick-row file${selected}" data-path-file="${esc(item.path)}">
          🎬 ${esc(item.name)}<span class="size">${fmtSize(item.size)}</span>
        </div>`;
      }).join("") : `<div class="empty">这个目录没有可选项</div>`;
      bindPathRows();
    } catch (error) {
      const root = cd2Root();
      if (fallback && path !== root) {
        await loadLocalPathDir(root);
        return;
      }
      $("#path-picker-list").innerHTML = `<div class="errtxt">${esc(error.message)}</div>`;
      // 失败时标题回退到上一个成功路径，避免用户以为已进入该目录
      $("#path-picker-path").textContent = state.pathPickerPath || path;
    }
  }

  function bindPathRows() {
    $("#path-picker-list").querySelectorAll("[data-path-browse]").forEach((button) => {
      button.addEventListener("click", () => loadLocalPathDir(button.dataset.pathBrowse));
    });
    $("#path-picker-list").querySelectorAll("[data-path-check]").forEach((input) => {
      input.addEventListener("change", () => {
        if (input.checked) state.pathPickerSelected.add(input.dataset.pathCheck);
        else state.pathPickerSelected.delete(input.dataset.pathCheck);
      });
    });
    $("#path-picker-list").querySelectorAll("[data-path-file]").forEach((row) => {
      row.addEventListener("click", () => {
        state.pathPickerFile = row.dataset.pathFile;
        $("#path-picker-list").querySelectorAll("[data-path-file]").forEach((node) => {
          node.classList.toggle("selected", node.dataset.pathFile === state.pathPickerFile);
        });
      });
    });
  }

  async function confirmPathPicker() {
    if (state.pathPickerMode === "file") {
      if (!state.pathPickerFile) return toast("先选择一个文件", true);
      $("#probe-path").value = state.pathPickerFile;
      $("#path-picker-modal").close();
      return;
    }
    if (state.pathPickerPurpose !== "roots") {
      const selected = Array.from(state.pathPickerSelected);
      const chosen = state.pathPickerPath || selected[0];
      if (!chosen) return toast("先进入或勾选一个目录", true);
      if (state.pathPickerPurpose === "preview") $("#probe-path").value = chosen;
      if (state.pathPickerPurpose === "target") $("#preview-target").value = chosen;
      if (state.pathPickerPurpose === "scan-root-target") {
        if (state.scanTargetPath) state.scanTargets.set(state.scanTargetPath, chosen);
        saveScanConfig();
        renderStatus();
      }
      $("#path-picker-modal").close();
      return;
    }
    const paths = Array.from(state.pathPickerSelected);
    if (!paths.length) return toast("至少勾选一个目录", true);
    const roots = (state.settings && state.settings.roots) || [];
    const known = new Set(roots.map((root) => root.path));
    const additions = paths.filter((path) => !known.has(path)).map((path) => ({
      name: `CD2 · ${basename(path)}`,
      path,
      provider: "cd2",
    }));
    if (additions.length) {
      const data = await api("/api/settings", {
        method: "PUT",
        body: { roots: [...roots, ...additions] },
      });
      state.settings = data.settings;
      await loadStatus();
      renderStatus();
      if (state.tab === "settings" && !state.settingsDirty) fillSettings();
      $("#path-picker-modal").close();
      toast(`已添加 ${additions.length} 个扫描目录`);
    } else {
      $("#path-picker-modal").close();
      toast("所选目录已在扫描列表中");
    }
  }

  // ------------------------------------------------------------------ local CD2
  async function loadCd2() {
    const status = await api("/api/cd2/status");
    state.cd2Status = status;
    $("#cd2-url").value = status.url || "http://127.0.0.1:19798";
    $("#cd2-username").value = status.username || "";
    $("#cd2-password").value = "";
    $("#cd2-password").placeholder = status.password_set ? "已配置（留空不修改）" : "CD2 登录密码";
  }

  async function saveCd2(silent = false) {
    const password = $("#cd2-password").value;
    const payload = {
      cd2_url: $("#cd2-url").value.trim(),
      cd2_username: $("#cd2-username").value.trim(),
      ...(password ? { cd2_password: password } : {}),
    };
    const data = await api("/api/settings", { method: "PUT", body: payload });
    state.settings = data.settings;
    if (!silent) toast("CD2 配置已保存");
    await loadCd2();
  }

  async function testCd2() {
    try {
      const data = await api("/api/cd2/test", {
        method: "POST",
        body: {
          url: $("#cd2-url").value.trim(),
          username: $("#cd2-username").value.trim(),
          password: $("#cd2-password").value,
        },
      });
      state.cd2Verified = !!data.ok;
      toast(data.ok
        ? (data.auth === "username_password" ? "CD2 用户名/密码验证成功" : "CD2 地址可达")
        : "CD2 返回异常");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function startCd2() {
    try {
      await saveCd2(true);
      await api("/api/cd2/start", { method: "POST", body: {} });
      toast("CD2 后台监听已启动");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function stopCd2() {
    try {
      await api("/api/cd2/stop", { method: "POST", body: {} });
      toast("CD2 后台监听已停止");
    } catch (error) {
      toast(error.message, true);
    }
  }

  const TEMPLATE_FIELDS = [
    ["标题 / TMDB", [
      ["title", "流浪地球2"], ["year", "2023"], ["tmdb_id", "842675"],
      ["tmdbid_tag", "{tmdbid-842675}"],
    ]],
    ["视频", [
      ["source", "BluRay Remux"], ["resolution", "2160p"], ["video_codec_short", "H.265"],
      ["hdr", "DV P8.HDR10"], ["bit_depth_tag", "10bit"], ["fps_tag", "24fps"],
    ]],
    ["音频", [["audio", "TrueHD7.1.Atmos"]]],
    ["季 / 集", [["season", "1"], ["season_episode", "S01E03"]]],
    ["平台", [["webSource", "iQiyi"]]],
  ];

  function renderFieldLibrary() {
    const box = $("#field-library");
    if (!box) return;
    box.innerHTML = TEMPLATE_FIELDS.map(([group, fields]) => `
      <div class="field-group">
        <div class="field-group-title">${esc(group)}</div>
        <div class="field-chips">${fields.map(([field, sample]) => `
          <button class="field-chip" data-template-field="${esc(field)}" title="插入 {${esc(field)}}">
            <code>{${esc(field)}}</code><small>${esc(sample)}</small>
          </button>`).join("")}</div>
      </div>`).join("");
  }

  function rememberTemplateField(event) {
    const field = event.target.closest("textarea");
    if (field && field.id && field.id.includes("template")) state.lastTemplateField = field;
  }

  function insertTemplateField(field) {
    const target = state.lastTemplateField || $("#set-movie-template");
    if (!target) return;
    const token = `{${field}}`;
    const start = target.selectionStart == null ? target.value.length : target.selectionStart;
    const end = target.selectionEnd == null ? target.value.length : target.selectionEnd;
    target.value = target.value.slice(0, start) + token + target.value.slice(end);
    target.focus();
    target.selectionStart = target.selectionEnd = start + token.length;
    target.dispatchEvent(new Event("input", { bubbles: true }));
  }

  let templatePreviewTimer = null;

  function templateValues() {
    return {
      movie_template: $("#set-movie-template").value,
      tv_template: $("#set-tv-template").value,
      movie_folder_template: $("#set-movie-folder-template").value,
      tv_folder_template: $("#set-tv-folder-template").value,
      organize_movie_template: $("#set-org-movie-template").value,
      organize_tv_template: $("#set-org-tv-template").value,
      organize_movie_folder_template: $("#set-org-movie-folder-template").value,
      organize_tv_folder_template: $("#set-org-tv-folder-template").value,
      organize_season_folder_template: $("#set-org-season-folder-template").value,
      organize_categories: $("#set-org-categories").checked,
    };
  }

  function renderTemplateSamples(data) {
    const row = (label, value) => `<div class="sample-row"><span>${label}</span><code>${esc(value || "（空）")}</code></div>`;
    $("#sample-inplace").innerHTML = `<div class="sample-title">样例预览（原地重命名）</div>
      ${row("电影", data.movie && data.movie.file)}
      ${row("电视剧", data.tv && data.tv.file)}`;
    $("#sample-organize").innerHTML = `<div class="sample-title">样例预览（目录整理）</div>
      ${row("电影路径", data.organize && data.organize.movie_path)}
      ${row("电视剧路径", data.organize && data.organize.tv_path)}
      ${row("动漫路径", data.organize && data.organize.anime_path)}
      ${row("综艺路径", data.organize && data.organize.variety_path)}
      ${row("纪录片路径", data.organize && data.organize.documentary_path)}`;
  }

  async function previewTemplates() {
    try {
      const data = await api("/api/templates/preview", { method: "POST", body: templateValues() });
      renderTemplateSamples(data);
    } catch (error) {
      $("#sample-inplace").innerHTML = `<div class="errtxt">${esc(error.message)}</div>`;
      $("#sample-organize").innerHTML = `<div class="errtxt">${esc(error.message)}</div>`;
    }
  }

  function scheduleTemplatePreview() {
    clearTimeout(templatePreviewTimer);
    templatePreviewTimer = setTimeout(() => previewTemplates(), 250);
  }

  // ------------------------------------------------------------------ settings
  let tmdbLanguagesPromise = null;

  function ensureTmdbLanguages() {
    if (!tmdbLanguagesPromise) {
      tmdbLanguagesPromise = api("/api/tmdb/languages")
        .then((languages) => {
          const options = (languages || []).map((lang) =>
            `<option value="${esc(lang.code)}">${esc(lang.name || lang.english_name || lang.code)}（${esc(lang.code)}）</option>`
          ).join("");
          if (options) {
            $("#set-tmdb-lang").innerHTML = options;
            $("#set-tmdb-fallback").innerHTML = options;
          }
        })
        .catch(() => {});
    }
    return tmdbLanguagesPromise;
  }

  async function loadSettings() {
    state.settings = await api("/api/settings");
    return state.settings;
  }

  function fillSettings() {
    if (!state.settings) { loadSettings().then(fillSettings).catch((error) => toast(error.message, true)); return; }
    const settings = state.settings;
    $("#set-tmdb-token").value = "";
    $("#set-proxy").value = settings.proxy_url || "";
    $("#set-tmdb-token").placeholder = settings.tmdb_token_set ? "已配置（留空不修改）" : "粘贴 TMDB v4 Token 或 v3 API Key";
    $("#set-tmdb-lang").value = settings.tmdb_language || "zh-CN";
    $("#set-tmdb-fallback").value = settings.tmdb_fallback_language || "zh-SG";
    ensureTmdbLanguages().then(() => {
      $("#set-tmdb-lang").value = settings.tmdb_language || "zh-CN";
      $("#set-tmdb-fallback").value = settings.tmdb_fallback_language || "zh-SG";
    });
    $("#set-threshold").value = settings.tmdb_threshold;
    $("#set-deep-hdr").value = settings.deep_hdr || "always";
    $("#set-audio-lang").value = settings.audio_prefer_lang || "";
    $("#set-max-scans").value = settings.max_parallel_scans ?? 5;
    $("#set-concurrency").value = settings.concurrency;
    $("#set-timeout").value = settings.probe_timeout;
    $("#set-ffprobe-timeout").value = settings.ffprobe_timeout ?? 6;
    $("#set-scan-interval").value = settings.scan_interval ?? 3;
    $("#set-discover-batch").value = settings.discover_batch_size ?? 100;
    $("#set-segment-size").value = settings.max_scan_files ?? 5000;
    $("#set-discover-pause").value = settings.discover_batch_pause ?? 3;
    $("#set-read-mb").value = settings.probe_read_mb;
    $("#set-read-mb-remote").value = Number.isFinite(Number(settings.probe_read_mb_remote)) && settings.probe_read_mb_remote != null
      ? settings.probe_read_mb_remote
      : 24;
    $("#set-minsize").value = settings.min_size_mb;
    $("#set-movie-template").value = settings.movie_template;
    $("#set-tv-template").value = settings.tv_template;
    $("#set-movie-folder-template").value = settings.movie_folder_template;
    $("#set-tv-folder-template").value = settings.tv_folder_template;
    $("#set-org-movie-template").value = settings.organize_movie_template;
    $("#set-org-tv-template").value = settings.organize_tv_template;
    $("#set-org-movie-folder-template").value = settings.organize_movie_folder_template;
    $("#set-org-tv-folder-template").value = settings.organize_tv_folder_template;
    $("#set-org-season-folder-template").value = settings.organize_season_folder_template;
    $("#set-folders").checked = !!settings.rename_folders;
    $("#set-tmdb-tag").checked = !!settings.include_tmdb_tag;
    $("#set-org-categories").checked = settings.organize_categories !== false;
    $("#set-delete-empty").checked = settings.delete_empty_dirs !== false;
    $("#set-dry").checked = !!settings.dry_run_default;
    $("#set-probe").checked = !!settings.probe_on_scan;
    $("#tmdb-state").textContent = settings.tmdb_token_set ? "Token 已保存" : "未配置 Token";
    previewTemplates();
  }

  // 远程探测读取上限：parseInt，非法值回退默认 24（MB）。
  function parseProbeReadMbRemote(value) {
    const n = parseInt(value, 10);
    return Number.isFinite(n) && n > 0 ? n : 24;
  }

  // 数字设置框：空/非法时回落到已保存值，绝不把 0 写进设置（阈值 0 = 全部接受）。
  function numSetting(id, fallback) {
    const raw = $("#" + id).value.trim();
    if (raw === "") return fallback;
    const n = Number(raw);
    return Number.isFinite(n) ? n : fallback;
  }

  async function saveSettings() {
    try {
      const settings = state.settings || {};
      const roots = settings.roots || [];
      const payload = {
        proxy_url: $("#set-proxy").value.trim(),
        tmdb_language: $("#set-tmdb-lang").value,
        tmdb_fallback_language: $("#set-tmdb-fallback").value,
        tmdb_threshold: numSetting("set-threshold", settings.tmdb_threshold),
        deep_hdr: $("#set-deep-hdr").value,
        audio_prefer_lang: $("#set-audio-lang").value.trim(),
        max_parallel_scans: numSetting("set-max-scans", settings.max_parallel_scans ?? 5),
        concurrency: numSetting("set-concurrency", settings.concurrency),
        probe_timeout: numSetting("set-timeout", settings.probe_timeout),
        ffprobe_timeout: numSetting("set-ffprobe-timeout", settings.ffprobe_timeout ?? 6),
        scan_interval: numSetting("set-scan-interval", settings.scan_interval ?? 3),
        discover_batch_size: numSetting("set-discover-batch", settings.discover_batch_size ?? 100),
        max_scan_files: numSetting("set-segment-size", settings.max_scan_files ?? 5000),
        discover_batch_pause: numSetting("set-discover-pause", settings.discover_batch_pause ?? 3),
        probe_read_mb: numSetting("set-read-mb", settings.probe_read_mb),
        probe_read_mb_remote: parseProbeReadMbRemote($("#set-read-mb-remote").value),
        min_size_mb: numSetting("set-minsize", settings.min_size_mb),
        movie_template: $("#set-movie-template").value,
        tv_template: $("#set-tv-template").value,
        movie_folder_template: $("#set-movie-folder-template").value,
        tv_folder_template: $("#set-tv-folder-template").value,
        organize_movie_template: $("#set-org-movie-template").value,
        organize_tv_template: $("#set-org-tv-template").value,
        organize_movie_folder_template: $("#set-org-movie-folder-template").value,
        organize_tv_folder_template: $("#set-org-tv-folder-template").value,
        organize_season_folder_template: $("#set-org-season-folder-template").value,
        rename_folders: $("#set-folders").checked,
        include_tmdb_tag: $("#set-tmdb-tag").checked,
        organize_categories: $("#set-org-categories").checked,
        delete_empty_dirs: $("#set-delete-empty").checked,
        dry_run_default: $("#set-dry").checked,
        probe_on_scan: $("#set-probe").checked,
        roots,
      };
      const token = $("#set-tmdb-token").value.trim();
      if (token) payload.tmdb_token = token;
      const data = await api("/api/settings", { method: "PUT", body: payload });
      state.settings = data.settings;
      state.settingsDirty = false;
      await loadStatus();
      fillSettings();
      toast("设置已保存");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function testTmdb() {
    try {
      const data = await api("/api/settings/test-tmdb", {
        method: "POST",
        body: {
          token: $("#set-tmdb-token").value.trim(),
          proxy_url: $("#set-proxy").value.trim(),
        },
      });
      $("#tmdb-state").textContent = data.ok
        ? `TMDB 正常 · API ${data.api.status} · 图片 ${data.image.status} · ${data.api.ms}ms`
        : "TMDB 连接失败";
      toast(data.ok ? "TMDB 连接正常" : "TMDB 返回异常");
    } catch (error) {
      $("#tmdb-state").textContent = error.message;
      toast(error.message, true);
    }
  }

  function bindStatic() {
    $("#dash-active-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-dash-pause]");
      if (!button) return;
      const paused = button.dataset.paused === "1";
      button.disabled = true;
      api(`/api/jobs/${button.dataset.dashPause}/${paused ? "resume" : "pause"}`, { method: "POST", body: {} })
        .then(() => { toast(paused ? "任务已继续" : "任务已暂停"); loadDashboardActive(); })
        .catch((error) => { button.disabled = false; toast(error.message, true); });
    });
    document.addEventListener("click", (event) => {
      const goto = event.target.closest("[data-goto]");
      if (goto) {
        showTab(goto.dataset.goto);
      }
      const rematch = event.target.closest("[data-rematch-path]");
      if (rematch) openMatch(rematch.dataset.rematchPath);
    });

    $("#btn-media-log").addEventListener("click", () => showLog("媒体探测日志", state.mediaLogText));
    $("#btn-probe-log").addEventListener("click", () => showLog("媒体探测日志", state.probeLogText));
    $("#btn-preview-log").addEventListener("click", () => showLog("目录预览日志", state.previewLogText));
    $("#btn-log-close").addEventListener("click", () => $("#log-modal").close());
    $("#btn-cd2-test").addEventListener("click", testCd2);
    $("#btn-cd2-save").addEventListener("click", () => saveCd2());
    ["set-movie-template", "set-tv-template", "set-movie-folder-template", "set-tv-folder-template",
     "set-org-movie-template", "set-org-tv-template", "set-org-movie-folder-template",
     "set-org-tv-folder-template", "set-org-season-folder-template"].forEach((id) => {
      const node = document.getElementById(id);
      if (node) {
        node.addEventListener("input", scheduleTemplatePreview);
        node.addEventListener("focus", rememberTemplateField);
      }
    });
    document.addEventListener("focusin", rememberTemplateField);
    initSettingsTabs();
    $("#field-library").addEventListener("click", (event) => {
      const chip = event.target.closest("[data-template-field]");
      if (chip) insertTemplateField(chip.dataset.templateField);
    });
    renderFieldLibrary();
    $("#btn-save-settings").addEventListener("click", saveSettings);
    // 设置页任意输入都标脏：切走再切回不回填旧值（fillSettings 会覆盖输入）
    $("#page-settings").addEventListener("input", () => { state.settingsDirty = true; }, { passive: true });
    $("#btn-test-tmdb").addEventListener("click", testTmdb);
    $("#btn-clear-cache").addEventListener("click", async () => {
      if (!(await confirmDialog("清空媒体探测缓存和 TMDB 缓存？不会影响改名历史。", { title: "清空缓存", okText: "清空", danger: true }))) return;
      try {
        await api("/api/cache/clear", { method: "POST", body: {} });
        toast("缓存已清空");
        loadStatus().catch(() => {});
      } catch (error) { toast(error.message, true); }
    });
    $("#btn-probe").addEventListener("click", probePath);
    $("#probe-path").addEventListener("keydown", (event) => { if (event.key === "Enter") probePath(); });

    $("#btn-match-search").addEventListener("click", searchMatch);
    $("#btn-match-id").addEventListener("click", lookupMatchById);
    $("#match-tmdb-id").addEventListener("keydown", (event) => { if (event.key === "Enter") lookupMatchById(); });
    $("#match-query").addEventListener("keydown", (event) => { if (event.key === "Enter") searchMatch(); });
    $("#btn-match-save").addEventListener("click", saveMatch);
    $("#btn-match-clear").addEventListener("click", async () => {
      const targets = (state.matchGroupPaths && state.matchGroupPaths.length ? state.matchGroupPaths : (state.matchPath ? [state.matchPath] : []));
      if (!targets.length) return;
      const scopeLabel = targets.length > 1 ? `整组 ${targets.length} 个文件的匹配` : "该文件的匹配";
      if (!(await confirmDialog(`清除${scopeLabel}？\n\n之后将使用文件名识别结果，不会删除云盘文件；可用「匹配」重新设置。`, { title: "清除匹配", okText: "清除", danger: true }))) return;
      for (const target of targets) {
        state.overrides.delete(target);
        const row = itemAt(target);
        if (row) row.match = null;
      }
      persistOverrides();
      state.matchGroupPaths = null;
      state.matchScope = "file";
      state.matchDirty = false;
      $("#match-modal").close();
      await refreshProposedBatch(targets);
      renderItems();
      toast("已清除匹配，计划将使用文件名识别结果");
    });

    $("#plan-conflicts").addEventListener("change", (event) => {
      const input = event.target.closest("input[type='radio'][data-source]");
      if (!input || !state.plan) return;
      state.conflictPolicies[input.dataset.source] = input.value;
      renderPlanRows(state.plan);
    });
    $("#plan-conflicts").addEventListener("click", (event) => {
      const button = event.target.closest("[data-set-all]");
      if (!button || !state.plan) return;
      const policy = button.dataset.setAll;
      event.target.closest(".plan-conflicts").querySelectorAll("input[type='radio'][data-source]").forEach((input) => {
        input.checked = input.value === policy;
        state.conflictPolicies[input.dataset.source] = policy;
      });
      renderPlanRows(state.plan);
    });

    $("#btn-dry-run").addEventListener("click", () => runApply(true));
    $("#btn-apply").addEventListener("click", () => runApply(false));

    // Close native dialogs when clicking the backdrop.
    ["match-modal", "plan-modal", "media-modal"].forEach((id) => {
      const dialog = $("#" + id);
      dialog.addEventListener("click", async (event) => {
        if (event.target !== dialog) return;
        // 匹配弹窗有未保存修改时，点遮罩关闭前先确认，避免误触丢编辑。
        if (id === "match-modal" && state.matchDirty) {
          if (!(await confirmDialog("关闭将丢失未保存的修改？", { title: "放弃修改？", okText: "关闭", danger: true }))) return;
        }
        dialog.close();
      });
    });
    // 弹窗内任意输入标脏；打开/保存/清除时重置。
    $("#match-modal").addEventListener("input", () => { state.matchDirty = true; }, { passive: true });
    $("#match-modal").addEventListener("close", () => { state.matchDirty = false; });
    // 音频自定义标签：回车追加为选中 chip
    $("#match-audio-custom").addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      const raw = $("#match-audio-custom").value.trim();
      if (!raw) return;
      const field = $("#match-audio");
      const cur = String(field.value || "").split(",").map((s) => s.trim()).filter(Boolean);
      if (!cur.includes(raw)) field.value = [...cur, raw].join(",");
      $("#match-audio-custom").value = "";
      renderChipField("match-audio");
      updateMatchDirtySummary();
    });
  }

  async function restoreLastScan() {
    try {
      const jobs = await api("/api/jobs?limit=30");
      const latest = new Map();
      for (const job of jobs) {
        if (job.kind !== "scan") continue;
        const meta = job.meta || {};
        if (!meta.root || latest.has(meta.root)) continue;
        latest.set(meta.root, job);
      }
      const tasks = [];
      const items = [];
      const seen = new Set();
      const autoStates = {};
      const prefs = (state.status && state.status.settings && state.status.settings.scan_prefs) || {};
      for (const job of latest.values()) {
        const meta = job.meta || {};
        const pref = prefs[meta.root] || {};
        const localMode = state.scanModes.get(meta.root) || "";
        const localTarget = state.scanTargets.get(meta.root) || "";
        const task = {
          jobId: job.id, name: meta.root_name || basename(meta.root), path: meta.root,
          mode: meta.mode || pref.mode || localMode || "organize", auto: !!meta.auto, targetRoot: meta.target_root || pref.target_root || localTarget || "",
          status: job.status, done: job.done || 0,
          total: job.total || 0, discovered: job.discovered || 0,
          paused: !!job.paused, alert: job.alert || "",
          error: job.error || "", message: job.message || "", logs: job.logs || [],
          partialItems: [], autoStates: {}, itemStates: {}, scanStage: "",
        };
        if (job.status !== "done") {
          try {
            const partial = await api(`/api/jobs/${job.id}/partial`);
            task.partialItems = partial.items || [];
            task.partialCount = partial.total || task.partialItems.length;
            task.autoStates = partial.auto_states || {};
            task.itemStates = partial.item_states || {};
            task.itemIssues = partial.item_issues || {};
            task.scanStage = partial.scan_stage || "";
            Object.assign(autoStates, task.autoStates);
            Object.assign(state.itemIssues, task.itemIssues);
            if (partial.restart_lost === true && !task.partialItems.length) {
              state.restartLost[meta.root] = true;
            }
          } catch (_) {}
        } else if (job.status === "done") {
          try {
            const payload = await api(`/api/jobs/${job.id}/result`);
            task.result = payload.result || null;
            Object.assign(autoStates, (task.result && task.result.auto_states) || {});
            Object.assign(state.itemIssues, (task.result && task.result.item_issues) || {});
          } catch (_) {}
        }
        tasks.push(task);
        state.scanModes.set(meta.root, task.mode);
        if (task.targetRoot) state.scanTargets.set(meta.root, task.targetRoot);
        const candidates = task.partialItems.length ? task.partialItems : ((task.result && task.result.items) || []);
        for (const item of candidates) {
          if (seen.has(item.path)) continue;
          seen.add(item.path);
          item.rootPath = meta.root;
          item.mode = item.mode || task.mode;
          item.autoStatus = (task.itemStates || {})[item.path] || ((task.result && task.result.item_states) || {})[item.path] || "";
          items.push(item);
        }
      }
      if (!tasks.length) return;
      state.scanTasks = tasks;
      state.items = items;
      rebuildItemIndexes();
      state.autoStates = autoStates;
      state.scanRunning = tasks.some((task) => ["queued", "running"].includes(task.status));
      saveScanConfig();
      renderStatus();
      if (state.scanRunning) pollTasks();
    } catch (_) { /* restoring tasks is a convenience, never fatal */ }
  }

  // ------------------------------------------------------------------ custom select
  // Native <select> popups are OS-rendered and cannot be themed; replace the
  // visible control with a themed trigger + fixed menu while keeping the real
  // <select> in the DOM so existing value/change wiring keeps working.
  const nativeSelectValue = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  let activeCustomSelect = null;

  function closeCustomSelect() {
    if (!activeCustomSelect) return;
    activeCustomSelect.wrapper.classList.remove("open");
    activeCustomSelect.trigger.setAttribute("aria-expanded", "false");
    activeCustomSelect = null;
  }

  function positionCustomMenu(wrapper, trigger, menu) {
    const rect = trigger.getBoundingClientRect();
    menu.style.left = "0px";
    menu.style.top = "0px";
    menu.style.minWidth = `${Math.round(rect.width)}px`;
    menu.style.maxWidth = `${Math.min(320, window.innerWidth - 16)}px`;
    const menuRect = menu.getBoundingClientRect();
    let left = Math.min(rect.left, window.innerWidth - menuRect.width - 8);
    left = Math.max(8, left);
    let top = rect.bottom + 6;
    if (top + menuRect.height > window.innerHeight - 8) {
      top = Math.max(8, rect.top - menuRect.height - 6);
    }
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  }

  function enhanceCustomSelect(select) {
    if (!select || select.dataset.customSelect) return;
    if (select.multiple || select.size > 1) return;
    select.dataset.customSelect = "1";

    const wrapper = document.createElement("span");
    wrapper.className = `custom-select ${select.className || ""}`.replace(/\s+/g, " ").trim();
    select.parentNode.insertBefore(wrapper, select);
    wrapper.appendChild(select);
    select.classList.add("custom-select-native");
    select.setAttribute("tabindex", "-1");

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "custom-select-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    const accessibleLabel = select.getAttribute("aria-label") || select.closest("label")?.querySelector("span")?.textContent?.trim();
    if (accessibleLabel) trigger.setAttribute("aria-label", accessibleLabel);
    trigger.innerHTML = '<span class="custom-select-value"></span><svg class="custom-select-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';

    const menu = document.createElement("div");
    menu.className = "custom-select-menu";
    menu.setAttribute("role", "listbox");

    wrapper.appendChild(trigger);
    wrapper.appendChild(menu);

    const valueEl = trigger.querySelector(".custom-select-value");

    const syncTrigger = () => {
      const option = select.options[select.selectedIndex];
      const text = option ? option.textContent.trim() : "";
      valueEl.textContent = text;
      trigger.title = text;
      trigger.disabled = select.disabled;
      wrapper.classList.toggle("disabled", select.disabled);
    };

    const buildMenu = () => {
      menu.innerHTML = "";
      const selected = select.selectedIndex;
      Array.from(select.options).forEach((option, index) => {
        if (option.hidden) return;
        const item = document.createElement("button");
        item.type = "button";
        item.className = "custom-select-option";
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", index === selected ? "true" : "false");
        item.dataset.value = option.value;
        item.disabled = option.disabled;
        if (index === selected) item.classList.add("selected");
        const check = document.createElement("span");
        check.className = "custom-select-check";
        check.textContent = index === selected ? "✓" : "";
        const label = document.createElement("span");
        label.className = "custom-select-label";
        label.textContent = option.textContent;
        item.appendChild(check);
        item.appendChild(label);
        item.addEventListener("click", (event) => {
          event.preventDefault();
          event.stopPropagation();
          const changed = select.value !== option.value;
          select.value = option.value;
          if (changed) select.dispatchEvent(new Event("change", { bubbles: true }));
          closeCustomSelect();
          trigger.focus({ preventScroll: true });
        });
        menu.appendChild(item);
      });
    };

    const openMenu = () => {
      closeCustomSelect();
      buildMenu();
      wrapper.classList.add("open");
      trigger.setAttribute("aria-expanded", "true");
      activeCustomSelect = { wrapper, trigger, menu, select, buildMenu };
      syncTrigger();
      positionCustomMenu(wrapper, trigger, menu);
      const current = menu.querySelector(".custom-select-option.selected:not(:disabled)")
        || menu.querySelector(".custom-select-option:not(:disabled)");
      if (current) current.focus({ preventScroll: true });
    };

    trigger.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (activeCustomSelect && activeCustomSelect.trigger === trigger) {
        closeCustomSelect();
        return;
      }
      openMenu();
    });
    trigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!activeCustomSelect || activeCustomSelect.trigger !== trigger) openMenu();
      }
    });
    menu.addEventListener("keydown", (event) => {
      const options = Array.from(menu.querySelectorAll(".custom-select-option:not(:disabled)"));
      const index = options.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const next = event.key === "ArrowDown"
          ? Math.min(index + 1, options.length - 1)
          : Math.max(index - 1, 0);
        if (options[next]) options[next].focus({ preventScroll: true });
      } else if (event.key === "Home") {
        event.preventDefault();
        if (options[0]) options[0].focus({ preventScroll: true });
      } else if (event.key === "End") {
        event.preventDefault();
        if (options[options.length - 1]) options[options.length - 1].focus({ preventScroll: true });
      } else if (event.key === "Tab") {
        closeCustomSelect();
      }
    });

    Object.defineProperty(select, "value", {
      configurable: true,
      get() { return nativeSelectValue.get.call(select); },
      set(value) {
        nativeSelectValue.set.call(select, value);
        syncTrigger();
        if (activeCustomSelect && activeCustomSelect.select === select) buildMenu();
      },
    });

    const label = select.closest("label");
    if (label && !label.dataset.customSelectLabel) {
      label.dataset.customSelectLabel = "1";
      label.addEventListener("click", (event) => {
        if (event.target.closest(".custom-select")) return;
        event.preventDefault();
        trigger.click();
      });
    }

    syncTrigger();
  }

  function initCustomSelects() {
    document.querySelectorAll("select:not([data-custom-select])").forEach(enhanceCustomSelect);
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        for (const node of mutation.addedNodes) {
          if (!(node instanceof Element)) continue;
          if (node.matches("select:not([data-custom-select])")) enhanceCustomSelect(node);
          node.querySelectorAll("select:not([data-custom-select])").forEach(enhanceCustomSelect);
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
    document.addEventListener("pointerdown", (event) => {
      if (activeCustomSelect && !activeCustomSelect.wrapper.contains(event.target)) closeCustomSelect();
    }, true);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && activeCustomSelect) {
        event.preventDefault();
        const trigger = activeCustomSelect.trigger;
        closeCustomSelect();
        trigger.focus({ preventScroll: true });
      }
    });
    window.addEventListener("scroll", (event) => {
      if (!activeCustomSelect) return;
      if (activeCustomSelect.wrapper.contains(event.target)) return;
      closeCustomSelect();
    }, true);
    window.addEventListener("resize", closeCustomSelect);
  }

  function initAccessibility() {
    $$("dialog").forEach((dialog, index) => {
      const heading = dialog.querySelector("h2");
      if (heading) {
        if (!heading.id) heading.id = `dialog-title-${index}`;
        dialog.setAttribute("aria-labelledby", heading.id);
      }
      let returnFocus = null;
      const showModal = dialog.showModal.bind(dialog);
      dialog.showModal = () => {
        returnFocus = document.activeElement;
        showModal();
      };
      dialog.addEventListener("close", () => {
        if (returnFocus && returnFocus.isConnected && typeof returnFocus.focus === "function") {
          returnFocus.focus({ preventScroll: true });
        }
        returnFocus = null;
      });
    });
  }

  async function init() {
    initAccessibility();
    initCustomSelects();
    loadScanConfig();
    loadOverrides();
    bindStatic();
    bindScan();
    try {
      await Promise.all([loadStatus(), loadSettings(), syncOverrides()]);
    } catch (error) {
      toast(error.message, true);
    }
    await restoreLastScan();
    // 旧链接兼容：#probe 页已并入媒体库页
    let initial = (location.hash || "").replace("#", "");
    if (initial === "probe") initial = "scan";
    if (["dashboard", "scan", "cd2", "settings"].includes(initial)) {
      showTab(initial, false);
    }
    if (!state.settings) fillSettings();
    setInterval(() => {
      if (state.tab === "dashboard" && isPageVisible()) loadDashboardActive().catch(() => {});
    }, 2000);
  }

  window.addEventListener("hashchange", () => {
    let name = (location.hash || "").replace("#", "");
    if (name === "probe") name = "scan"; // 旧链接兼容：#probe 已并入媒体库页
    if (["dashboard", "scan", "cd2", "settings"].includes(name) && name !== state.tab) {
      showTab(name, false);
    }
  });

  document.addEventListener("DOMContentLoaded", init);
})();
