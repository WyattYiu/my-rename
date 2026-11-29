/* my-rename web UI - no build step, no external dependencies. */
(() => {
  "use strict";

  const state = {
    status: null,
    settings: null,
    tab: "dashboard",
    dashActiveLoading: false,
    items: [],
    scan: null,
    selected: new Set(),
    groups: new Map(),
    matchGroupPaths: null,
    scanLogText: "",
    mediaLogText: "",
    probeLogText: "",
    previewLogText: "",
    overrides: new Map(),
    jobId: null,
    pollTimer: null,
    scanTasks: [],
    scanRoots: new Set(),
    scanModes: new Map(),
    scanTargets: new Map(),
    scanFastRoots: new Set(),
    scanTargetPath: "",
    scanRunning: false,
    reprobeBusy: false,
    reprobePaths: new Set(),
    failureReportItems: [],
    appliedPaths: new Set(),
    autoStates: {},
    scanSort: "seen_desc",
    scanTab: "normal",
    scanMediaTab: "movie",
    scanSearch: "",
    scanSearchMode: "fuzzy",
    expandAllMode: null,
    scanTabsByRoot: new Map(),
    scanMediaByRoot: new Map(),
    scanSearchByRoot: new Map(),
    scanSearchModeByRoot: new Map(),
    expandAllByRoot: new Map(),
    scanPages: new Map(),
    scanStatusFilters: new Map(),
    previewData: [],
    previewPage: 0,
    previewSort: "mtime_desc",
    previewWarnings: [],
    previewMode: "inplace",
    previewTarget: "",
    collapsedGroups: new Set(),
    expandedGroups: new Set(),
    collapsedSeasons: new Set(),
    collapsedRoots: new Set(),
    matchScope: "file",
    plan: null,
    planPreviewed: false,
    matchPath: null,
    matchChoice: null,
    mediaCache: new Map(),
    batchId: null,
    cd2Status: null,
    rootsDraft: [],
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
  const basename = (path) => String(path || "").split("/").pop() || path;
  const dirname = (path) => {
    const parts = String(path || "").split("/");
    parts.pop();
    return parts.join("/") || "/";
  };
  const SCAN_CONFIG_KEY = "myrename.scanConfig";

  function saveScanConfig() {
    try {
      localStorage.setItem(SCAN_CONFIG_KEY, JSON.stringify({
        modes: Array.from(state.scanModes.entries()),
        targets: Array.from(state.scanTargets.entries()),
      }));
    } catch (_) {}
  }

  function loadScanConfig() {
    try {
      const data = JSON.parse(localStorage.getItem(SCAN_CONFIG_KEY) || "null");
      if (!data) return;
      for (const [path, mode] of data.modes || []) state.scanModes.set(path, mode);
      for (const [path, target] of data.targets || []) state.scanTargets.set(path, target);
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
    const node = $("#toast");
    node.textContent = message;
    node.className = "toast show" + (isError ? " err" : "");
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { node.className = "toast"; }, 3600);
  }

  function confirmDialog(message, options = {}) {
    const modal = $("#confirm-modal");
    if (!modal) return Promise.resolve(window.confirm(message));
    const okBtn = $("#btn-confirm-ok");
    const cancelBtn = $("#btn-confirm-cancel");
    $("#confirm-title").textContent = options.title || "确认操作";
    $("#confirm-message").textContent = message;
    okBtn.textContent = options.okText || "确定";
    okBtn.classList.toggle("danger", !!options.danger);
    okBtn.classList.toggle("primary", !options.danger);
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        okBtn.removeEventListener("click", onOk);
        cancelBtn.removeEventListener("click", onCancel);
        modal.removeEventListener("cancel", onEsc);
        modal.removeEventListener("click", onBackdrop);
        if (modal.open) modal.close();
        resolve(value);
      };
      const onOk = () => finish(true);
      const onCancel = () => finish(false);
      const onEsc = (event) => { event.preventDefault(); finish(false); };
      const onBackdrop = (event) => { if (event.target === modal) finish(false); };
      okBtn.addEventListener("click", onOk);
      cancelBtn.addEventListener("click", onCancel);
      modal.addEventListener("cancel", onEsc);
      modal.addEventListener("click", onBackdrop);
      modal.showModal();
      okBtn.focus();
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
    $$(".nav-item").forEach((btn) => btn.classList.toggle("active", btn.dataset.goto === name));
    $$(".page").forEach((page) => page.classList.toggle("active", page.id === "page-" + name));
    if (name === "settings") fillSettings();
    if (name === "cd2") loadCd2().catch((error) => toast(error.message, true));
    if (name === "dashboard") {
      loadStatus().catch(() => {});
      loadDashboardActive().catch(() => {});
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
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
        const status = paused ? "已暂停" : (job.status === "queued" ? "排队中" : "扫描中");
        const progressText = total ? `${done}/${total}` : `已发现 ${job.discovered || 0}`;
        return `<div class="dash-active-row" data-dash-active="${esc(job.id)}">
          <div class="dash-active-head">
            <strong>${esc(meta.root_name || meta.root || job.id)}</strong>
            <span class="badge ${paused ? "warn" : ""}">${status}</span>
            <span class="muted">${meta.mode === "organize" ? "目录整理" : "原地"}</span>
            ${meta.auto ? `<span class="badge ok">自动整理</span>` : `<span class="badge">仅扫描</span>`}
          </div>
          <div class="dash-active-path">${esc(meta.root || "")}</div>
          <div class="progress"><div class="progress-bar" style="width:${pct}%"></div></div>
          <div class="progress-meta"><span>${progressText}</span><span>${total ? `${pct}%` : "枚举中"}</span></div>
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
    const grouped = new Map();
    for (const item of state.items || []) {
      if ((item.rootPath || "") !== rootPath) continue;
      const key = item.match && item.match.tmdb_id ? `tmdb:${item.match.tmdb_id}` : `dir:${dirname(item.path)}`;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(item);
    }
    return Array.from(grouped.entries()).map(([key, group]) => ({ key, group }));
  }

  function rootScanCounts(rootPath) {
    const groups = groupsForRoot(rootPath).map((entry) => entry.group);
    const media = state.scanMediaByRoot.get(rootPath) || "movie";
    const visible = groups.filter((group) => (groupMediaType(group) === "tv") === (media === "tv"));
    const pending = visible.filter((group) => PENDING_STATUSES.has(groupStatusFor(group))).length;
    return {
      groups: groups.length,
      movies: groups.filter((group) => groupMediaType(group) !== "tv").length,
      tv: groups.filter((group) => groupMediaType(group) === "tv").length,
      normal: visible.length - pending,
      pending,
      media,
      tab: state.scanTabsByRoot.get(rootPath) || "normal",
      search: state.scanSearchByRoot.get(rootPath) || "",
      searchMode: state.scanSearchModeByRoot.get(rootPath) || "fuzzy",
      expand: state.expandAllByRoot.get(rootPath) || "",
    };
  }

  function rootControlsHtml(rootPath) {
    const counts = rootScanCounts(rootPath);
    return `<div class="root-scan-controls" data-root-controls="${esc(rootPath)}">
      <div class="scan-tabs">
        <button class="scan-tab ${counts.tab === "normal" ? "active" : ""}" data-root-status-tab="${esc(rootPath)}" data-value="normal">正常扫描 <span class="root-normal-count">${counts.normal}</span></button>
        <button class="scan-tab ${counts.tab === "pending" ? "active" : ""}" data-root-status-tab="${esc(rootPath)}" data-value="pending">待处理队列 <span class="root-pending-count">${counts.pending}</span></button>
      </div>
      <div class="scan-tabs media-tabs">
        <button class="scan-tab ${counts.media === "movie" ? "active" : ""}" data-root-media-tab="${esc(rootPath)}" data-value="movie">电影 <span class="root-movie-count">${counts.movies}</span></button>
        <button class="scan-tab ${counts.media === "tv" ? "active" : ""}" data-root-media-tab="${esc(rootPath)}" data-value="tv">电视剧 <span class="root-tv-count">${counts.tv}</span></button>
      </div>
      <div class="scan-searchbar">
        <input class="input" data-root-search="${esc(rootPath)}" value="${esc(counts.search)}" placeholder="搜索电影 / 电视剧标题或 TMDB ID">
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
      controls.querySelector(".root-normal-count").textContent = counts.normal;
      controls.querySelector(".root-pending-count").textContent = counts.pending;
      controls.querySelector(".root-movie-count").textContent = counts.movies;
      controls.querySelector(".root-tv-count").textContent = counts.tv;
      controls.querySelectorAll("[data-root-status-tab]").forEach((button) => button.classList.toggle("active", button.dataset.value === counts.tab));
      controls.querySelectorAll("[data-root-media-tab]").forEach((button) => button.classList.toggle("active", button.dataset.value === counts.media));
      controls.querySelectorAll("[data-root-search-mode]").forEach((button) => button.classList.toggle("active", button.dataset.value === counts.searchMode));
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

    const container = $("#scan-roots");
    if (!container) return;
    const valid = new Set(roots.map((root) => root.path));
    for (const path of Array.from(state.scanRoots)) {
      if (!valid.has(path)) state.scanRoots.delete(path);
    }
    if (!state.scanRoots.size) roots.forEach((root) => state.scanRoots.add(root.path));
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
      const status = task
        ? (task.error ? "失败" : task.paused ? "已暂停" : task.status === "running" ? `扫描中${stageText ? " · " + stageText : ""} · 已发现 ${discovered}` : task.status === "done" ? "完成" : task.status === "cancelled" ? "已中断" : task.status)
        : "未开始";
      return `<div class="scan-root-choice ${collapsed ? "collapsed" : ""}" data-root-card="${esc(root.path)}">
        <div class="scan-root-main">
          <button class="root-collapse" data-root-collapse="${esc(root.path)}" title="${collapsed ? "展开" : "收起"}">${collapsed ? "▸" : "▾"}</button>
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
          <button class="scan-root-remove" data-scan-remove="${esc(root.path)}" title="删除媒体库">×</button>
        </div>
        <div class="scan-root-actions">
          <label class="check"><input type="checkbox" data-scan-fast="${esc(root.path)}" ${state.scanFastRoots.has(root.path) ? "checked" : ""} ${running ? "disabled" : ""}> <span>快速</span></label>
          <button class="btn tiny primary" data-root-start="auto" data-root="${esc(root.path)}" ${running ? "disabled" : ""}>开始整理</button>
          <button class="btn tiny ghost" data-root-start="scan" data-root="${esc(root.path)}" ${running ? "disabled" : ""}>仅扫描</button>
          ${task && ["error", "cancelled"].includes(task.status) && (task.total || task.done || task.discovered || (task.partialItems || []).length)
            ? `<button class="btn tiny primary" data-root-resume="${esc(root.path)}">续跑</button>`
            : `<button class="btn tiny ghost" data-root-pause="${task ? esc(task.jobId) : ""}" data-paused="${task && task.paused ? "1" : "0"}" ${running ? "" : "disabled"}>${task && task.paused ? "继续" : "暂停"}</button>`}
          <button class="btn tiny danger" data-root-cancel="${task ? esc(task.jobId) : ""}" ${running ? "" : "disabled"}>中断</button>
          <span class="scan-root-status">${esc(status)}</span>
        </div>
        ${task ? `<div class="root-progress"><div class="progress"><div class="progress-bar" style="width:${pct}%"></div></div><div class="progress-meta"><span>${task.total ? `${task.done || 0}/${task.total}` : `已发现 ${discovered} 个视频`}</span><span>${task.total ? `${pct}%` : "枚举中"}</span></div></div>` : ""}
        <div class="probe-alert ${task && task.alert ? "" : "hidden"}">${esc(task && task.alert || "")}</div>
        ${collapsed ? "" : rootControlsHtml(root.path)}
        <div class="root-results ${collapsed ? "hidden" : ""}" data-root-results="${esc(root.path)}"></div>
      </div>`;
    }).join("") || `<div class="scan-empty"><div class="empty">还没有媒体库</div><button class="btn tiny ghost" id="btn-empty-pick">选择目录</button></div>`;
    const hasRoots = roots.length > 0;
    const hasActive = state.scanTasks.some((task) => ["queued", "running"].includes(task.status));
    if ($("#btn-scan-all")) $("#btn-scan-all").disabled = !hasRoots;
    if ($("#btn-scan-all-only")) $("#btn-scan-all-only").disabled = !hasRoots;
    if ($("#btn-cancel-all")) $("#btn-cancel-all").disabled = !hasActive;
    renderItems();
  }

  // ------------------------------------------------------------------ scan
  function bindScan() {
    $("#btn-scan-pick").addEventListener("click", () => openPathPicker("dirs").catch((error) => toast(error.message, true)));
    $("#btn-scan-all").addEventListener("click", () => startAllRoots(true).catch((error) => toast(error.message, true)));
    $("#btn-scan-all-only").addEventListener("click", () => startAllRoots(false).catch((error) => toast(error.message, true)));
    $("#btn-cancel-all").addEventListener("click", cancelAllRoots);
    $("#btn-probe-pick").addEventListener("click", () => openPathPicker("file").catch((error) => toast(error.message, true)));
    $("#btn-probe-pick-dir").addEventListener("click", () => openPathPicker("dirs", "preview").catch((error) => toast(error.message, true)));
    $("#btn-preview-target").addEventListener("click", () => openPathPicker("dirs", "target").catch((error) => toast(error.message, true)));
    $("#btn-preview-dir").addEventListener("click", previewDirectory);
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
      const resumeButton = event.target.closest("[data-root-resume]");
      if (resumeButton) {
        const task = state.scanTasks.find((entry) => entry.path === resumeButton.dataset.rootResume);
        startRootScan(resumeButton.dataset.rootResume, !!(task && task.auto)).catch((error) => toast(error.message, true));
        return;
      }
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
        cancelButton.disabled = true;
        cancelButton.textContent = "中断中…";
        api(`/api/jobs/${cancelButton.dataset.rootCancel}/cancel`, { method: "POST", body: {} })
          .then(() => { toast("已请求中断"); pollTasks(); })
          .catch((error) => toast(error.message, true));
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
        const key = `${root}|${pageButton.dataset.scanTabPage || state.scanTabsByRoot.get(root) || "normal"}|${pageButton.dataset.scanMediaPage || state.scanMediaByRoot.get(root) || "movie"}`;
        const current = state.scanPages.get(key) || 0;
        state.scanPages.set(key, current + Number(pageButton.dataset.delta || 0));
        renderItems();
        return;
      }
      const exportButton = event.target.closest("[data-root-export]");
      if (exportButton) {
        const rootPath = exportButton.dataset.rootExport;
        downloadFailureReport(state.items.filter((item) => item.rootPath === rootPath));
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
      const input = event.target.closest("[data-scan-root]");
      if (input) {
        if (input.checked) state.scanRoots.add(input.dataset.scanRoot);
        else state.scanRoots.delete(input.dataset.scanRoot);
        return;
      }
      const statusFilter = event.target.closest("[data-scan-status-filter]");
      if (statusFilter) {
        state.scanStatusFilters.set(statusFilter.dataset.scanStatusFilter, statusFilter.value);
        state.scanPages.delete(statusFilter.dataset.scanStatusFilter);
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
    $("#check-all").addEventListener("change", (event) => {
      visibleItems().forEach((item) => {
        if (event.target.checked) state.selected.add(item.path);
        else state.selected.delete(item.path);
      });
      renderItems();
    });
    $("#btn-export-failures").addEventListener("click", () => downloadFailureReport());
    $("#btn-failure-close").addEventListener("click", () => $("#failure-modal").close());
    $("#btn-failure-download").addEventListener("click", () => downloadFailureReport(state.failureReportItems));
    $("#btn-select-all").addEventListener("click", () => {
      const visible = visibleItems();
      const all = visible.every((item) => state.selected.has(item.path));
      visible.forEach((item) => all ? state.selected.delete(item.path) : state.selected.add(item.path));
      renderItems();
    });
    $("#item-filter").addEventListener("input", renderItems);
    $("#only-review").addEventListener("change", renderItems);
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
        renderItems();
        return;
      }
      const mediaTab = event.target.closest("[data-root-media-tab]");
      if (mediaTab) {
        const rootPath = mediaTab.dataset.rootMediaTab;
        state.scanMediaByRoot.set(rootPath, mediaTab.dataset.value);
        state.scanPages.clear();
        renderItems();
        return;
      }
      const searchMode = event.target.closest("[data-root-search-mode]");
      if (searchMode) {
        const rootPath = searchMode.dataset.rootSearchMode;
        state.scanSearchModeByRoot.set(rootPath, searchMode.dataset.value);
        state.scanPages.clear();
        renderItems();
        return;
      }
      const expandButton = event.target.closest("[data-root-expand]");
      if (expandButton) {
        const rootPath = expandButton.dataset.rootExpand;
        const current = state.expandAllByRoot.get(rootPath) || "";
        const collapse = current === "open" || (!current && !anyGroupsCollapsed(rootPath));
        state.expandAllByRoot.set(rootPath, collapse ? "closed" : "open");
        renderItems();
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
        const seasonRow = seasonToggle.closest("tr");
        const rootPath = seasonRow ? (seasonRow.closest("[data-root-results]")?.dataset.rootResults || "") : "";
        state.expandAllByRoot.delete(rootPath);
        const id = seasonToggle.dataset.seasonToggle;
        if (state.collapsedSeasons.has(id)) state.collapsedSeasons.delete(id);
        else state.collapsedSeasons.add(id);
        renderItems();
        return;
      }
      const seasonAction = event.target.closest("[data-season-action]");
      if (seasonAction) {
        const group = state.groups.get(seasonAction.dataset.groupId) || [];
        const season = Number(seasonAction.dataset.season);
        const paths = group.filter((item) => effectiveSeason(item) === season).map((item) => item.path);
        if (!paths.length) return;
        state.matchGroupPaths = paths;
        state.matchScope = "season";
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
            reprobePaths(group.filter((item) => item.error).map((item) => item.path))
              .catch((error) => toast(error.message, true));
            return;
          }
          if (groupAction.dataset.groupAction === "plan") {
            const failures = group.flatMap((item) => {
              const missing = requiredMissing(item);
              return missing.length ? [{ item, missing }] : [];
            });
            if (failures.length) {
              showFailureModal(group);
              return;
            }
            state.selected = new Set(group.map((item) => item.path));
            renderItems();
            buildPlan();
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
        const paths = group.filter((item) => {
          const value = item.release && item.release.season != null ? Number(item.release.season) : -1;
          return value === season;
        }).map((item) => item.path);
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
      }
    });
  }

  function setProgress(done, total, message) {
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    if ($("#scan-bar")) $("#scan-bar").style.width = pct + "%";
    if ($("#scan-progress-pct")) $("#scan-progress-pct").textContent = pct + "%";
    if ($("#scan-progress-text")) $("#scan-progress-text").textContent = message || "";
  }

  function renderScanLog() {
    const lines = state.scanTasks.flatMap((task) =>
      (task.logs || []).map((line) => `${task.name} · ${line}`)
    ).slice(-160).reverse();
    state.scanLogText = lines.join("\n");
    if ($("#btn-scan-log")) $("#btn-scan-log").classList.toggle("hidden", !state.scanLogText);
  }

  async function removeScanRoot(path) {
    if (!(await confirmDialog(`从扫描列表删除媒体库？\n${path}\n\n不会删除云盘文件。`, { title: "移除媒体库", okText: "移除", danger: true }))) return;
    try {
      const current = await api("/api/settings");
      state.scanTargets.delete(path);
      const roots = (current.roots || []).filter((root) => root.path !== path);
      const data = await api("/api/settings", { method: "PUT", body: { roots } });
      state.settings = data.settings;
      state.scanRoots.delete(path);
      state.scanModes.delete(path);
      await loadStatus();
      renderStatus();
      toast("媒体库已从扫描列表移除");
    } catch (error) {
      toast(error.message, true);
    }
  }

  function selectedScanRoots() {
    if (!state.status) return [];
    return (state.status.roots || []).filter((root) => state.scanRoots.has(root.path));
  }

  function renderScanTasks() {
    const box = $("#scan-tasks");
    if (!box) return;
    if (!state.scanTasks.length) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = state.scanTasks.map((task) => {
      const pct = task.total > 0 ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
      const status = jobStatusLabel(task.status);
      return `<div class="scan-task">
        <span class="status-pill ${task.status === "done" ? "done" : task.status === "error" ? "error" : ""}">${esc(status)}</span>
        <span class="name" title="${esc(task.path)}">${esc(task.name)} <span class="muted">· ${task.mode === "organize" ? "目录整理" : "原地"}</span></span>
        <span class="bar"><i style="width:${pct}%"></i></span>
        <span class="muted">${task.done || 0}/${task.total || 0}</span>
      </div>${task.error ? `<div class="errtxt" style="font-size:10px">${esc(task.error)}</div>` : ""}`;
    }).join("");
  }

  async function startRootScan(path, autoOrganize, schedulePoll = true, skipConfirm = false) {
    const root = (state.status && state.status.roots || []).find((entry) => entry.path === path);
    if (!root) return toast("媒体库不存在", true);
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    const limit = (state.status && state.status.settings && state.status.settings.max_parallel_scans) || 5;
    if (active.length >= limit) return toast(`最多同时执行 ${limit} 组，请等待已有任务完成`, true);
    const existing = state.scanTasks.find((task) => task.path === path);
    if (existing && ["queued", "running"].includes(existing.status)) return toast("该媒体库正在扫描", true);
    const mode = state.scanModes.get(path) || "organize";
    saveScanConfig();
    if (autoOrganize && mode === "organize" && !state.scanTargets.get(path)) {
      return toast(`请先为 ${root.name} 选择目录整理目标`, true);
    }
    if (autoOrganize && !skipConfirm && !(await confirmDialog(`将扫描 ${root.name} 并按每部电影/电视剧自动整理；信息不完整的分组会跳过。`, { title: "开始自动整理？", okText: "开始整理" }))) return;
    const fast = state.scanFastRoots.has(path);
    const data = await api("/api/scan", {
      method: "POST",
      body: { root: path, fast, mode, auto_organize: autoOrganize, target_root: state.scanTargets.get(path) || null },
    });
    const task = {
      jobId: data.job_id, name: root.name, path, mode, auto: autoOrganize,
      targetRoot: state.scanTargets.get(path) || "",
      status: "queued", done: 0, total: 0, error: "", message: "", logs: [],
    };
    state.scanTasks = state.scanTasks.filter((entry) => entry.path !== path).concat(task);
    state.scanRunning = true;
    renderStatus();
    if (schedulePoll) pollTasks();
  }

  async function startAllRoots(autoOrganize) {
    const roots = (state.status && state.status.roots) || [];
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    const limit = (state.status && state.status.settings && state.status.settings.max_parallel_scans) || 5;
    const slots = Math.max(0, limit - active.length);
    const candidates = roots.filter((root) => !active.some((task) => task.path === root.path));
    if (!slots) return toast(`最多同时执行 ${limit} 组，请等待已有任务完成`, true);
    if (!candidates.length) return toast("没有可启动的媒体库", true);
    if (autoOrganize) {
      const missing = candidates.find((root) => (state.scanModes.get(root.path) || "organize") === "organize" && !state.scanTargets.get(root.path));
      if (missing) return toast(`请先为 ${missing.name} 选择目录整理目标`, true);
      if (!(await confirmDialog(`将启动全部目录（最多 ${limit} 组）并按电影/电视剧自动整理；信息不完整的分组会跳过。`, { title: "全部开始整理？", okText: "全部开始" }))) return;
    }
    const batch = candidates.slice(0, slots);
    for (const root of batch) {
      await startRootScan(root.path, autoOrganize, false, true);
    }
    if (candidates.length > batch.length) toast(`已启动 ${batch.length} 组，其余请等待`);
    pollTasks();
  }

  async function cancelAllRoots() {
    const active = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status) && task.jobId);
    if (!active.length) return toast("没有运行中的任务");
    await Promise.all(active.map((task) => api(`/api/jobs/${task.jobId}/cancel`, { method: "POST", body: {} }).catch(() => null)));
    toast("已请求中断全部任务");
    pollTasks();
  }

  async function startScan(autoOrganize = true) {
    const roots = selectedScanRoots();
    if (!roots.length) { toast("至少选择一个媒体库", true); return; }
    if (autoOrganize) {
      for (const root of roots) {
        const mode = state.scanModes.get(root.path) || "organize";
        if (mode === "organize" && !state.scanTargets.get(root.path)) {
          toast(`请先为 ${root.name} 选择目录整理目标`, true);
          return;
        }
      }
    }
    if (autoOrganize && !(await confirmDialog("将扫描并按每部电影/电视剧自动整理；信息不完整的分组会跳过。", { title: "开始自动整理？", okText: "开始整理" }))) return;
    clearTimeout(state.pollTimer);
    state.items = [];
    state.scan = null;
    state.selected.clear();
    state.overrides.clear();
    state.appliedPaths.clear();
    state.autoStates = {};
    state.autoStats = null;
    state.scanPages = new Map();
    state.scanStatusFilters.clear();
    state.expandAllMode = null;
    state.scanTabsByRoot.clear();
    state.scanMediaByRoot.clear();
    state.scanSearchByRoot.clear();
    state.scanSearchModeByRoot.clear();
    state.expandAllByRoot.clear();
    state.scanTasks = [];
    state.scanLogText = "";
    $("#btn-scan-log").classList.add("hidden");
    $("#scan-results-card").classList.add("hidden");
    $("#scan-progress").classList.remove("hidden");
    setProgress(0, 0, "正在创建扫描任务…");
    state.scanRunning = true;
    const button = $("#btn-scan");
    setBusy(button, true, "扫描中…");
    try {
      const created = await Promise.all(roots.map(async (root) => {
        const mode = state.scanModes.get(root.path) || "organize";
        const data = await api("/api/scan", {
          method: "POST",
          body: { root: root.path, fast: $("#scan-fast").checked, mode, auto_organize: autoOrganize, target_root: state.scanTargets.get(root.path) || null },
        });
        return {
          jobId: data.job_id, name: root.name, path: root.path, mode,
          status: "queued", done: 0, total: 0, error: "",
        };
      }));
      state.scanTasks = created;
      state.jobId = created[0] ? created[0].jobId : null;
      renderScanTasks();
      pollTasks();
    } catch (error) {
      state.scanRunning = false;
      setBusy(button, false);
      $("#scan-progress").classList.add("hidden");
      toast(error.message, true);
    }
  }

  async function pollTasks() {
    const running = state.scanTasks.filter((task) => ["queued", "running"].includes(task.status));
    let partialChanged = false;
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
        if (job.status === "queued" || job.status === "running") {
          const since = task.partialCount || 0;
          const partial = await api(`/api/jobs/${task.jobId}/partial?since=${since}`);
          const fresh = partial.items || [];
          const previousStates = JSON.stringify(task.autoStates || {});
          task.partialItems = (task.partialItems || []).concat(fresh);
          task.partialCount = partial.total || task.partialItems.length;
          task.autoStates = partial.auto_states || {};
          task.itemStates = partial.item_states || {};
          task.scanStage = partial.scan_stage || "";
          if (fresh.length || JSON.stringify(task.autoStates) !== previousStates) partialChanged = true;
        }
      }));
      const done = state.scanTasks.filter((task) => task.status === "done");
      const terminal = state.scanTasks.every((task) => ["done", "error", "cancelled"].includes(task.status));
      const total = state.scanTasks.reduce((sum, task) => sum + (task.total || 0), 0);
      const current = state.scanTasks.reduce((sum, task) => sum + (task.done || 0), 0);
      setProgress(current, total, `扫描 ${done.length}/${state.scanTasks.length} 个媒体库`);
      renderScanTasks();
      renderScanLog();
      if (!terminal) {
        const partialItems = [];
        const seenPartial = new Set();
        for (const task of state.scanTasks) {
          for (const item of task.partialItems || []) {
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
            for (const item of task.partialItems || []) {
              item.autoStatus = (task.itemStates || {})[item.path] || "";
            }
            Object.assign(states, task.autoStates || {});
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
          state.scan = { root: "扫描中", items: partialItems, stats };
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
      const payloads = await Promise.all(done.map((task) => api(`/api/jobs/${task.jobId}/result`)));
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
          task.scanStage = partial.scan_stage || "";
        } catch (_) {}
      }
      state.scan = {
        root: state.scanTasks.map((task) => task.name).join(" + "),
        items,
        stats,
      };
      const auto = state.scanTasks.reduce((acc, task) => {
        const value = (task.result && task.result.auto) || {};
        acc.groups += value.groups || 0; acc.ok += value.ok || 0;
        acc.skipped += value.skipped || 0; acc.failed += value.failed || 0;
        acc.renamed += value.renamed || 0; acc.cleaned += value.cleaned || 0;
        return acc;
      }, { groups: 0, ok: 0, skipped: 0, failed: 0, renamed: 0, cleaned: 0 });
      state.autoStats = auto;
      state.items = items.filter((item) => !state.appliedPaths.has(item.path));
      state.selected.clear();
      setProgress(items.length, items.length, "扫描完成");
      if ($("#scan-progress")) $("#scan-progress").classList.add("hidden");
      state.scanRunning = false;
      if ($("#btn-scan")) setBusy($("#btn-scan"), false);
      renderScan(true);
      loadStatus().catch(() => {});
      if (state.autoStats && state.autoStats.groups) {
        toast(`自动整理：成功 ${state.autoStats.ok} 组，跳过 ${state.autoStats.skipped + state.autoStats.failed} 组，改名 ${state.autoStats.renamed} 项，清理空目录 ${state.autoStats.cleaned}`);
      }
      if (state.autoStats && state.autoStats.groups && failureItems(state.items).length) {
        showFailureModal(state.items);
      }
      if (state.scanTasks.some((task) => task.status !== "done")) {
        toast("部分媒体库扫描失败，请查看任务列表", true);
      }
    } catch (error) {
      state.scanRunning = false;
      if ($("#btn-scan")) setBusy($("#btn-scan"), false);
      if ($("#scan-progress")) $("#scan-progress").classList.add("hidden");
      toast(error.message, true);
    }
  }

  function updateRootProgress() {
    for (const card of $$("[data-root-card]")) {
      const path = card.dataset.rootCard;
      const task = state.scanTasks.find((entry) => entry.path === path);
      if (!task) continue;
      const pct = task.total ? Math.min(100, Math.round((task.done / task.total) * 100)) : 0;
      const discovered = task.discovered || 0;
      const stageText = task.status === "running" && task.scanStage ? activityText(task.scanStage) : "";
      const status = task.error ? "失败" : task.paused ? "已暂停" : task.status === "running" ? `扫描中${stageText ? " · " + stageText : ""} · 已发现 ${discovered}` : task.status === "done" ? "完成" : task.status;
      const statusNode = card.querySelector(".scan-root-status");
      if (statusNode) statusNode.textContent = status;
      const bar = card.querySelector(".root-progress .progress-bar");
      if (bar) bar.style.width = `${pct}%`;
      const meta = card.querySelector(".root-progress .progress-meta");
      if (meta) meta.innerHTML = `<span>${task.total ? `${task.done || 0}/${task.total}` : `已发现 ${discovered} 个视频`}</span><span>${task.total ? `${pct}%` : "枚举中"}</span>`;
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

  function visibleItems() {
    const keyword = ($("#item-filter") ? $("#item-filter").value.trim().toLowerCase() : "");
    const onlyReview = !!($("#only-review") && $("#only-review").checked);
    return state.items.filter((item) => {
      if (onlyReview && item.match) return false;
      if (!keyword) return true;
      const haystack = [
        item.name, item.path, item.proposed,
        item.release && item.release.title,
        item.match && item.match.title,
        item.media && item.media.video && item.media.video.hdr && item.media.video.hdr.label,
      ].join(" ").toLowerCase();
      return haystack.includes(keyword);
    });
  }

  function requiredMissing(item) {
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

  function validateGroups(paths) {
    const selectedKeys = new Set();
    for (const path of paths) {
      const item = state.items.find((row) => row.path === path);
      if (!item) continue;
      selectedKeys.add(`dir:${dirname(item.path)}`);
    }
    const failures = [];
    // A show/movie is validated as a whole; one bad episode blocks the group.
    for (const item of state.items) {
      const key = `dir:${dirname(item.path)}`;
      if (!selectedKeys.has(key)) continue;
      const missing = requiredMissing(item);
      if (missing.length) failures.push({ item, missing });
    }
    return failures;
  }

  // Only statuses that need a human decision belong in the pending tab.
  // Queued/organizing groups are already handled by the confirmation worker.
  const PENDING_STATUSES = new Set(["review", "incomplete", "probe_error", "error"]);

  function groupMediaType(group) {
    const first = group[0] || {};
    return (first.match && first.match.media_type) || (first.release && first.release.media_type) || "movie";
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
    const auto = (state.autoStates || {})[dirname(group[0].path)];
    if (auto && auto.status) return auto.status;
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
    const items = visibleItems();
    state.groups = new Map();
    let index = 0;
    const containers = $$("[data-root-results]");
    for (const container of containers) {
      const rootPath = container.dataset.rootResults;
      const rootItems = items.filter((item) => (item.rootPath || "") === rootPath);
      if (!rootItems.length) {
        container.innerHTML = `<div class="empty root-empty">暂无扫描结果</div>`;
        continue;
      }
      const matched = rootItems.filter((item) => item.match).length;
      const failed = rootItems.length - matched;
      const grouped = new Map();
      for (const item of rootItems) {
        const key = item.match && item.match.tmdb_id
          ? `tmdb:${item.match.tmdb_id}`
          : `dir:${dirname(item.path)}`;
        if (!grouped.has(key)) grouped.set(key, []);
        grouped.get(key).push(item);
      }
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
      const tab = state.scanTabsByRoot.get(rootPath) || "normal";
      const mediaTab = state.scanMediaByRoot.get(rootPath) || "movie";
      const searchedEntries = entries.filter(({ group }) => groupMatchesSearch(group, rootPath));
      const tabEntries = searchedEntries.filter(({ group }) => {
        if ((groupMediaType(group) === "tv") !== (mediaTab === "tv")) return false;
        const pending = PENDING_STATUSES.has(groupStatusFor(group));
        return tab === "pending" ? pending : !pending;
      });
      const statusFilter = state.scanStatusFilters.get(rootPath) || "all";
      const filteredEntries = statusFilter === "all" ? tabEntries : tabEntries.filter(({ group }) => {
        const groupPath = dirname(group[0].path);
        const auto = (state.autoStates || {})[groupPath];
        if (auto && auto.status) return auto.status === statusFilter;
        if (statusFilter === "matched") return group.every((item) => !!item.match);
        if (statusFilter === "review") return group.some((item) => !item.match);
        return false;
      });
      const pageSize = 10;
      const totalPages = Math.max(1, Math.ceil(filteredEntries.length / pageSize));
      const pageKey = `${rootPath}|${tab}|${mediaTab}`;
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
        <button class="btn tiny ghost" data-scan-page="${esc(rootPath)}" data-scan-tab-page="${tab}" data-scan-media-page="${mediaTab}" data-delta="-1" ${page === 0 ? "disabled" : ""}>上一页</button>
        <span>第 ${page + 1} / ${totalPages} 页 · 共 ${filteredEntries.length} 组</span>
        <button class="btn tiny ghost" data-scan-page="${esc(rootPath)}" data-scan-tab-page="${tab}" data-scan-media-page="${mediaTab}" data-delta="1" ${page >= totalPages - 1 ? "disabled" : ""}>下一页</button>
      </div>` : "";
      container.innerHTML = `
        <div class="root-results-head">
          <div class="chips">
            <span class="chip">共<strong>${rootItems.length}</strong></span>
            <span class="chip ok">已匹配<strong>${matched}</strong></span>
            ${failed ? `<span class="chip warn">未匹配<strong>${failed}</strong></span>` : ""}
          </div>
          <div class="inline-actions">
            <select data-scan-status-filter="${esc(rootPath)}" class="input short">
              <option value="all" ${statusFilter === "all" ? "selected" : ""}>全部状态</option>
              <option value="review" ${statusFilter === "review" ? "selected" : ""}>待确认</option>
              <option value="matched" ${statusFilter === "matched" ? "selected" : ""}>已匹配</option>
              <option value="queued" ${statusFilter === "queued" ? "selected" : ""}>已确认待整理</option>
              <option value="organizing" ${statusFilter === "organizing" ? "selected" : ""}>整理中</option>
              <option value="done" ${statusFilter === "done" ? "selected" : ""}>已整理</option>
              <option value="incomplete" ${statusFilter === "incomplete" ? "selected" : ""}>待补全</option>
              <option value="probe_error" ${statusFilter === "probe_error" ? "selected" : ""}>探测异常</option>
              <option value="skipped" ${statusFilter === "skipped" ? "selected" : ""}>已跳过</option>
              <option value="error" ${statusFilter === "error" ? "selected" : ""}>整理失败</option>
            </select>
            <select data-scan-sort="${esc(rootPath)}" class="input short">
              <option value="seen_desc" ${sort === "seen_desc" ? "selected" : ""}>识别时间倒序</option>
              <option value="seen_asc" ${sort === "seen_asc" ? "selected" : ""}>识别时间正序</option>
              <option value="mtime_desc" ${sort === "mtime_desc" ? "selected" : ""}>修改时间倒序</option>
              <option value="name" ${sort === "name" ? "selected" : ""}>名称</option>
            </select>
            <button class="btn tiny ghost" data-root-export="${esc(rootPath)}">导出失败 TXT</button>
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
        const seasonItems = group.filter((item) => effectiveSeason(item) === season);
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

  function activityText(stage) {
    return ({ probing: "正在探测", recognizing: "正在识别", organizing: "正在整理" })[stage] || "";
  }

  function statusText(status) {
    return ({
      organizing: "整理中", queued: "已确认待整理", done: "已整理", skipped: "已跳过", review: "待确认", incomplete: "待补全", probe_error: "探测异常", error: "整理失败",
      recognized: "已识别", probing: "探测中", recognizing: "识别中",
    })[status] || status || "";
  }

  function groupCollapsed(key, autoCollapsed, rootPath = "") {
    const expandMode = state.expandAllByRoot.get(rootPath) || "";
    if (expandMode === "open") return false;
    if (expandMode === "closed") return true;
    if (state.expandedGroups.has(key)) return false;
    if (state.collapsedGroups.has(key)) return true;
    return !!autoCollapsed;
  }

  function toggleGroupCollapse(key, autoCollapsed, rootPath = "") {
    state.expandAllByRoot.delete(rootPath);
    if (groupCollapsed(key, autoCollapsed, rootPath)) {
      state.collapsedGroups.delete(key);
      state.expandedGroups.add(key);
    } else {
      state.expandedGroups.delete(key);
      state.collapsedGroups.add(key);
    }
    renderItems();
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
    const type = match?.media_type === "tv" ? "电视剧" : match?.media_type === "movie" ? "电影" : (release.media_type === "tv" ? "电视剧" : "电影");
    const missingFields = Array.from(new Set(group.flatMap((item) => requiredMissing(item))));
    const score = match ? (missingFields.length ? "字段缺失" : Math.round((match.score || 0) * 100) + "%") : "";
    const poster = match && match.poster_url
      ? `<img class="tmdb-poster group-poster" loading="eager" src="${esc(posterSrc(match.poster_url, "w92"))}" onerror="this.onerror=null;this.src='${esc(match.poster_url)}'" alt="">`
      : `<div class="tmdb-poster group-poster"></div>`;
    const bestAudio = (media.audios || [])[media.best_audio_index] || (media.audios || [])[0] || {};
    const badges = [];
    // Keep this order aligned with the default template fields.
    if (sourceLabel(release)) badges.push(`<span class="badge src" title="片源，仅展示">${esc(sourceLabel(release))}</span>`);
    if (video.resolution) badges.push(`<span class="badge res">${esc(video.resolution)}</span>`);
    if (video.codec_short || video.codec) badges.push(`<span class="badge codec">${esc(video.codec_short || video.codec)}</span>`);
    if (hdr.display) badges.push(`<span class="badge ${hdr.dolby_vision ? "dv" : "hdr"}">${esc(hdr.display)}</span>`);
    if (video.bit_depth) badges.push(`<span class="badge">${esc(video.bit_depth)}bit</span>`);
    if (video.fps_text || video.fps) badges.push(`<span class="badge">${esc(fpsTag(video.fps_text || video.fps))}</span>`);
    if (bestAudio.label) badges.push(`<span class="badge audio">${esc(bestAudio.label)}</span>`);
    if (match && (match.platforms || []).length) badges.push(`<span class="badge web" title="TMDB 播放平台">${esc(match.platforms.join(" / "))}</span>`);
    if (media.container) badges.push(`<span class="badge">${esc(media.container)}</span>`);
    if (missingFields.length) badges.push(`<span class="badge err" title="${esc(missingFields.join("、"))}">缺 ${esc(missingFields.join("/"))}</span>`);
    const matchLine = match
      ? `${type} · ${year || "年份未知"} <span class="score">${score}</span>`
      : candidates.length
        ? `待确认 · ${esc(candidates[0].title || "")} 等 ${candidates.length} 个候选`
        : "未匹配 · 可手动搜索";
    // Movies stay expanded: one movie can have multiple versions/files.
    const autoCollapsed = !!(type === "电视剧" && match && !missingFields.length && (match.score || 0) >= 0.999);
    const rootPath = representative.rootPath || "";
    const probing = group.some((item) => state.reprobePaths.has(item.path));
    const collapsed = groupCollapsed(key, autoCollapsed, rootPath);
    const autoState = state.autoStates[dirname(representative.path)] || null;

    // Group seasons once: the header badge and the expanded body must agree.
    const seasons = new Map();
    if (type === "电视剧") {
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
    const seasonText = type === "电视剧"
      ? (namedSeasonCount
        ? `${namedSeasonCount} 季${hasUnknownSeason ? " + 未分季" : ""}`
        : "未分季")
      : "";
    const countText = `${group.length} 个文件`;
    let fileRows = "";
    if (!collapsed) {
      if (type === "电视剧") {
        for (const [season, seasonItems] of orderedSeasons) {
          const seasonId = `${id}:s${season}`;
          const rootExpand = state.expandAllByRoot.get(rootPath) || "";
          const seasonCollapsed = rootExpand === "closed" ? true
            : rootExpand === "open" ? false
            : state.collapsedSeasons.has(seasonId);
          const label = season >= 0 ? `Season ${season}` : "未分季";
          fileRows += `<tr class="season-head" data-season-id="${seasonId}" data-group-id="${id}" data-season="${season}">
            <td colspan="8">
              <button class="season-toggle" data-season-toggle="${seasonId}">${seasonCollapsed ? "▸" : "▾"} ${esc(label)}</button>
              <input type="checkbox" data-season-select aria-label="选择 ${esc(label)}" class="season-check">
              <span class="badge group-file-count">${seasonItems.length} 个文件</span>
              <span class="season-actions">
                <button class="btn tiny ghost" data-season-action="match" data-group-id="${id}" data-season="${season}">匹配本季</button>
                <button class="btn tiny ghost" data-season-action="media" data-group-id="${id}" data-season="${season}">信息</button>
              </span>
            </td>
          </tr>`;
          if (!seasonCollapsed) fileRows += seasonItems.map((item) => fileRow(item, true, alt)).join("");
        }
      } else {
        fileRows = group.map((item) => fileRow(item, false, alt, true)).join("");
      }
    }
    return `<tbody class="media-block${alt ? " alt" : ""}"><tr class="media-group-head" data-group-id="${id}" data-group-key="${esc(key)}" data-root="${esc(rootPath)}" data-auto-collapsed="${autoCollapsed ? "1" : "0"}">
      <td colspan="8">
        <div class="media-group-head-inner">
          <button class="group-collapse" data-group-toggle title="${collapsed ? "展开" : "收起"}">${collapsed ? "▸" : "▾"}</button>
          <input type="checkbox" data-group-select aria-label="选择本组">
          ${poster}
          <div class="media-group-main">
            <div class="group-title copyable" data-copy="${esc(title)}" data-copy-label="标题" title="点击复制标题">${esc(title)}${match && match.tmdb_id ? `<span class="group-tmdb-id copyable" data-copy="${match.tmdb_id}" data-copy-label="TMDB ID" title="点击复制 TMDB ID">TMDB ${match.tmdb_id}</span>` : ""}<span class="badge group-file-count">${seasonText ? `${esc(seasonText)} · ` : ""}${countText}</span></div>
            <div class="group-meta">${matchLine}</div>
            <div class="group-path copyable" data-copy="${esc(groupPath)}" data-copy-label="路径" title="点击复制路径">${esc(groupPath)}</div>
            <div class="badge-row">${badges.join("")}${autoState ? `<span class="badge status ${esc(autoState.status)}">${statusText(autoState.status)}</span>` : (!representative.error ? "" : `<span class="badge err">探测异常</span>`)}</div>
          </div>
          <div class="group-actions">
            ${group.some((item) => item.error) ? `<button class="btn tiny ghost" data-group-action="reprobe" ${state.reprobeBusy ? "disabled" : ""}>${probing ? "探测中…" : "重新探测"}</button>` : ""}
            <button class="btn tiny ghost" data-group-action="match">${type === "电视剧" ? "整剧匹配" : "匹配"}</button>
            <button class="btn tiny ghost" data-group-action="media">信息</button>
          </div>
        </div>
      </td>
    </tr>` + fileRows + `</tbody>`;
  }

  function fileRow(item, seasonFile = false, alt = false, hideActions = false) {
    const selected = state.selected.has(item.path);
    const newName = item.proposed || "";
    const same = newName === item.name;
    const oldDir = dirname(item.path);
    const newDir = item.proposed_folder || (newName ? oldDir : "");
    return `<tr class="group-file ${seasonFile ? "season-file" : ""}${alt ? " alt" : ""}" data-path="${esc(item.path)}">
      <td class="col-check"><input type="checkbox" data-select ${selected ? "checked" : ""}></td>
      <td colspan="6">
        <div class="file-lines">
          <div class="file-name-line old"><span class="fl-label">原文件名：</span><span class="copyable" data-copy="${esc(item.name)}" data-copy-label="原文件名" title="点击复制原文件名">${esc(item.name)}</span>${item.autoStatus && item.autoStatus !== "recognized" ? `<span class="file-status ${esc(item.autoStatus)}">${statusText(item.autoStatus)}</span>` : ""}</div>
          <div class="file-name-line new ${same ? "same" : ""}"><span class="fl-label">新文件名：</span>${newName ? `<span class="copyable" data-copy="${esc(newName)}" data-copy-label="新文件名" title="点击复制新文件名">${esc(newName)}</span>` : `<span class="muted">需要 TMDB 匹配</span>`}</div>
          <div class="file-target-line"><span class="fl-label">新目录：</span>${newDir ? `<span class="copyable" data-copy="${esc(newDir)}" data-copy-label="新目录" title="点击复制新目录">${esc(newDir)}</span>` : `<span class="muted">待定</span>`}</div>
          <div class="file-path-line"><span class="fl-label">原目录：</span><span class="copyable" data-copy="${esc(oldDir)}" data-copy-label="原目录" title="点击复制原目录">${esc(oldDir)}</span><span class="file-time">${item.mtime ? fmtDate(item.mtime) : ""}</span></div>
        </div>
      </td>
      <td class="col-act">${hideActions ? "" : `${item.error ? `<button class="btn ghost" data-action="reprobe" ${state.reprobeBusy ? "disabled" : ""}>${state.reprobePaths.has(item.path) ? "探测中…" : "重探"}</button>` : ""}<button class="btn ghost" data-action="match">匹配</button><button class="btn ghost" data-action="media">信息</button>`}</td>
    </tr>`;
  }

  function rowHtml(item) {
    const media = item.media || {};
    const video = media.video || {};
    const hdr = video.hdr || {};
    const best = (media.audios || [])[media.best_audio_index] || (media.audios || [])[0] || {};
    const hasVividTrack = (media.audios || []).some((audio) => audio.audio_vivid);
    const release = item.release || {};
    const match = item.match;
    const candidates = item.candidates || [];
    const selected = state.selected.has(item.path);
    const override = state.overrides.get(item.path);
    const episode = release.episode ? `S${String(release.season || 1).padStart(2, "0")}E${String(release.episode).padStart(2, "0")}` : "";
    const same = item.proposed === item.name;

    const badges = [];
    if (video.resolution) badges.push(`<span class="badge res">${esc(video.resolution)}</span>`);
    if (video.codec_short || video.codec) badges.push(`<span class="badge codec">${esc(video.codec_short || video.codec)}</span>`);
    if (sourceLabel(release)) badges.push(`<span class="badge src" title="片源，仅展示">${esc(sourceLabel(release))}</span>`);
    if (hdr.display) badges.push(`<span class="badge ${hdr.dolby_vision ? "dv" : "hdr"}">${esc(hdr.display)}</span>`);
    if (best.label) badges.push(`<span class="badge audio">${esc(best.label)}</span>`);
    if (media.audio_vivid && !hasVividTrack) badges.push(`<span class="badge audio">Audio Vivid</span>`);
    if (video.fps_text || video.fps) badges.push(`<span class="badge">${esc(fpsTag(video.fps_text || video.fps))}</span>`);
    if (sourceLabel(release)) badges.push(`<span class="badge src" title="仅展示，不参与命名">${esc(sourceLabel(release))}</span>`);
    if (media.container) badges.push(`<span class="badge">${esc(media.container)}</span>`);
    if (missingFields.length) badges.push(`<span class="badge err" title="${esc(missingFields.join("、"))}">缺 ${esc(missingFields.join("/"))}</span>`);
    if (item.error) badges.push(`<span class="badge err">!</span>`);

    let tmdb;
    if (match) {
      tmdb = `<div class="tmdb-cell">
        ${match.poster_url ? `<img class="tmdb-poster" loading="lazy" src="${esc(posterSrc(match.poster_url, "w92"))}" alt="">` : `<div class="tmdb-poster"></div>`}
        <div><div class="tt">${esc(match.title || "—")}</div><div class="ty">${esc(match.media_type === "tv" ? "电视剧" : "电影")} · ${match.year || "—"} <span class="score">${Math.round((match.score || 0) * 100)}%</span></div></div>
      </div>`;
    } else if (candidates.length) {
      tmdb = `<div class="tmdb-cell"><div><div class="tt">待确认</div><div class="ty">${esc(candidates[0].title || "")} 等 ${candidates.length} 个候选</div></div></div>`;
    } else {
      tmdb = `<div class="tmdb-cell"><div><div class="tt muted">未匹配</div><div class="ty">${override ? "已手动指定" : "可手动搜索"}</div></div></div>`;
    }

    return `<tr data-path="${esc(item.path)}">
      <td class="col-check"><input type="checkbox" data-select ${selected ? "checked" : ""}></td>
      <td class="file-cell">
        <div class="fn">${esc(item.name)}</div>
        <div class="fp">${esc(dirname(item.path))}</div>
        <div class="badge-row">${badges.join("")}</div>
      </td>
      <td class="ident">
        <div class="t">${esc((override && override.title) || release.title || "—")}</div>
        <div class="m">${release.year || "—"} ${episode ? " · " + episode : ""} ${release.group ? " · " + esc(release.group) : ""}</div>
      </td>
      <td class="col-media"><div class="ident"><div class="t">${esc(video.codec_short || video.codec || "—")} ${video.bit_depth ? video.bit_depth + "bit" : ""}</div><div class="m">${video.width || "?"}×${video.height || "?"} · ${best.codec_display || (media.audio_vivid ? "Audio Vivid" : "无音轨")}</div></div></td>
      <td>${tmdb}</td>
      <td class="col-new"><div class="new-name ${same ? "same" : ""}">${item.proposed ? esc(item.proposed) : `<span class="muted">需要 TMDB 匹配</span>`}</div></td>
      <td class="col-act"><div class="row-actions">
        <button class="btn ghost" data-action="match">匹配</button>
        <button class="btn ghost" data-action="media">信息</button>
      </div></td>
    </tr>`;
  }

  function updateSelection() {
    const count = $("#selected-count");
    if (count) count.textContent = state.selected.size;
    const bytes = state.items.filter((item) => state.selected.has(item.path)).reduce((sum, item) => sum + (item.size || 0), 0);
    const media = $("#selected-media");
    if (media) media.textContent = state.selected.size ? `· ${fmtSize(bytes)}` : "";
    const planButton = $("#btn-plan");
    if (planButton) planButton.disabled = state.selected.size === 0 || state.scanRunning;
    const visible = visibleItems();
    const all = visible.length > 0 && visible.every((item) => state.selected.has(item.path));
    $("#check-all").checked = all;
  }

  function renderMatchFailures() {
    const failures = state.items.filter((item) => !item.match);
    const box = $("#match-failures");
    if (!box) return;
    if (!failures.length) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    $("#match-fail-summary").textContent = `共 ${failures.length} 个文件`;
    $("#match-failure-list").innerHTML = failures.slice(0, 100).map((item) => {
      const reason = item.match_error || item.error || "没有 TMDB 匹配";
      return `<div class="match-failure-row">
        <div style="min-width:0">
          <div class="mf-name">${esc(item.name)}</div>
          <div class="mf-path">${esc(dirname(item.path))}</div>
          <div class="mf-reason">${esc(reason)}</div>
        </div>
        <button class="btn tiny ghost" data-rematch-path="${esc(item.path)}">重新识别</button>
      </div>`;
    }).join("") + (failures.length > 100 ? `<div class="hint">仅显示前 100 个，另有 ${failures.length - 100} 个</div>` : "");
  }

  async function rematchAll() {
    const failures = state.items.filter((item) => !item.match);
    if (!failures.length) return;
    const button = $("#btn-rematch-all");
    setBusy(button, true, "识别中…");
    try {
      const data = await api("/api/rematch", {
        method: "POST",
        body: { paths: failures.map((item) => item.path) },
      });
      let ok = 0;
      for (const result of data.results || []) {
        const item = state.items.find((row) => row.path === result.path);
        if (!item) continue;
        item.match = result.match || null;
        item.candidates = result.candidates || [];
        item.match_error = result.match_error || "";
        if (item.match) {
          ok += 1;
          state.overrides.delete(item.path);
        }
      }
      renderItems();
      toast(`重新识别完成：成功 ${ok}，仍失败 ${failures.length - ok}`);
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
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

  function fillManualFields(manual, item) {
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
    state.matchAuto = auto;
    for (const [id, key] of MANUAL_FIELDS) {
      const value = (manual && manual[key]) || auto[key] || "";
      if (id === "match-audio") {
        $("#" + id).value = value;
      } else if (value) {
        ensureSelectValue(id, value);
      } else {
        $("#" + id).value = "";
      }
    }
  }

  function readManualFields() {
    const manual = {};
    const auto = state.matchAuto || {};
    for (const [id, key] of MANUAL_FIELDS) {
      const value = $("#" + id).value.trim();
      if (value && value !== (auto[key] || "")) manual[key] = value;
    }
    return manual;
  }

  function openMatch(path) {
    const item = state.items.find((row) => row.path === path);
    if (!item) return;
    if (!state.matchGroupPaths) state.matchGroupPaths = null;
    state.matchPath = path;
    state.matchChoice = null;
    const release = item.release || {};
    const override = state.overrides.get(path) || {};
    const match = item.match || {};
    const editedTargetCount = (state.matchGroupPaths || [path]).length;
    $("#match-title").textContent = item.name;
    $("#match-tmdb-id").value = match.tmdb_id || override.tmdb_id || "";
    $("#match-query").value = override.title || match.title || release.title || "";
    $("#match-type").value = override.media_type || match.media_type || release.media_type || "movie";
    $("#match-year").value = override.year || match.year || release.year || "";
    const showScope = state.matchScope === "show";
    const seasonScope = state.matchScope === "season";
    const groupLabel = (match.media_type || release.media_type) === "tv" ? "整剧匹配" : "本组匹配";
    $("#match-scope").textContent = showScope
      ? `${groupLabel} · ${editedTargetCount} 个文件`
      : seasonScope
        ? `单季匹配 · Season ${override.season || release.season || "?"} · ${editedTargetCount} 个文件`
        : "单文件匹配";
    $("#match-season").value = override.season || release.season || "";
    $("#match-episode").value = override.episode || release.episode || "";
    $("#match-season").closest(".field").classList.toggle("hidden", showScope);
    $("#match-episode").closest(".field").classList.toggle("hidden", showScope || seasonScope);
    $("#match-title-override").value = override.title || "";
    fillManualFields(override.manual || {}, item);
    $("#match-results").innerHTML = "";
    $("#match-selected").classList.add("hidden");
    $("#match-modal").showModal();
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
        const row = state.items.find((entry) => entry.path === path);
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
    const failedPaths = new Set(state.items.filter((item) => item.error).map((item) => dirname(item.path)));
    for (const groupKey of Object.keys(state.autoStates || {})) {
      if (!failedPaths.has(groupKey)) delete state.autoStates[groupKey];
    }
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

  async function queueConfirmedGroup(paths) {
    const first = state.items.find((row) => row.path === paths[0]);
    if (!first) return "noop";
    const task = state.scanTasks.find((entry) =>
      entry.path === first.rootPath && ["queued", "running"].includes(entry.status));
    const groupKey = dirname(paths[0]);
    const items = paths.map((path) => {
      const row = state.items.find((entry) => entry.path === path) || {};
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
      state.autoStates[groupKey] = { status, total: paths.length };
      paths.forEach((path) => {
        const row = state.items.find((entry) => entry.path === path);
        if (row) row.autoStatus = status;
      });
      renderItems();
    };

    mark("queued");

    if (task && task.auto) {
      try {
        await api(`/api/jobs/${task.jobId}/queue`, { method: "POST", body: { items } });
        mark("queued");
        toast("已确认，加入整理队列");
        return "queued";
      } catch (error) {
        // The scan may have just finished; fall through to a direct group apply.
        if (/已在整理队列|已整理/.test(error.message || "")) {
          toast("该分组已在整理队列或已整理");
          return "queued";
        }
        if (!/扫描任务已结束|已结束/.test(error.message || "")) {
          mark("error");
          toast("加入整理队列失败：" + error.message, true);
          return "error";
        }
      }
    }

    if (items.some((item) => item.mode === "organize") && !targetRoot) {
      mark("error");
      toast("目录整理需要先选择目标目录", true);
      return "error";
    }
    mark("organizing");
    try {
      const data = await api("/api/groups/apply", {
        method: "POST",
        body: { items, target_root: targetRoot || null },
      });
      if (!data.ok) {
        mark(data.reason === "incomplete" ? "incomplete" : "error");
        toast(data.reason === "incomplete" ? "信息不完整，请补全必要字段" : "整理未执行", true);
        return "error";
      }
      mark("done");
      const renamed = new Set((data.result?.results || []).filter((r) => r.result === "renamed").map((r) => r.source));
      if (renamed.size) {
        renamed.forEach((path) => state.overrides.delete(path));
        state.items = state.items.filter((item) => !renamed.has(item.path));
        renderItems();
      }
      toast("已确认并完成整理");
      return "queued";
    } catch (error) {
      mark("error");
      toast("整理失败：" + error.message, true);
      return "error";
    }
  }

  async function saveMatch() {
    const path = state.matchPath;
    if (!path) return;
    const editedTargets = state.matchGroupPaths ? [...state.matchGroupPaths] : [path];
    const item = state.items.find((row) => row.path === path);
    const season = $("#match-season").value;
    const episode = $("#match-episode").value;
    const titleOverride = $("#match-title-override").value.trim();
    const type = $("#match-type").value;
    const year = $("#match-year").value;
    const manual = readManualFields();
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
      const targets = state.matchGroupPaths || [path];
      const scope = state.matchScope || (targets.length > 1 ? "show" : "file");
      const seasonScope = scope === "season";
      const showScope = scope === "show";
      for (const target of targets) {
        const row = state.items.find((entry) => entry.path === target);
        const existing = state.overrides.get(target) || {};
        state.overrides.set(target, {
          ...existing,
          tmdb_id: candidate.tmdb_id,
          media_type: candidate.media_type,
          title: titleOverride || undefined,
          year: candidate.year || (year ? Number(year) : undefined),
          season: seasonScope
            ? (season === "" ? undefined : Number(season))
            : (showScope ? existing.season : (season === "" ? undefined : Number(season))),
          episode: showScope || seasonScope
            ? existing.episode
            : (episode === "" ? undefined : Number(episode)),
          manual,
        });
        if (row) {
          row.match = { ...candidate, title: titleOverride || candidate.title, score: 1 };
          row.match_error = "";
        }
      }
      await Promise.all(targets.map((target) => refreshProposed(state.items.find((entry) => entry.path === target))));
      queueResult = await queueConfirmedGroup(editedTargets);
      state.matchGroupPaths = null;
    } else {
      const hasEdits = titleOverride || season !== "" || episode !== "" || year !== "" || Object.keys(manual).length;
      const targets = editedTargets;
      const scope = state.matchScope || (targets.length > 1 ? "show" : "file");
      const seasonScope = scope === "season";
      const showScope = scope === "show";
      if (hasEdits) {
        for (const target of targets) {
          const existing = state.overrides.get(target) || {};
          state.overrides.set(target, {
            ...existing,
            media_type: type,
            title: titleOverride || undefined,
            year: year ? Number(year) : undefined,
            season: seasonScope
              ? (season === "" ? undefined : Number(season))
              : (showScope ? existing.season : (season === "" ? undefined : Number(season))),
            episode: showScope || seasonScope
              ? existing.episode
              : (episode === "" ? undefined : Number(episode)),
            manual,
          });
        }
      } else {
        targets.forEach((target) => state.overrides.delete(target));
      }
      await Promise.all(targets.map((target) => refreshProposed(state.items.find((entry) => entry.path === target))));
      queueResult = await queueConfirmedGroup(editedTargets);
    }
    state.matchGroupPaths = null;
    state.matchScope = "file";
    $("#match-modal").close();
    if (state.selected.size === 0) {
      for (const target of editedTargets) state.selected.add(target);
    }
    renderItems();
    updateSelection();
    if (queueResult === "noop") toast("匹配已更新");
  }

  // ------------------------------------------------------------------ plan
  function planItemsFor(paths) {
    return paths.map((path) => {
      const item = state.items.find((row) => row.path === path) || {};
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
      const item = state.items.find((row) => row.path === path);
      if (!item) continue;
      const match = item.match || {};
      const key = match.tmdb_id ? `tmdb:${match.tmdb_id}` : `dir:${dirname(item.path)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(path);
    }
    return Array.from(groups.values());
  }

  function setDirectProgress(done, total, text) {
    const wrap = $("#direct-progress");
    wrap.classList.remove("hidden");
    const pct = total ? Math.round((done / total) * 100) : 0;
    $("#direct-bar").style.width = `${pct}%`;
    $("#direct-pct").textContent = `${pct}%`;
    $("#direct-text").textContent = text;
  }

  async function buildPlan() {
    const paths = Array.from(state.selected);
    if (!paths.length) return;
    const groups = selectedGroups(paths);
    const failedItems = [];
    const failedPaths = new Set();
    if (itemsNeedTarget(planItemsFor(paths)) && !state.scanTargetRoot) {
      toast("目录整理模式需要先选择目标目录", true);
      $("#scan-target-field").classList.remove("hidden");
      return;
    }
    if (!(await confirmDialog(`将按 ${groups.length} 组（电影/电视剧）直接整理，共 ${paths.length} 个文件。`, { title: "确认直接整理？", okText: "开始整理" }))) return;
    const button = $("#btn-plan");
    setBusy(button, true, "整理中…");
    let renamed = 0;
    let errors = 0;
    let conflicts = 0;
    let cleaned = 0;
    let groupErrors = 0;
    try {
      for (let index = 0; index < groups.length; index += 1) {
        const groupPaths = groups[index];
        const first = state.items.find((row) => row.path === groupPaths[0]) || {};
        const label = (first.match && first.match.title) || basename(dirname(groupPaths[0]));
        setDirectProgress(index, groups.length, `正在处理 ${index + 1}/${groups.length}：${label}`);
        const groupFailures = validateGroups(groupPaths);
        if (groupFailures.length) {
          groupErrors += 1;
          for (const entry of groupFailures) {
            if (!failedPaths.has(entry.item.path)) {
              failedPaths.add(entry.item.path);
              failedItems.push(entry.item);
            }
          }
          setDirectProgress(index + 1, groups.length, `已跳过 ${index + 1}/${groups.length}：${label}`);
          continue;
        }
        try {
          const plan = await api("/api/plan", {
            method: "POST",
            body: { items: planItemsFor(groupPaths), target_root: state.scanTargetRoot || null },
          });
          const okOps = (plan.ops || []).filter((op) => op.status === "ok");
          if (!okOps.length) {
            groupErrors += 1;
            setDirectProgress(index + 1, groups.length, `已跳过 ${index + 1}/${groups.length}：${label}`);
            continue;
          }
          const result = await api("/api/apply", {
            method: "POST",
            body: {
              plan_id: plan.id,
              sources: okOps.map((op) => op.source),
              dry_run: false,
              confirm: true,
            },
          });
          const summary = result.summary || {};
          renamed += summary.renamed || 0;
          errors += summary.error || 0;
          conflicts += summary.conflict || 0;
          cleaned += (result.cleaned_dirs || []).length;
          const changed = new Set((result.results || []).filter((r) => r.result === "renamed").map((r) => r.source));
          changed.forEach((path) => { state.appliedPaths.add(path); state.overrides.delete(path); });
          state.items = state.items.filter((item) => !changed.has(item.path));
        } catch (error) {
          groupErrors += 1;
        }
        setDirectProgress(index + 1, groups.length, `已完成 ${index + 1}/${groups.length}`);
      }
    } finally {
      setBusy(button, false);
      state.selected.clear();
      renderItems();
      updateSelection();
      loadStatus().catch(() => {});
    }
    toast(`整理完成：成功 ${renamed}，失败 ${errors}，冲突 ${conflicts}，清理空目录 ${cleaned}${groupErrors ? `，${groupErrors} 组跳过` : ""}`);
    setDirectProgress(groups.length, groups.length, "整理完成");
    if (failedItems.length) {
      showFailureModal(failedItems);
    }
    setTimeout(() => $("#direct-progress").classList.add("hidden"), 1600);
  }

  function itemsNeedTarget(items) {
    return items.some((item) => item.mode === "organize");
  }

  function renderPlan(plan) {
    const summary = plan.summary || {};
    const planMode = plan.settings && plan.settings.rename_mode;
    const mode = planMode === "mixed" ? "混合模式" : planMode === "organize" ? "目录整理" : "原地重命名";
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
    const rows = (plan.ops || []).map((op) => {
      const statusClass = op.status === "ok" ? "done" : op.status === "conflict" ? "error" : "undone";
      return `<tr>
        <td>${esc(kindLabel(op.kind))}${op.mode ? `<div class="muted" style="font-size:10px">${op.mode === "organize" ? "目录整理" : "原地"}</div>` : ""}</td>
        <td class="src" title="${esc(op.source)}">${esc(basename(op.source))}</td>
        <td class="dst" title="${esc(op.target)}">${esc(basename(op.target))}<div class="muted" style="font-size:10px">${esc(dirname(op.target))}</div></td>
        <td><span class="status-pill ${statusClass}">${esc(resultLabel(op.status))}</span>${op.reason ? `<div class="errtxt" style="font-size:10px">${esc(op.reason)}</div>` : ""}</td>
      </tr>`;
    }).join("");
    $("#plan-body").innerHTML = rows || `<tr><td colspan="4"><div class="empty">没有可执行的操作。</div></td></tr>`;
    state.planPreviewed = false;
    $("#plan-confirm").checked = false;
    $("#plan-confirm").disabled = true;
    $("#btn-dry-run").disabled = false;
    $("#btn-apply").disabled = true;
    $("#apply-results").innerHTML = `<div class="hint">先点“预览（不改盘）”核对当前名称 → 新名称；预览完成后才能勾选确认并执行。</div>`;
  }

  async function runApply(dryRun) {
    if (!state.plan) return;
    if (!dryRun && !state.planPreviewed) {
      toast("请先点“预览（不改盘）”，确认名称无误", true);
      return;
    }
    if (!dryRun && !$("#plan-confirm").checked) {
      toast("请先勾选确认项", true);
      return;
    }
    const sources = Array.from(state.selected);
    const buttons = [$("#btn-dry-run"), $("#btn-apply")];
    buttons.forEach((button) => { button.disabled = true; });
    const original = $("#btn-apply").textContent;
    $("#btn-apply").textContent = dryRun ? "预览中…" : "执行中…";
    try {
      const result = await api("/api/apply", {
        method: "POST",
        body: {
          plan_id: state.plan.id,
          sources,
          dry_run: dryRun,
          confirm: !dryRun,
        },
      });
      if (dryRun) {
        state.planPreviewed = true;
        $("#plan-confirm").disabled = false;
      }
      renderApply(result, dryRun);
      if (!dryRun && result.summary.renamed > 0) {
        toast(`已改名 ${result.summary.renamed} 项`);
        loadStatus().catch(() => {});
        const renamed = new Set((result.results || []).filter((r) => r.result === "renamed").map((r) => r.source));
        state.items = state.items.filter((item) => !renamed.has(item.path));
        state.selected.clear();
        renamed.forEach((path) => state.overrides.delete(path));
        renderItems();
      }
    } catch (error) {
      toast(error.message, true);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
      $("#btn-apply").textContent = original;
      $("#btn-dry-run").disabled = false;
      $("#btn-apply").disabled = dryRun
        ? (!state.planPreviewed || !((state.plan && state.plan.summary.ok) > 0))
        : !((state.plan && state.plan.summary.ok) > 0);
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
        <div class="result-item"><div class="st ${esc(row.result)}">${esc(resultLabel(row.result))}</div>
        <div>${esc(basename(row.target))}${row.error ? `<div class="errtxt">${esc(row.error)}</div>` : ""}</div></div>`).join("") || `<div class="empty">没有结果</div>`}</div>
      ${dryRun ? `<div class="hint" style="margin-top:10px">这是预览，没有对云盘做任何修改。核对无误后勾选下方“我已确认”，再点“执行改名”。</div>` : ""}`;
  }

  // ------------------------------------------------------------------ media
  async function openMedia(path) {
    const item = state.items.find((row) => row.path === path);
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
    const badges = [];
    if (video.resolution) badges.push(`<span class="badge res">${esc(video.resolution)}</span>`);
    if (video.codec_short || video.codec) badges.push(`<span class="badge codec">${esc(video.codec_short || video.codec)}</span>`);
    if (sourceLabel(release)) badges.push(`<span class="badge src" title="片源，仅展示">${esc(sourceLabel(release))}</span>`);
    if (hdr.display) badges.push(`<span class="badge ${dv.profile ? "dv" : "hdr"}">${esc(hdr.display)}</span>`);
    if (best && best.label) badges.push(`<span class="badge audio">${esc(best.label)}</span>`);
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
      ["片源", sourceLabel(release) || "—", "文件名解析"],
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
        <td>${esc(audio.label || "")}</td>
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
    $("#directory-preview").innerHTML = "";
    state.previewLogText = `[preview] ${path}\n[preview] 创建扫描任务…`;
    $("#preview-state").textContent = "创建扫描任务…";
    try {
      const created = await api("/api/scan", {
        method: "POST",
        body: { root: path, fast: false, mode },
      });
      const jobId = created.job_id;
      let job = null;
      for (let attempt = 0; attempt < 3600; attempt += 1) {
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
      $("#preview-state").textContent = error.message;
      toast(error.message, true);
    } finally {
      setBusy(button, false);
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
      const when = item.mtime ? fmtDate(item.mtime) : "—";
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
          <thead><tr><th>源文件</th><th>最终文件名</th><th>最终完整路径</th><th>修改时间</th><th>状态</th></tr></thead>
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
    state.pathPickerPath = path;
    state.pathPickerParent = "";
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
      additions.forEach((root) => state.scanRoots.add(root.path));
      renderStatus();
      if (state.tab === "settings") fillSettings();
    }
    $("#path-picker-modal").close();
    toast(`已添加 ${paths.length} 个扫描目录`);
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
    $("#set-discover-pause").value = settings.discover_batch_pause ?? 3;
    $("#set-read-mb").value = settings.probe_read_mb;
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

  async function saveSettings() {
    try {
      const roots = (state.settings && state.settings.roots) || [];
      const payload = {
        proxy_url: $("#set-proxy").value.trim(),
        tmdb_language: $("#set-tmdb-lang").value,
        tmdb_fallback_language: $("#set-tmdb-fallback").value,
        tmdb_threshold: Number($("#set-threshold").value),
        deep_hdr: $("#set-deep-hdr").value,
        audio_prefer_lang: $("#set-audio-lang").value.trim(),
        max_parallel_scans: Number($("#set-max-scans").value),
        concurrency: Number($("#set-concurrency").value),
        probe_timeout: Number($("#set-timeout").value),
        ffprobe_timeout: Number($("#set-ffprobe-timeout").value),
        scan_interval: Number($("#set-scan-interval").value),
        discover_batch_size: Number($("#set-discover-batch").value),
        discover_batch_pause: Number($("#set-discover-pause").value),
        probe_read_mb: Number($("#set-read-mb").value),
        min_size_mb: Number($("#set-minsize").value),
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

  function collectRoots() {
    return state.rootsDraft.map((root) => ({
      name: root.name.trim() || basename(root.path) || "媒体库",
      path: root.path,
      provider: "cd2",
    }));
  }

  function renderRootsEditor(roots) {
    state.rootsDraft = (roots || []).map((root) => ({
      name: root.name || basename(root.path) || "媒体库",
      path: root.path || "/cloud",
      provider: "cd2",
    }));
    renderRootCards();
  }

  function renderRootCards() {
    const container = $("#roots-editor");
    if (!state.rootsDraft.length) {
      container.innerHTML = `<div class="empty">还没有媒体库，点“添加目录”选择 CD2 本地路径。</div>`;
      return;
    }
    container.innerHTML = state.rootsDraft.map((root, index) => `
      <div class="root-card" data-root-index="${index}">
        <div class="root-provider-badge">CD2</div>
        <div class="root-name" title="${esc(root.name)}">${esc(root.name)}</div>
        <div class="root-path" title="${esc(root.path)}">${esc(root.path)}</div>
        <button class="root-del" title="删除">×</button>
      </div>`).join("");
    container.querySelectorAll(".root-card").forEach((card) => {
      const index = Number(card.dataset.rootIndex);
      card.querySelector(".root-del").addEventListener("click", () => {
        state.rootsDraft.splice(index, 1);
        renderRootCards();
      });
    });
  }

  function bindStatic() {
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
    $("#btn-rematch-all").addEventListener("click", rematchAll);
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
    $("#field-library").addEventListener("click", (event) => {
      const chip = event.target.closest("[data-template-field]");
      if (chip) insertTemplateField(chip.dataset.templateField);
    });
    renderFieldLibrary();
    $("#btn-save-settings").addEventListener("click", saveSettings);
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
    $("#btn-match-clear").addEventListener("click", () => {
      if (state.matchPath) {
        state.overrides.delete(state.matchPath);
        const item = state.items.find((row) => row.path === state.matchPath);
        if (item) item.match = null;
        $("#match-modal").close();
        renderItems();
        toast("已清除匹配，计划将使用文件名识别结果");
      }
    });

    $("#btn-dry-run").addEventListener("click", () => runApply(true));
    $("#btn-apply").addEventListener("click", () => runApply(false));

    // Close native dialogs when clicking the backdrop.
    ["match-modal", "plan-modal", "media-modal"].forEach((id) => {
      const dialog = $("#" + id);
      dialog.addEventListener("click", (event) => {
        if (event.target === dialog) dialog.close();
      });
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
            task.scanStage = partial.scan_stage || "";
            Object.assign(autoStates, task.autoStates);
          } catch (_) {}
        } else if (job.status === "done") {
          try {
            const payload = await api(`/api/jobs/${job.id}/result`);
            task.result = payload.result || null;
            Object.assign(autoStates, (task.result && task.result.auto_states) || {});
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
      state.autoStates = autoStates;
      state.scanRunning = tasks.some((task) => ["queued", "running"].includes(task.status));
      saveScanConfig();
      renderStatus();
      if (state.scanRunning) pollTasks();
    } catch (_) { /* restoring tasks is a convenience, never fatal */ }
  }

  async function init() {
    loadScanConfig();
    bindStatic();
    bindScan();
    try {
      await Promise.all([loadStatus(), loadSettings()]);
    } catch (error) {
      toast(error.message, true);
    }
    await restoreLastScan();
    const initial = (location.hash || "").replace("#", "");
    if (["dashboard", "scan", "probe", "cd2", "settings"].includes(initial)) {
      showTab(initial, false);
    }
    if (!state.settings) fillSettings();
    setInterval(() => {
      if (state.tab === "dashboard") loadDashboardActive().catch(() => {});
    }, 2000);
  }

  window.addEventListener("hashchange", () => {
    const name = (location.hash || "").replace("#", "");
    if (["dashboard", "scan", "probe", "cd2", "settings"].includes(name) && name !== state.tab) {
      showTab(name, false);
    }
  });

  document.addEventListener("DOMContentLoaded", init);
})();
