/* ATM — Real-time Operations Dashboard Client */

(() => {
  "use strict";

  const STATUS_LABELS = {
    scheduled: "Scheduled",
    running: "Running",
    completed: "Completed",
    failed: "Failed",
    unknown: "Unknown",
    cancelled: "Cancelled",
  };

  const MODE_SHORT = {
    standard: "atq",
    advanced: "atm-run",
  };

  const MODE_FULL = {
    standard: "Standard (atq only)",
    advanced: "Advanced (atm-run)",
  };

  const STREAM_TAG = {
    stdout: "OUT",
    stderr: "ERR",
    system: "SYS",
  };

  const state = {
    activeView: "dashboard",
    statusFilter: "",
    tasks: [],
    stats: { scheduled: 0, running: 0, completed: 0, failed: 0, unknown: 0, cancelled: 0 },
    selectedTaskId: null,
    selectedTaskCommand: "",
    selectedTaskLogs: [],
    selectedStreamFilter: "all",
    liveLines: [],
    socketConnected: false,
  };

  const els = {
    navBtns: document.querySelectorAll(".nav-btn"),
    viewDashboard: document.getElementById("viewDashboard"),
    viewHistory: document.getElementById("viewHistory"),

    dotWs: document.getElementById("dotWs"),
    valWs: document.getElementById("valWs"),
    itemAtd: document.getElementById("itemAtd"),
    dotAtd: document.getElementById("dotAtd"),
    valAtd: document.getElementById("valAtd"),
    dotAgent: document.getElementById("dotAgent"),
    valAgent: document.getElementById("valAgent"),
    valLastSync: document.getElementById("valLastSync"),
    liveIndicator: document.getElementById("liveIndicator"),

    metricCells: document.querySelectorAll(".metric-cell"),
    statScheduled: document.getElementById("statScheduled"),
    statRunning: document.getElementById("statRunning"),
    statCompleted: document.getElementById("statCompleted"),
    statFailed: document.getElementById("statFailed"),

    statusSegBtns: document.querySelectorAll(".jobs-surface .seg-btn"),
    filterMode: document.getElementById("filterMode"),
    btnRefresh: document.getElementById("btnRefresh"),
    tasksCount: document.getElementById("tasksCount"),
    tasksTableBody: document.getElementById("tasksTableBody"),

    liveActivityList: document.getElementById("liveActivityList"),
    liveTerminal: document.getElementById("liveTerminal"),
    liveOutputTarget: document.getElementById("liveOutputTarget"),
    liveLineCount: document.getElementById("liveLineCount"),
    btnClearLive: document.getElementById("btnClearLive"),

    historyFilters: document.getElementById("historyFilters"),
    histSearch: document.getElementById("histSearch"),
    histStatus: document.getElementById("histStatus"),
    histMode: document.getElementById("histMode"),
    histFrom: document.getElementById("histFrom"),
    histTo: document.getElementById("histTo"),
    btnResetHistory: document.getElementById("btnResetHistory"),
    historyCount: document.getElementById("historyCount"),
    historyTableBody: document.getElementById("historyTableBody"),

    dialog: document.getElementById("taskDetailDialog"),
    detailDisplayId: document.getElementById("detailDisplayId"),
    detailStatusBadge: document.getElementById("detailStatusBadge"),
    detailModeBadge: document.getElementById("detailModeBadge"),
    detailStandardNotice: document.getElementById("detailStandardNotice"),
    detailInternalId: document.getElementById("detailInternalId"),
    detailAtJobId: document.getElementById("detailAtJobId"),
    detailExitCode: document.getElementById("detailExitCode"),
    detailDuration: document.getElementById("detailDuration"),
    detailScheduledAt: document.getElementById("detailScheduledAt"),
    detailStartedAt: document.getElementById("detailStartedAt"),
    detailFinishedAt: document.getElementById("detailFinishedAt"),
    detailModeText: document.getElementById("detailModeText"),
    detailCommand: document.getElementById("detailCommand"),
    btnCopyCmd: document.getElementById("btnCopyCmd"),
    detailLogs: document.getElementById("detailLogs"),
    streamTabs: document.querySelectorAll(".stream-tab"),
  };

  /* ==================== FORMATTERS ==================== */
  function formatDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function formatTimeOnly(iso) {
    if (!iso) return "--:--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
    if (seconds < 60) return `${seconds.toFixed(1)}s`;
    const mins = Math.floor(seconds / 60);
    const secs = Math.round(seconds % 60);
    return `${mins}m ${secs}s`;
  }

  function buildStatusNode(status) {
    const wrap = document.createElement("span");
    wrap.className = `status-cell status-text-${status || "unknown"}`;
    const dot = document.createElement("span");
    dot.className = `indicator indicator-${status || "unknown"}`;
    const label = document.createElement("span");
    label.textContent = STATUS_LABELS[status] || status || "Unknown";
    wrap.append(dot, label);
    return wrap;
  }

  function buildModeNode(mode) {
    const span = document.createElement("span");
    span.className = `mode-tag${mode === "advanced" ? " mode-tag-advanced" : ""}`;
    span.textContent = MODE_SHORT[mode] || mode || "atq";
    span.title = MODE_FULL[mode] || mode || "";
    return span;
  }

  function setIndicator(el, variant) {
    el.className = `indicator indicator-${variant}`;
  }

  function setStatusFilter(newStatus) {
    state.statusFilter = newStatus;
    els.statusSegBtns.forEach((btn) =>
      btn.classList.toggle("is-active", btn.dataset.status === newStatus)
    );
    els.metricCells.forEach((cell) =>
      cell.classList.toggle("is-selected", cell.dataset.statFilter === newStatus && newStatus !== "")
    );
    loadTasks();
  }

  /* ==================== API ==================== */
  async function fetchJson(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  async function loadTasks() {
    const params = new URLSearchParams();
    if (state.statusFilter) params.set("status", state.statusFilter);
    if (els.filterMode.value) params.set("mode", els.filterMode.value);

    try {
      const data = await fetchJson(`/api/tasks?${params.toString()}`);
      state.tasks = data.tasks || [];
      if (data.stats) {
        state.stats = data.stats;
        renderStats();
      }
      renderTasksTable();
      renderLiveFeed();
    } catch (err) {
      console.error("Failed to load tasks:", err);
    }
  }

  async function loadSystemStatus() {
    try {
      const data = await fetchJson("/api/system/status");
      renderSystemStatus(data);
      if (data.stats) {
        state.stats = data.stats;
        renderStats();
      }
    } catch (err) {
      console.error("Failed to load system status:", err);
    }
  }

  async function loadHistory() {
    const params = new URLSearchParams();
    if (els.histSearch.value.trim()) params.set("search", els.histSearch.value.trim());
    if (els.histStatus.value) params.set("status", els.histStatus.value);
    if (els.histMode.value) params.set("mode", els.histMode.value);
    if (els.histFrom.value) params.set("from", els.histFrom.value);
    if (els.histTo.value) params.set("to", els.histTo.value);

    try {
      const data = await fetchJson(`/api/history?${params.toString()}`);
      renderHistoryTable(data.items || [], data.total || 0);
    } catch (err) {
      console.error("Failed to load history:", err);
    }
  }

  async function openTaskDetail(taskId) {
    try {
      const task = await fetchJson(`/api/tasks/${taskId}`);
      state.selectedTaskId = task.id;
      state.selectedTaskCommand = task.command || "";
      state.selectedTaskLogs = task.logs || [];
      state.selectedStreamFilter = "all";
      els.streamTabs.forEach((btn) =>
        btn.classList.toggle("is-active", btn.dataset.stream === "all")
      );
      populateDialog(task);
      if (!els.dialog.open) {
        els.dialog.showModal();
      }
    } catch (err) {
      console.error("Failed to load task details:", err);
    }
  }

  /* ==================== RENDERING ==================== */
  function renderStats() {
    els.statScheduled.textContent = String(state.stats.scheduled ?? 0);
    els.statRunning.textContent = String(state.stats.running ?? 0);
    els.statCompleted.textContent = String(state.stats.completed ?? 0);
    els.statFailed.textContent = String(state.stats.failed ?? 0);
  }

  function renderSystemStatus(data) {
    if (!data) return;
    const atd = data.atd || {};
    const agent = data.agent || {};

    if (atd.running) {
      setIndicator(els.dotAtd, "ok");
      els.valAtd.textContent = "active";
      els.itemAtd.title = atd.details || "atd daemon is active";
    } else if (atd.status === "inactive" || atd.status === "failed") {
      setIndicator(els.dotAtd, "err");
      els.valAtd.textContent = atd.status;
      els.itemAtd.title = `${atd.details || "atd inactive"} — run: sudo systemctl enable --now atd`;
    } else {
      setIndicator(els.dotAtd, "warn");
      els.valAtd.textContent = atd.status || "unknown";
      els.itemAtd.title = atd.details || "atd status unknown";
    }

    if (agent.running) {
      setIndicator(els.dotAgent, "ok");
      els.valAgent.textContent = "running";
    } else {
      setIndicator(els.dotAgent, "err");
      els.valAgent.textContent = "stopped";
    }

    els.valLastSync.textContent = agent.last_sync_at
      ? formatTimeOnly(agent.last_sync_at)
      : "—";
  }

  function renderWsStatus(connected) {
    state.socketConnected = connected;
    if (connected) {
      setIndicator(els.dotWs, "ok");
      els.valWs.textContent = "live";
      setIndicator(els.liveIndicator, "live");
    } else {
      setIndicator(els.dotWs, "warn");
      els.valWs.textContent = "reconnecting";
      setIndicator(els.liveIndicator, "err");
    }
  }

  function renderTasksTable() {
    els.tasksCount.textContent = String(state.tasks.length);
    els.tasksTableBody.replaceChildren();

    if (!state.tasks.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No jobs match the current filter.";
      tr.appendChild(td);
      els.tasksTableBody.appendChild(tr);
      return;
    }

    for (const task of state.tasks) {
      const tr = document.createElement("tr");
      tr.tabIndex = 0;
      tr.addEventListener("click", () => openTaskDetail(task.id));
      tr.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          openTaskDetail(task.id);
        }
      });

      const thId = document.createElement("th");
      thId.scope = "row";
      thId.textContent = task.display_id;

      const tdCmd = document.createElement("td");
      tdCmd.className = "cmd-cell";
      tdCmd.title = task.command;
      tdCmd.textContent = task.command;

      const tdSched = document.createElement("td");
      tdSched.className = "time-cell";
      tdSched.textContent = formatDateTime(task.scheduled_at);

      const tdStatus = document.createElement("td");
      tdStatus.appendChild(buildStatusNode(task.status));

      const tdMode = document.createElement("td");
      tdMode.appendChild(buildModeNode(task.monitoring_mode));

      const tdAct = document.createElement("td");
      tdAct.className = "col-action";
      const chev = document.createElement("span");
      chev.className = "row-chevron";
      chev.setAttribute("aria-hidden", "true");
      chev.textContent = "→";
      tdAct.appendChild(chev);

      tr.append(thId, tdCmd, tdSched, tdStatus, tdMode, tdAct);
      els.tasksTableBody.appendChild(tr);
    }
  }

  function renderHistoryTable(items, total) {
    els.historyCount.textContent = String(total);
    els.historyTableBody.replaceChildren();

    if (!items.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 7;
      td.className = "empty-cell";
      td.textContent = "No matching executions in history.";
      tr.appendChild(td);
      els.historyTableBody.appendChild(tr);
      return;
    }

    for (const task of items) {
      const tr = document.createElement("tr");
      tr.tabIndex = 0;
      tr.addEventListener("click", () => openTaskDetail(task.id));
      tr.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          openTaskDetail(task.id);
        }
      });

      const thId = document.createElement("th");
      thId.scope = "row";
      thId.textContent = task.display_id;

      const tdCmd = document.createElement("td");
      tdCmd.className = "cmd-cell";
      tdCmd.title = task.command;
      tdCmd.textContent = task.command;

      const tdTime = document.createElement("td");
      tdTime.className = "time-cell";
      tdTime.textContent = formatDateTime(task.finished_at || task.started_at || task.scheduled_at);

      const tdDur = document.createElement("td");
      tdDur.className = "time-cell";
      tdDur.textContent = formatDuration(task.duration_seconds);

      const tdStatus = document.createElement("td");
      tdStatus.appendChild(buildStatusNode(task.status));

      const tdMode = document.createElement("td");
      tdMode.appendChild(buildModeNode(task.monitoring_mode));

      const tdAct = document.createElement("td");
      tdAct.className = "col-action";
      const chev = document.createElement("span");
      chev.className = "row-chevron";
      chev.setAttribute("aria-hidden", "true");
      chev.textContent = "→";
      tdAct.appendChild(chev);

      tr.append(thId, tdCmd, tdTime, tdDur, tdStatus, tdMode, tdAct);
      els.historyTableBody.appendChild(tr);
    }
  }

  function renderLiveFeed() {
    els.liveActivityList.replaceChildren();
    const recent = state.tasks.slice(0, 5);
    if (!recent.length) {
      const p = document.createElement("p");
      p.className = "empty-note";
      p.textContent = "No active or recent jobs.";
      els.liveActivityList.appendChild(p);
      return;
    }

    for (const task of recent) {
      const row = document.createElement("div");
      row.className = "activity-row";
      row.setAttribute("role", "button");
      row.tabIndex = 0;
      row.addEventListener("click", () => openTaskDetail(task.id));
      row.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          openTaskDetail(task.id);
        }
      });

      const main = document.createElement("div");
      main.className = "activity-main";

      const dot = document.createElement("span");
      dot.className = `indicator indicator-${task.status || "unknown"}`;

      const idSpan = document.createElement("span");
      idSpan.className = "activity-id";
      idSpan.textContent = task.display_id;

      const cmdSpan = document.createElement("span");
      cmdSpan.className = "activity-cmd";
      cmdSpan.textContent = task.command;

      main.append(dot, idSpan, cmdSpan);

      const timeSpan = document.createElement("span");
      timeSpan.className = "activity-time";
      timeSpan.textContent = formatTimeOnly(task.started_at || task.scheduled_at);

      row.append(main, timeSpan);
      els.liveActivityList.appendChild(row);
    }
  }

  function appendConsoleLine(container, timestamp, stream, prefix, message) {
    const lineEl = document.createElement("span");
    lineEl.className = `log-line log-${stream || "stdout"}`;

    const tsSpan = document.createElement("span");
    tsSpan.className = "log-ts";
    tsSpan.textContent = formatTimeOnly(timestamp);

    const tagSpan = document.createElement("span");
    tagSpan.className = "log-stream-tag";
    tagSpan.textContent = STREAM_TAG[stream] || "OUT";

    const text = document.createTextNode(`${prefix ? `[${prefix}] ` : ""}${message}\n`);
    lineEl.append(tsSpan, tagSpan, text);
    container.appendChild(lineEl);
    container.scrollTop = container.scrollHeight;
  }

  function pushLiveTerminalLine(timestamp, stream, prefix, message) {
    state.liveLines.push({ timestamp, stream, prefix, message });
    if (state.liveLines.length > 250) {
      state.liveLines.shift();
      if (els.liveTerminal.firstChild) {
        els.liveTerminal.removeChild(els.liveTerminal.firstChild);
      }
    }
    appendConsoleLine(els.liveTerminal, timestamp, stream, prefix, message);
    els.liveLineCount.textContent = `${state.liveLines.length} line${state.liveLines.length === 1 ? "" : "s"}`;
  }

  function populateDialog(task) {
    els.detailDisplayId.textContent = task.display_id;
    els.detailStatusBadge.replaceChildren(buildStatusNode(task.status));
    els.detailModeBadge.className = `mode-tag${task.monitoring_mode === "advanced" ? " mode-tag-advanced" : ""}`;
    els.detailModeBadge.textContent = MODE_SHORT[task.monitoring_mode] || task.monitoring_mode;

    els.detailStandardNotice.classList.toggle(
      "is-hidden",
      task.monitoring_mode !== "standard"
    );

    els.detailInternalId.textContent = `#${task.id}`;
    els.detailAtJobId.textContent = task.at_job_id || "—";
    els.detailExitCode.textContent =
      task.exit_code !== null && task.exit_code !== undefined ? String(task.exit_code) : "—";
    els.detailDuration.textContent = formatDuration(task.duration_seconds);
    els.detailScheduledAt.textContent = formatDateTime(task.scheduled_at);
    els.detailStartedAt.textContent = formatDateTime(task.started_at);
    els.detailFinishedAt.textContent = formatDateTime(task.finished_at);
    els.detailModeText.textContent = MODE_FULL[task.monitoring_mode] || task.monitoring_mode;
    els.detailCommand.textContent = task.command;

    renderDialogLogs();
  }

  function renderDialogLogs() {
    els.detailLogs.replaceChildren();
    const filtered =
      state.selectedStreamFilter === "all"
        ? state.selectedTaskLogs
        : state.selectedTaskLogs.filter((l) => l.stream === state.selectedStreamFilter);

    if (!filtered.length) {
      els.detailLogs.textContent = "No logs recorded for this stream.";
      return;
    }

    for (const log of filtered) {
      appendConsoleLine(els.detailLogs, log.timestamp, log.stream, "", log.message);
    }
  }

  /* ==================== WEBSOCKET ==================== */
  function initWebSocket() {
    if (typeof window.io !== "function") {
      renderWsStatus(false);
      els.valWs.textContent = "polling";
      setInterval(() => {
        loadTasks();
        loadSystemStatus();
      }, 5000);
      return;
    }

    const socket = window.io({
      transports: ["websocket", "polling"],
      reconnection: true,
      reconnectionDelay: 1500,
    });

    socket.on("connect", () => {
      renderWsStatus(true);
      loadTasks();
      loadSystemStatus();
    });

    socket.on("disconnect", () => {
      renderWsStatus(false);
    });

    socket.on("system_status", (payload) => {
      renderSystemStatus(payload);
    });

    const onLifecycle = (eventName, payload) => {
      const label = payload.task ? payload.task.display_id : `TASK-${payload.task_id}`;
      pushLiveTerminalLine(
        payload.timestamp || new Date().toISOString(),
        eventName === "task_failed" ? "stderr" : "system",
        label,
        `${eventName.replace("_", " ")} → ${payload.status || ""}`
      );
      loadTasks();
      if (state.activeView === "history") loadHistory();
      if (els.dialog.open && state.selectedTaskId === payload.task_id && payload.task) {
        populateDialog(payload.task);
      }
    };

    socket.on("task_scheduled", (p) => onLifecycle("task_scheduled", p));
    socket.on("task_started", (p) => onLifecycle("task_started", p));
    socket.on("task_completed", (p) => onLifecycle("task_completed", p));
    socket.on("task_failed", (p) => onLifecycle("task_failed", p));
    socket.on("task_updated", (p) => onLifecycle("task_updated", p));

    socket.on("task_output", (payload) => {
      const prefix = `TASK-${payload.task_id}`;
      els.liveOutputTarget.textContent = prefix;
      pushLiveTerminalLine(
        payload.timestamp || new Date().toISOString(),
        payload.stream || "stdout",
        prefix,
        payload.message || ""
      );

      if (els.dialog.open && state.selectedTaskId === payload.task_id && payload.log) {
        state.selectedTaskLogs.push(payload.log);
        renderDialogLogs();
      }
    });
  }

  /* ==================== EVENTS ==================== */
  els.navBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = btn.dataset.view;
      state.activeView = view;
      els.navBtns.forEach((b) => {
        const active = b.dataset.view === view;
        b.classList.toggle("is-active", active);
        if (active) b.setAttribute("aria-current", "page");
        else b.removeAttribute("aria-current");
      });
      els.viewDashboard.classList.toggle("is-hidden", view !== "dashboard");
      els.viewHistory.classList.toggle("is-hidden", view !== "history");
      if (view === "history") loadHistory();
      else loadTasks();
    });
  });

  els.metricCells.forEach((cell) => {
    cell.addEventListener("click", () => {
      const target = cell.dataset.statFilter;
      setStatusFilter(state.statusFilter === target ? "" : target);
    });
  });

  els.statusSegBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      setStatusFilter(btn.dataset.status || "");
    });
  });

  els.filterMode.addEventListener("change", loadTasks);
  els.btnRefresh.addEventListener("click", () => {
    loadTasks();
    loadSystemStatus();
  });

  els.btnClearLive.addEventListener("click", () => {
    state.liveLines = [];
    els.liveTerminal.replaceChildren();
    els.liveOutputTarget.textContent = "all streams";
    els.liveLineCount.textContent = "0 lines";
  });

  els.historyFilters.addEventListener("submit", (ev) => {
    ev.preventDefault();
    loadHistory();
  });

  els.btnResetHistory.addEventListener("click", () => {
    els.histSearch.value = "";
    els.histStatus.value = "";
    els.histMode.value = "";
    els.histFrom.value = "";
    els.histTo.value = "";
    loadHistory();
  });

  els.streamTabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedStreamFilter = btn.dataset.stream;
      els.streamTabs.forEach((b) =>
        b.classList.toggle("is-active", b.dataset.stream === state.selectedStreamFilter)
      );
      renderDialogLogs();
    });
  });

  els.btnCopyCmd.addEventListener("click", async () => {
    if (!state.selectedTaskCommand || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(state.selectedTaskCommand);
      els.btnCopyCmd.textContent = "Copied";
      setTimeout(() => { els.btnCopyCmd.textContent = "Copy"; }, 1200);
    } catch {
      // Clipboard unavailable
    }
  });

  els.dialog.addEventListener("close", () => {
    state.selectedTaskId = null;
  });

  // Fallback for browsers without native <dialog closedby="any"> support (e.g. Safari)
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    els.dialog.addEventListener("click", (event) => {
      if (event.target !== els.dialog) return;
      const rect = els.dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) els.dialog.close();
    });
  }

  /* ==================== BOOT ==================== */
  loadTasks();
  loadSystemStatus();
  initWebSocket();
})();
