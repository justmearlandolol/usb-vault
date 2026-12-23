/* USB Vault — application: routing, views, explorer interactions */
"use strict";

const state = {
  route: "overview",      // overview | files | category | trash | settings | search
  path: "",               // current directory (files route)
  category: null,
  query: "",
  view: localStorage.getItem("uv.view") || "grid",
  sortBy: "name",
  order: "asc",
  entries: [],            // current listing
  selection: new Set(),   // selected relative paths
  anchor: null,           // shift-select anchor index
  device: null,           // last device status payload
  storage: null,          // last storage payload
  ready: false,
  writeEnabled: false,    // false = read-only safety mode (backend-enforced)
  trash: [],
};

const $ = (sel) => document.querySelector(sel);
const content = () => $("#content");

/* ==========================================================================
   boot & routing
   ========================================================================== */
document.addEventListener("DOMContentLoaded", () => {
  wireHeader();
  wireSelectionBar();
  wireModal();
  wirePreview();
  wireDragDrop();
  $("#banner-enable-writes").addEventListener("click", activateWrites);
  window.addEventListener("hashchange", onRoute);
  window.addEventListener("keydown", onKeyDown);
  onRoute();
  pollStatus(true);
  setInterval(() => pollStatus(false), 5000);
});

/** Explicit activation of write access (from the read-only banner). */
async function activateWrites() {
  const ok = await UI.confirm(
    "Enable write access",
    "Files on the USB drive can then be uploaded, copied, moved, renamed and deleted. " +
      "You can return to read-only mode at any time in Settings.",
    { confirmLabel: "Enable writes" }
  );
  if (!ok) return;
  try {
    await API.deviceWriteMode(true);
    await pollStatus(false);
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [head, ...rest] = raw.split("/");
  const tail = rest.join("/");
  switch (head) {
    case "files":
      return { route: "files", path: decodeURIComponent(tail || "") };
    case "category":
      return { route: "category", category: tail || "images" };
    case "search":
      return { route: "search", query: decodeURIComponent(tail || "") };
    case "trash":
      return { route: "trash" };
    case "settings":
      return { route: "settings" };
    default:
      return { route: "overview" };
  }
}

function onRoute() {
  const r = parseHash();
  const prev = state.route;
  Object.assign(state, r);
  if (prev !== state.route || state.route === "files") clearSelection(false);
  UI.hideContextMenu();
  updateNav();
  render();
}

function navigate(hash) {
  if (location.hash === hash) onRoute();
  else location.hash = hash;
}

function updateNav() {
  const map = {
    overview: "overview",
    files: "files",
    category: `category-${state.category}`,
    trash: "trash",
    settings: "settings",
    search: "files",
  };
  document.querySelectorAll(".nav-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.route === map[state.route]);
  });
}

/* ==========================================================================
   device status polling
   ========================================================================== */
async function pollStatus(initial) {
  let s;
  try {
    s = await API.deviceStatus();
  } catch (e) {
    s = { state: "error", message: "Cannot reach the local server.", registered: false };
  }
  const prev = state.device;
  const prevWrite = state.writeEnabled;
  state.device = s;
  state.ready = s.state === "ready";
  state.writeEnabled = s.write_enabled === true;

  const dot = $("#status-dot");
  const text = $("#status-text");
  const pill = $("#status-pill");
  dot.className = "dot";
  const ro = state.ready && !state.writeEnabled;
  if (s.state === "ready") {
    dot.classList.add("ok");
    text.textContent = ro ? "USB Ready · Read-only" : "USB Ready";
    pill.title = ro
      ? "Connected — read-only safety mode is active. Enable write access in Settings."
      : s.message || "";
  } else if (s.state === "not_registered") {
    dot.classList.add("warn");
    text.textContent = "No device";
    pill.title = s.message || "";
  } else if (s.state === "identity_mismatch") {
    dot.classList.add("err");
    text.textContent = "Wrong device";
    pill.title = s.message || "";
  } else if (s.state === "error") {
    dot.classList.add("err");
    text.textContent = "Server error";
    pill.title = s.message || "";
  } else {
    dot.classList.add("err");
    text.textContent = "Disconnected";
    pill.title = s.message || "";
  }

  // disconnected banner
  const banner = $("#disconnected-banner");
  const showBanner = s.state !== "ready";
  banner.hidden = !showBanner;
  if (showBanner) $("#banner-text").textContent = s.message || "USB device unavailable.";

  // read-only banner (device online, writes disabled)
  $("#readonly-banner").hidden = !ro;

  // sidebar storage bar — refreshed on transitions only (storage stats walk
  // the real filesystem, so they must not run every poll)
  const stateChanged = !prev || prev.state !== s.state;
  if (state.ready && (stateChanged || !state.storage)) {
    try {
      const st = await API.deviceStorage();
      state.storage = st;
      renderSidebarStorage(st);
    } catch (e) { /* transient */ }
  } else if (!state.ready) {
    $("#sidebar-storage").hidden = true;
    state.storage = null;
  }

  // react to transitions (device state OR write-mode changes)
  const prevState = prev && prev.state;
  const writeChanged = prev && prevWrite !== state.writeEnabled;
  if (prevState && prevState !== s.state) {
    if (s.state === "ready") {
      UI.toast("USB device connected.", "ok");
      render();
    } else if (prevState === "ready") {
      UI.toast(s.message || "USB device disconnected.", "error");
      render();
    }
  } else if (writeChanged) {
    UI.toast(
      state.writeEnabled ? "Write access enabled." : "Read-only mode enabled.",
      state.writeEnabled ? "ok" : "warn"
    );
    render();
  } else if (initial) {
    render();
  }
}

function renderSidebarStorage(st) {
  const box = $("#sidebar-storage");
  box.hidden = false;
  const pct = st.usage.percent_used;
  $("#mini-bar-fill").style.width = `${Math.min(pct, 100)}%`;
  $("#mini-bar-label").textContent =
    `${UI.formatBytes(st.usage.used)} of ${UI.formatBytes(st.usage.total)} used`;
  $("#mini-bar-device").textContent = st.device_name || "USB Storage";
}

/* ==========================================================================
   header wiring
   ========================================================================== */
function wireHeader() {
  $("#btn-back").addEventListener("click", () => history.back());
  $("#btn-up").addEventListener("click", goUp);
  $("#banner-settings").addEventListener("click", () => navigate("#/settings"));

  let searchTimer = null;
  $("#search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const q = e.target.value.trim();
      if (q) navigate(`#/search/${encodeURIComponent(q)}`);
      else if (state.route === "search") navigate("#/files");
    }
    if (e.key === "Escape") {
      e.target.value = "";
      if (state.route === "search") navigate("#/files");
      e.target.blur();
    }
  });
  $("#search-input").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    const q = e.target.value.trim();
    searchTimer = setTimeout(() => {
      if (q.length >= 2) navigate(`#/search/${encodeURIComponent(q)}`);
      else if (!q && state.route === "search") navigate("#/files");
    }, 450);
  });
}

function goUp() {
  if (state.route === "files" && state.path) {
    const parent = state.path.includes("/")
      ? state.path.slice(0, state.path.lastIndexOf("/"))
      : "";
    navigate(`#/files/${encodeURIComponent(parent)}`);
  }
}

function renderBreadcrumbs(items) {
  const el = $("#breadcrumb");
  el.hidden = false;
  $("#header-title").hidden = true;
  el.innerHTML = items
    .map((c, i) => {
      const isLast = i === items.length - 1;
      const sep = i
        ? `<span class="crumb-sep">${UI.icon("chevron-right")}</span>`
        : "";
      return `${sep}<span class="crumb ${isLast ? "current" : ""}" data-p="${UI.escapeHtml(c.path)}">${UI.escapeHtml(c.name)}</span>`;
    })
    .join("");
  el.querySelectorAll(".crumb:not(.current)").forEach((c) => {
    c.addEventListener("click", () => navigate(`#/files/${encodeURIComponent(c.dataset.p)}`));
  });
}

function renderHeaderTitle(text) {
  $("#breadcrumb").hidden = true;
  const t = $("#header-title");
  t.hidden = false;
  t.textContent = text;
}

function updateHeaderNavButtons() {
  const showUp = state.route === "files" && !!state.path;
  $("#btn-up").hidden = !showUp;
  $("#btn-back").hidden = !(state.route !== "overview");
}

/* ==========================================================================
   render dispatch
   ========================================================================== */
function render() {
  updateHeaderNavButtons();
  const c = content();
  if (!state.ready && state.route !== "settings") {
    // views that need the device show a disconnected/empty state
    if (state.route === "overview") { renderOverview(); return; }
    renderDeviceNeeded();
    return;
  }
  switch (state.route) {
    case "overview":
      renderOverview();
      break;
    case "files":
    case "category":
    case "search":
      renderExplorer();
      break;
    case "trash":
      renderTrash();
      break;
    case "settings":
      renderSettings();
      break;
    default:
      renderOverview();
  }
}

function skeleton() {
  content().innerHTML = `
    <div class="skeleton-page">
      <div class="skeleton skeleton-title"></div>
      <div class="skeleton-grid">
        ${'<div class="skeleton skeleton-card"></div>'.repeat(6)}
      </div>
    </div>`;
}

function renderDeviceNeeded() {
  const s = state.device || {};
  const notRegistered = s.state === "not_registered";
  renderHeaderTitle("");
  $("#breadcrumb").hidden = true;
  content().innerHTML = `
    <div class="state ${notRegistered ? "" : "error"}">
      ${UI.icon(notRegistered ? "usb" : "warning")}
      <div class="state-title">${notRegistered ? "No USB device registered" : "USB device unavailable"}</div>
      <div class="state-sub">${UI.escapeHtml(s.message || "Register your USB drive to begin.")}</div>
      <button class="btn btn-primary" id="go-settings">${notRegistered ? "Register USB drive" : "Open Settings"}</button>
    </div>`;
  $("#go-settings").addEventListener("click", () => navigate("#/settings"));
}

/* ==========================================================================
   overview / dashboard
   ========================================================================== */
async function renderOverview() {
  renderHeaderTitle("Overview");
  const s = state.device || {};
  const c = content();

  const offline = !state.ready;
  let storageHtml = "";
  let overviewData = null;

  if (!offline) {
    try {
      const [st, ov] = await Promise.all([API.deviceStorage(), API.overview()]);
      storageHtml = storageCard(st);
      overviewData = ov;
      state.storage = st;
      renderSidebarStorage(st);
    } catch (e) {
      storageHtml = `<div class="card"><div class="state error">${UI.icon("warning")}<div class="state-sub">${UI.escapeHtml(e.message)}</div></div></div>`;
    }
  } else {
    storageHtml = `
      <div class="card span-2">
        <h2>Storage</h2>
        <div class="state">${UI.icon("usb")}
          <div class="state-title">${UI.escapeHtml(s.state === "not_registered" ? "No device registered" : "Device unavailable")}</div>
          <div class="state-sub">${UI.escapeHtml(s.message || "")}</div>
          <button class="btn btn-primary" id="ov-settings">Open Settings</button>
        </div>
      </div>`;
  }

  const badges = deviceBadges(s);
  const deviceHtml = `
    <div class="card">
      <h2>Device</h2>
      <div class="device-row">
        <div class="device-icon">${UI.icon("usb")}</div>
        <div class="device-meta">
          <div class="device-name">${UI.escapeHtml(s.device_name || "USB Storage")}</div>
          <div class="device-path">${UI.escapeHtml(s.mount_path || "Not registered")}</div>
          <div class="device-badges">${badges}</div>
        </div>
      </div>
    </div>`;

  const catCounts = overviewData ? overviewData.categories : null;
  const catHtml = `
    <div class="card">
      <h2>Categories</h2>
      <div class="cat-cards">
        ${catCard("images", "Images", "image", catCounts)}
        ${catCard("videos", "Videos", "video", catCounts)}
        ${catCard("documents", "Documents", "document", catCounts)}
        ${catCard("downloads", "Downloads", "download-view", catCounts)}
      </div>
    </div>`;

  const recentHtml = `
    <div class="card span-2">
      <h2>Recent files</h2>
      <div class="recent-list" id="recent-list">
        ${overviewData && overviewData.recent.length
          ? overviewData.recent.map(recentRow).join("")
          : `<div class="state">${UI.icon("folder")}<div class="state-sub">Nothing here yet — files you add will show up in this list.</div></div>`}
      </div>
    </div>`;

  c.innerHTML = `
    <div class="page-head"><h1>Overview</h1><span class="sub">${offline ? "offline" : "local USB file manager"}</span></div>
    <div class="dash-grid">
      ${deviceHtml}
      ${storageHtml}
      ${offline ? "" : statTiles()}
      ${catHtml}
      ${recentHtml}
    </div>`;

  const goBtn = $("#ov-settings");
  if (goBtn) goBtn.addEventListener("click", () => navigate("#/settings"));

  c.querySelectorAll("[data-cat]").forEach((el) =>
    el.addEventListener("click", () => navigate(`#/category/${el.dataset.cat}`))
  );
  c.querySelectorAll("[data-open]").forEach((el) =>
    el.addEventListener("click", () =>
      openEntry({
        path: el.dataset.open,
        is_dir: el.dataset.isdir === "1",
        previewable: el.dataset.prev === "1",
        name: el.dataset.open.split("/").pop(),
      })
    )
  );
}

function deviceBadges(s) {
  if (!s.registered) return `<span class="badge warn">Not registered</span>`;
  const map = {
    ready: ["ok", "Connected"],
    disconnected: ["err", "Disconnected"],
    identity_mismatch: ["err", "Identity mismatch"],
  };
  const [cls, label] = map[s.state] || ["warn", s.state];
  let html = `<span class="badge ${cls}">${label}</span>`;
  if (s.filesystem_type) html += `<span class="badge">${UI.escapeHtml(s.filesystem_type)}</span>`;
  if (s.volume_identifier) {
    const short = s.volume_identifier.length > 18
      ? s.volume_identifier.slice(0, 18) + "…"
      : s.volume_identifier;
    html += `<span class="badge" title="${UI.escapeHtml(s.volume_identifier)}">${UI.escapeHtml(short)}</span>`;
  }
  return html;
}

function storageCard(st) {
  const pct = st.usage.percent_used;
  const cls = pct >= 90 ? "err" : pct >= 75 ? "warn" : "";
  const r = 52, circ = 2 * Math.PI * r;
  const offset = circ * (1 - Math.min(pct, 100) / 100);
  return `
    <div class="card span-2">
      <h2>Storage</h2>
      <div class="usage-big">
        <div class="ring">
          <svg viewBox="0 0 120 120">
            <circle class="track" cx="60" cy="60" r="${r}" fill="none" stroke-width="10"></circle>
            <circle class="fill ${cls}" cx="60" cy="60" r="${r}" fill="none" stroke-width="10"
              stroke-dasharray="${circ}" stroke-dashoffset="${offset}"></circle>
          </svg>
          <div class="ring-label">${Math.round(pct)}<small>%</small></div>
        </div>
        <div class="usage-lines" style="flex:1">
          <div class="usage-line"><span class="k">Used</span><span class="v">${UI.formatBytes(st.usage.used)}</span></div>
          <div class="usage-line"><span class="k">Available</span><span class="v">${UI.formatBytes(st.usage.free)}</span></div>
          <div class="usage-line"><span class="k">Total capacity</span><span class="v">${UI.formatBytes(st.usage.total)}</span></div>
          <div class="bar"><div class="bar-fill ${cls}" style="width:${Math.min(pct, 100)}%"></div></div>
          <div class="usage-line" style="margin-top:4px">
            <span class="k">Filesystem</span><span class="v">${UI.escapeHtml(st.filesystem_type || "—")}</span>
          </div>
        </div>
      </div>
    </div>`;
}

function statTiles() {
  const st = state.storage;
  if (!st) return "";
  return `
    <div class="card">
      <h2>Contents</h2>
      <div class="stat-tiles">
        <div class="stat-tile"><div class="num">${st.file_count.toLocaleString()}</div><div class="lbl">Files${st.counts_truncated ? "+" : ""}</div></div>
        <div class="stat-tile"><div class="num">${st.folder_count.toLocaleString()}</div><div class="lbl">Folders${st.counts_truncated ? "+" : ""}</div></div>
        <div class="stat-tile"><div class="num">${Math.round(st.usage.percent_used)}%</div><div class="lbl">Used</div></div>
      </div>
    </div>`;
}

function catCard(id, name, icon, counts) {
  const n = counts ? counts[id] : null;
  return `
    <div class="cat-card" data-cat="${id}">
      ${UI.icon(icon)}
      <div class="cat-name">${name}</div>
      <div class="cat-count">${n == null ? "—" : n.toLocaleString()} item${n === 1 ? "" : "s"}</div>
    </div>`;
}

function recentRow(e) {
  const meta = e.is_dir ? "Folder" : UI.formatBytes(e.size);
  return `
    <div class="recent-row" data-open="${UI.escapeHtml(e.path)}" data-isdir="${e.is_dir ? 1 : 0}"
         data-prev="${e.previewable ? 1 : 0}">
      ${UI.icon(UI.fileIconName(e))}
      <span class="name">${UI.escapeHtml(e.name)}</span>
      <span class="meta">${meta}</span>
      <span class="meta">${UI.formatDate(e.modified_at)}</span>
    </div>`;
}

/* ==========================================================================
   explorer (files / category / search)
   ========================================================================== */
let explorerToken = 0;

async function renderExplorer() {
  const token = ++explorerToken;
  const isCategory = state.route === "category";
  const isSearch = state.route === "search";

  if (isSearch) {
    renderHeaderTitle(`Search: “${state.query}”`);
  } else if (isCategory) {
    const names = { images: "Images", videos: "Videos", documents: "Documents", downloads: "Downloads" };
    renderHeaderTitle(names[state.category] || "Files");
  } else {
    renderBreadcrumbs(breadcrumbItems());
  }

  skeleton();

  let data;
  try {
    if (isSearch) data = await API.search(state.query);
    else if (isCategory) data = await API.list("", { category: state.category, sortBy: state.sortBy, order: state.order });
    else data = await API.list(state.path, { sortBy: state.sortBy, order: state.order });
  } catch (e) {
    if (token !== explorerToken) return;
    renderErrorState(e.message, () => renderExplorer());
    return;
  }
  if (token !== explorerToken) return;

  state.entries = isSearch ? data.results : data.entries;
  state.selection.clear();
  state.anchor = null;

  const c = content();
  const entries = state.entries;

  let bodyHtml;
  if (!entries.length) {
    bodyHtml = emptyState(isSearch, isCategory);
  } else if (state.view === "list") {
    bodyHtml = listHtml(entries);
  } else {
    bodyHtml = gridHtml(entries);
  }

  const canWrite = state.ready && state.writeEnabled;
  c.innerHTML = `
    <div class="toolbar">
      ${isCategory || isSearch ? "" : `
        <button class="btn" id="tb-newfolder" ${canWrite ? "" : "disabled"} title="${canWrite ? "Create a new folder" : "Read-only mode — enable write access in Settings"}">${UI.icon("new-folder")} New folder</button>
        <button class="btn btn-primary" id="tb-upload" ${canWrite ? "" : "disabled"} title="${canWrite ? "Upload files to this folder" : "Read-only mode — enable write access in Settings"}">${UI.icon("upload")} Upload</button>
        <div class="divider"></div>`}
      <button class="icon-btn" id="tb-selectall" title="Select all">${UI.icon("select-all")}</button>
      <button class="icon-btn" id="tb-refresh" title="Refresh">${UI.icon("refresh")}</button>
      <div class="spacer"></div>
      <select class="select" id="tb-sort" title="Sort by">
        <option value="name">Name</option>
        <option value="modified">Modified</option>
        <option value="size">Size</option>
        <option value="type">Type</option>
      </select>
      <button class="icon-btn" id="tb-order" title="Toggle order">${state.order === "asc" ? "↑" : "↓"}</button>
      <div class="seg">
        <button class="icon-btn ${state.view === "grid" ? "active" : ""}" id="tb-grid" title="Grid view">${UI.icon("grid")}</button>
        <button class="icon-btn ${state.view === "list" ? "active" : ""}" id="tb-list" title="List view">${UI.icon("list")}</button>
      </div>
    </div>
    <div class="drop-hint">${UI.icon("upload")} Drop files here to upload to this folder</div>
    ${bodyHtml}`;

  $("#tb-sort").value = state.sortBy;
  refreshSelectionUi();
  $("#tb-sort").addEventListener("change", (e) => {
    state.sortBy = e.target.value;
    renderExplorer();
  });
  $("#tb-order").addEventListener("click", () => {
    state.order = state.order === "asc" ? "desc" : "asc";
    renderExplorer();
  });
  $("#tb-grid").addEventListener("click", () => setView("grid"));
  $("#tb-list").addEventListener("click", () => setView("list"));
  $("#tb-refresh").addEventListener("click", () => renderExplorer());
  $("#tb-selectall").addEventListener("click", selectAll);
  const nf = $("#tb-newfolder");
  if (nf) nf.addEventListener("click", newFolder);
  const up = $("#tb-upload");
  if (up) up.addEventListener("click", () => $("#file-input").click());

  wireEntryEvents();
}

function setView(v) {
  state.view = v;
  localStorage.setItem("uv.view", v);
  renderExplorer();
}

function breadcrumbItems() {
  const crumbs = [{ name: "Home", path: "" }];
  if (state.path) {
    let acc = "";
    for (const part of state.path.split("/")) {
      acc = acc ? `${acc}/${part}` : part;
      crumbs.push({ name: part, path: acc });
    }
  }
  return crumbs;
}

function emptyState(isSearch, isCategory) {
  if (isSearch)
    return `<div class="state">${UI.icon("search")}
      <div class="state-title">No results</div>
      <div class="state-sub">Nothing on this device matches “${UI.escapeHtml(state.query)}”.</div></div>`;
  if (isCategory)
    return `<div class="state">${UI.icon("folder")}
      <div class="state-title">No files in this category</div>
      <div class="state-sub">Files you add to the USB with matching extensions will appear here.</div></div>`;
  return `<div class="state">${UI.icon("folder-open")}
    <div class="state-title">This folder is empty</div>
    <div class="state-sub">Drag &amp; drop files here, or use Upload to add files to the USB.</div></div>`;
}

function renderErrorState(message, retry) {
  content().innerHTML = `
    <div class="state error">${UI.icon("warning")}
      <div class="state-title">Something went wrong</div>
      <div class="state-sub">${UI.escapeHtml(message)}</div>
      <button class="btn" id="err-retry">Try again</button>
    </div>`;
  $("#err-retry").addEventListener("click", retry);
}

function gridHtml(entries) {
  return `<div class="grid" id="entry-container">${entries.map(tileHtml).join("")}</div>`;
}

function tileHtml(e, idx) {
  const meta2 = e.is_dir ? "Folder" : UI.formatBytes(e.size);
  const thumb = !e.is_dir && e.previewable && isImage(e)
    ? `<div class="thumb"><img loading="lazy" src="${API.previewUrl(e.path)}" alt=""></div>`
    : `<div class="thumb">${UI.icon(UI.fileIconName(e), e.is_dir ? "folder" : "")}</div>`;
  return `
    <div class="tile" data-idx="${idx}" data-path="${UI.escapeHtml(e.path)}" data-dir="${e.is_dir ? 1 : 0}">
      <div class="t-check">${UI.icon("check")}</div>
      ${thumb}
      <div class="t-name" title="${UI.escapeHtml(e.name)}">${UI.escapeHtml(e.name)}</div>
      <div class="t-meta"><span>${meta2}</span><span>${UI.formatDate(e.modified_at)}</span></div>
    </div>`;
}

function isImage(e) {
  const ext = e.extension || UI.extOf(e.name);
  return ["jpg", "jpeg", "png", "gif", "webp"].includes(ext);
}

function listHtml(entries) {
  const rows = entries.map((e, idx) => `
    <div class="row" data-idx="${idx}" data-path="${UI.escapeHtml(e.path)}" data-dir="${e.is_dir ? 1 : 0}">
      <div class="r-icon"><span class="r-check">${UI.icon("check")}</span></div>
      <div class="r-name">${UI.icon(UI.fileIconName(e), e.is_dir ? "folder" : "")}<span title="${UI.escapeHtml(e.name)}">${UI.escapeHtml(e.name)}</span></div>
      <div class="r-size">${e.is_dir ? "—" : UI.formatBytes(e.size)}</div>
      <div class="r-date">${UI.formatDate(e.modified_at)}</div>
      <div class="r-more"><button class="icon-btn" data-more>${UI.icon("more")}</button></div>
    </div>`).join("");
  return `
    <div class="list" id="entry-container">
      <div class="list-head">
        <span></span>
        <span class="sortable ${state.sortBy === "name" ? "active" : ""}" data-sort="name">Name</span>
        <span class="sortable ${state.sortBy === "size" ? "active" : ""}" data-sort="size">Size</span>
        <span class="sortable ${state.sortBy === "modified" ? "active" : ""}" data-sort="modified">Modified</span>
        <span></span>
      </div>
      ${rows}
    </div>`;
}

/* ---- selection & entry interactions ------------------------------------- */
function wireEntryEvents() {
  const container = $("#entry-container");
  if (!container) return;

  container.querySelectorAll("[data-sort]").forEach((el) => {
    el.addEventListener("click", () => {
      const k = el.dataset.sort;
      if (state.sortBy === k) state.order = state.order === "asc" ? "desc" : "asc";
      else { state.sortBy = k; state.order = "asc"; }
      renderExplorer();
    });
  });

  container.querySelectorAll(".tile, .row").forEach((el) => {
    el.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-more]")) return;
      handleSelectClick(ev, parseInt(el.dataset.idx, 10), el.dataset.path);
    });
    el.addEventListener("dblclick", (ev) => {
      if (ev.target.closest("[data-more]")) return;
      const e = state.entries[parseInt(el.dataset.idx, 10)];
      if (e) openEntry(e);
    });
    el.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      const idx = parseInt(el.dataset.idx, 10);
      if (!state.selection.has(el.dataset.path)) {
        clearSelection(false);
        toggleSelect(el.dataset.path, idx, false);
      }
      showEntryMenu(ev.clientX, ev.clientY);
    });
    const moreBtn = el.querySelector("[data-more]");
    if (moreBtn) {
      moreBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const idx = parseInt(el.dataset.idx, 10);
        if (!state.selection.has(el.dataset.path)) {
          clearSelection(false);
          toggleSelect(el.dataset.path, idx, false);
        }
        const r = moreBtn.getBoundingClientRect();
        showEntryMenu(r.right - 190, r.bottom + 4);
      });
    }
  });

  container.addEventListener("click", (ev) => {
    if (ev.target === container) clearSelection(true);
  });
}

function currentItems() {
  return state.route === "trash" ? state.trash : state.entries;
}

function handleSelectClick(ev, idx, path) {
  if (ev.ctrlKey || ev.metaKey) {
    toggleSelect(path, idx, false);
  } else if (ev.shiftKey && state.anchor != null) {
    clearSelection(false);
    const items = currentItems() || [];
    const [a, b] = [state.anchor, idx].sort((x, y) => x - y);
    for (let i = a; i <= b; i++) {
      const e = items[i];
      if (e) state.selection.add(e.trash_path || e.path);
    }
    refreshSelectionUi();
  } else {
    clearSelection(false);
    toggleSelect(path, idx, false);
  }
}

function toggleSelect(path, idx, additive) {
  if (!additive) state.selection.clear();
  if (state.selection.has(path) && additive) state.selection.delete(path);
  else state.selection.add(path);
  state.anchor = idx;
  refreshSelectionUi();
}

function clearSelection(update = true) {
  state.selection.clear();
  state.anchor = null;
  if (update) refreshSelectionUi();
}

function selectAll() {
  state.entries.forEach((e) => state.selection.add(e.path));
  state.anchor = 0;
  refreshSelectionUi();
}

function refreshSelectionUi() {
  document.querySelectorAll(".tile, .row").forEach((el) => {
    el.classList.toggle("selected", state.selection.has(el.dataset.path));
  });
  const bar = $("#selection-bar");
  const n = state.selection.size;
  bar.hidden = n === 0;
  $("#selection-count").textContent = `${n} selected`;
  // the recycle bin only supports restore / purge; read-only hides write actions
  const trashMode = state.route === "trash";
  bar.querySelectorAll("[data-sel-action]").forEach((btn) => {
    const a = btn.dataset.selAction;
    if (trashMode) {
      btn.hidden = ["download", "copy", "move"].includes(a);
    } else {
      // download stays available in read-only mode — it never mutates
      btn.hidden = !state.writeEnabled && ["copy", "move", "delete"].includes(a);
    }
  });
}

function openEntry(e) {
  if (e.is_dir) {
    navigate(`#/files/${encodeURIComponent(e.path)}`);
  } else if (e.previewable) {
    openPreview(e.path, e.name);
  } else {
    downloadPath(e.path);
  }
}

function downloadPath(path) {
  const a = document.createElement("a");
  a.href = API.downloadUrl(path);
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/* ==========================================================================
   toolbar actions
   ========================================================================== */
async function newFolder() {
  const name = await UI.prompt("New folder", { label: "Folder name", confirmLabel: "Create" });
  if (!name) return;
  try {
    await API.mkdir(state.path, name);
    UI.toast(`Folder “${name}” created.`, "ok");
    renderExplorer();
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

async function doUpload(fileList) {
  if (!fileList || !fileList.length) return;
  if (state.route !== "files") {
    UI.toast("Open a folder (All Files) to upload into it.", "warn");
    return;
  }
  if (!state.ready) {
    UI.toast("USB device is not available.", "error");
    return;
  }
  if (!state.writeEnabled) {
    UI.toast("Read-only mode — enable write access in Settings to upload.", "warn");
    return;
  }
  const toast = UI.toast(`Uploading ${fileList.length} file(s)…`, "info", 0);
  try {
    const res = await API.upload(state.path, Array.from(fileList), false);
    toast.remove();
    UI.toast(`Uploaded ${res.uploaded} file(s).`, "ok");
    renderExplorer();
  } catch (e) {
    toast.remove();
    UI.toast(e.message, "error");
  }
}

async function copyOrMove(kind, paths) {
  if (!paths.length) return;
  const dest = await UI.pickFolder({
    title: kind === "copy" ? "Copy to…" : "Move to…",
    confirmLabel: kind === "copy" ? "Copy here" : "Move here",
    allowRoot: true,
    startPath: state.route === "files" ? state.path : "",
  });
  if (dest === null) return;
  try {
    const res = kind === "copy" ? await API.copy(paths, dest) : await API.move(paths, dest);
    const label = kind === "copy" ? "Copied" : "Moved";
    if (res.failed === 0) {
      UI.toast(`${label} ${res.completed} item(s).`, "ok");
    } else {
      const firstErr = res.results.find((r) => !r.ok);
      UI.toast(`${label} ${res.completed}; ${res.failed} failed — ${firstErr ? firstErr.error : ""}`, "error", 7000);
    }
    clearSelection(true);
    renderExplorer();
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

async function deletePaths(paths) {
  if (!paths.length) return;
  const msg = paths.length === 1
    ? `Move “${paths[0].split("/").pop()}” to the Recycle Bin?`
    : `Move ${paths.length} items to the Recycle Bin?`;
  const ok = await UI.confirm("Move to Recycle Bin", msg, {
    danger: true,
    confirmLabel: "Move to Recycle Bin",
  });
  if (!ok) return;
  try {
    const res = await API.remove(paths);
    if (res.failed === 0) UI.toast(`Moved ${res.completed} item(s) to the Recycle Bin.`, "ok");
    else {
      const firstErr = res.results.find((r) => !r.ok);
      UI.toast(`${res.failed} item(s) failed — ${firstErr ? firstErr.error : ""}`, "error", 7000);
    }
    clearSelection(true);
    if (state.route === "trash") renderTrash(); else renderExplorer();
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

async function renamePath(path) {
  const oldName = path.split("/").pop();
  const name = await UI.prompt("Rename", {
    label: "New name",
    value: oldName,
    confirmLabel: "Rename",
  });
  if (!name || name === oldName) return;
  try {
    await API.rename(path, name);
    UI.toast("Renamed.", "ok");
    renderExplorer();
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

function downloadMany(paths) {
  paths.forEach((p, i) => setTimeout(() => downloadPath(p), i * 250));
}

/* ==========================================================================
   context menu
   ========================================================================== */
function showEntryMenu(x, y) {
  const paths = Array.from(state.selection);
  const single = paths.length === 1 ? paths[0] : null;
  const entry = single ? state.entries.find((e) => e.path === single) : null;
  const isTrash = state.route === "trash";

  if (isTrash) {
    if (!state.writeEnabled) {
      UI.showContextMenu(x, y, [
        { icon: "info", label: "Read-only — writes disabled", disabled: true, onClick: () => {} },
      ]);
      return;
    }
    UI.showContextMenu(x, y, [
      { icon: "restore", label: "Restore", onClick: () => trashRestore(paths) },
      { separator: true },
      { icon: "trash", label: "Delete permanently…", danger: true, onClick: () => trashPurge(paths) },
    ]);
    return;
  }

  const canWrite = state.ready && state.writeEnabled;
  const items = [];
  if (entry) {
    items.push({
      icon: entry.is_dir ? "folder-open" : entry.previewable ? "eye" : "download",
      label: entry.is_dir ? "Open" : entry.previewable ? "Preview" : "Download",
      onClick: () => openEntry(entry),
    });
    if (canWrite) {
      items.push({ icon: "edit", label: "Rename…", onClick: () => renamePath(entry.path) });
    }
    items.push({ separator: true });
  }
  items.push({ icon: "download", label: `Download${paths.length > 1 ? ` (${paths.length})` : ""}`, onClick: () => downloadMany(paths) });
  if (canWrite) {
    items.push({ icon: "copy", label: "Copy to…", onClick: () => copyOrMove("copy", paths) });
    items.push({ icon: "move", label: "Move to…", onClick: () => copyOrMove("move", paths) });
    items.push({ separator: true });
    items.push({
      icon: "trash",
      label: `Move to Recycle Bin${paths.length > 1 ? ` (${paths.length})` : ""}`,
      danger: true,
      onClick: () => deletePaths(paths),
    });
  } else {
    items.push({
      icon: "info",
      label: "Read-only — writes disabled",
      disabled: true,
      onClick: () => {},
    });
  }
  UI.showContextMenu(x, y, items);
}

/* ==========================================================================
   selection toolbar & global keys
   ========================================================================== */
function wireSelectionBar() {
  $("#selection-bar").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-sel-action]");
    if (!btn) return;
    const paths = Array.from(state.selection);
    switch (btn.dataset.selAction) {
      case "download":
        downloadMany(paths);
        break;
      case "copy":
        copyOrMove("copy", paths);
        break;
      case "move":
        copyOrMove("move", paths);
        break;
      case "delete":
        deletePaths(paths);
        break;
      case "clear":
        clearSelection(true);
        break;
    }
  });
}

function onKeyDown(e) {
  if (e.key === "Escape") {
    if (!$("#preview-overlay").hidden) { closePreview(); return; }
    if (!$("#modal-overlay").hidden) { UI.closeModal(null); return; }
    UI.hideContextMenu();
    if (state.selection.size) clearSelection(true);
    return;
  }
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (!$("#modal-overlay").hidden) return;

  if (e.key === "Delete" && state.selection.size && state.route !== "settings") {
    e.preventDefault();
    if (!state.writeEnabled) {
      UI.toast("Read-only mode — enable write access in Settings.", "warn");
      return;
    }
    if (state.route === "trash") trashPurge(Array.from(state.selection));
    else deletePaths(Array.from(state.selection));
  }
  if ((e.ctrlKey || e.metaKey) && e.key === "a" && state.route !== "settings") {
    if (state.route === "trash") return;
    e.preventDefault();
    selectAll();
  }
}

/* ==========================================================================
   upload: file input + drag & drop
   ========================================================================== */
function wireDragDrop() {
  $("#file-input").addEventListener("change", (e) => {
    doUpload(e.target.files);
    e.target.value = "";
  });

  let dragDepth = 0;
  document.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer || !Array.from(e.dataTransfer.types).includes("Files")) return;
    e.preventDefault();
    dragDepth++;
    if (state.route === "files") content().classList.add("dragging");
  });
  document.addEventListener("dragleave", (e) => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) content().classList.remove("dragging");
  });
  document.addEventListener("dragover", (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) e.preventDefault();
  });
  document.addEventListener("drop", (e) => {
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    e.preventDefault();
    dragDepth = 0;
    content().classList.remove("dragging");
    doUpload(e.dataTransfer.files);
  });
}

/* ==========================================================================
   preview
   ========================================================================== */
function openPreview(path, name) {
  const overlay = $("#preview-overlay");
  $("#preview-name").textContent = name || path.split("/").pop();
  $("#preview-download").href = API.downloadUrl(path);
  const body = $("#preview-body");
  body.innerHTML = `<div class="preview-loading">Loading preview…</div>`;
  overlay.hidden = false;

  const ext = UI.extOf(name || path);
  const url = API.previewUrl(path);

  if (["jpg", "jpeg", "png", "gif", "webp"].includes(ext)) {
    body.innerHTML = "";
    const img = document.createElement("img");
    img.src = url;
    img.alt = name;
    img.onerror = () => {
      body.innerHTML = `<div class="state error">${UI.icon("warning")}<div class="state-sub">Could not load image.</div></div>`;
    };
    body.appendChild(img);
  } else if (["mp4", "webm"].includes(ext)) {
    body.innerHTML = "";
    const video = document.createElement("video");
    video.src = url;
    video.controls = true;
    video.autoplay = true;
    video.onerror = () => {
      body.innerHTML = `<div class="state error">${UI.icon("warning")}<div class="state-sub">Could not play video.</div></div>`;
    };
    body.appendChild(video);
  } else if (ext === "pdf") {
    body.innerHTML = `<iframe src="${url}" title="${UI.escapeHtml(name || "PDF")}"></iframe>`;
  } else if (["txt", "json", "csv"].includes(ext)) {
    fetch(url)
      .then((r) => {
        if (!r.ok) throw new Error("Could not load file.");
        return r.text();
      })
      .then((text) => {
        const pre = document.createElement("pre");
        // textContent — never innerHTML: uploaded content must not execute.
        pre.textContent = text.length > 400_000
          ? text.slice(0, 400_000) + "\n\n… (truncated)"
          : text;
        body.innerHTML = "";
        body.appendChild(pre);
      })
      .catch((err) => {
        body.innerHTML = `<div class="state error">${UI.icon("warning")}<div class="state-sub">${UI.escapeHtml(err.message)}</div></div>`;
      });
  } else {
    body.innerHTML = `<div class="state">${UI.icon("document")}<div class="state-sub">No preview available for this file type.</div></div>`;
  }
}

function closePreview() {
  const body = $("#preview-body");
  body.innerHTML = ""; // stops video playback
  $("#preview-overlay").hidden = true;
}

function wirePreview() {
  $("#preview-close").addEventListener("click", closePreview);
  $("#preview-overlay").addEventListener("click", (e) => {
    if (e.target === $("#preview-overlay")) closePreview();
  });
}

function wireModal() {
  $("#modal-close").addEventListener("click", () => UI.closeModal(null));
  $("#modal-overlay").addEventListener("click", (e) => {
    if (e.target === $("#modal-overlay")) UI.closeModal(null);
  });
}

document.addEventListener("click", (e) => {
  if (!e.target.closest("#context-menu") && !e.target.closest("[data-more]")) {
    UI.hideContextMenu();
  }
});

/* ==========================================================================
   trash view
   ========================================================================== */
async function renderTrash() {
  renderHeaderTitle("Recycle Bin");
  skeleton();
  let items;
  try {
    items = await API.trash();
  } catch (e) {
    renderErrorState(e.message, renderTrash);
    return;
  }
  state.trash = items;
  state.selection.clear();
  state.anchor = null;

  const c = content();
  if (!items.length) {
    c.innerHTML = `
      <div class="state">${UI.icon("trash")}
        <div class="state-title">Recycle Bin is empty</div>
        <div class="state-sub">Deleted files are moved here first so you can restore them.</div>
      </div>`;
    return;
  }

  const rows = items.map((t, idx) => `
    <div class="row" data-idx="${idx}" data-path="${UI.escapeHtml(t.trash_path)}" data-dir="0">
      <div class="r-icon"><span class="r-check">${UI.icon("check")}</span></div>
      <div class="r-name">${UI.icon(t.is_dir ? "folder" : "document", t.is_dir ? "folder" : "")}<span title="${UI.escapeHtml(t.filename)}">${UI.escapeHtml(t.filename)}</span></div>
      <div class="r-size">${t.is_dir ? "—" : UI.formatBytes(t.file_size)}</div>
      <div class="r-date">${UI.formatDate(t.deleted_at)}</div>
      <div class="r-more" style="display:flex;gap:2px">
        <button class="icon-btn" data-restore title="Restore">${UI.icon("restore")}</button>
        <button class="icon-btn danger" data-purge title="Delete permanently">${UI.icon("trash")}</button>
      </div>
    </div>`).join("");

  c.innerHTML = `
    <div class="trash-note">${UI.icon("info")}
      <span>Items stay on the USB drive inside its recycle bin until you restore or permanently delete them.</span>
    </div>
    <div class="toolbar">
      <button class="icon-btn" id="tb-refresh" title="Refresh">${UI.icon("refresh")}</button>
      <div class="spacer"></div>
      <span class="sub" style="color:var(--text-faint);font-size:12.5px">${items.length} item${items.length === 1 ? "" : "s"}</span>
    </div>
    <div class="list" id="entry-container">
      <div class="list-head">
        <span></span><span>Name</span><span>Size</span><span>Deleted</span><span></span>
      </div>
      ${rows}
    </div>`;

  $("#tb-refresh").addEventListener("click", renderTrash);
  refreshSelectionUi();

  c.querySelectorAll(".row").forEach((el) => {
    const idx = parseInt(el.dataset.idx, 10);
    el.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-restore]") || ev.target.closest("[data-purge]")) return;
      handleSelectClick(ev, idx, el.dataset.path);
    });
    el.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      if (!state.selection.has(el.dataset.path)) {
        clearSelection(false);
        toggleSelect(el.dataset.path, idx, false);
      }
      showEntryMenu(ev.clientX, ev.clientY);
    });
    const restoreBtn = el.querySelector("[data-restore]");
    if (restoreBtn) restoreBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      trashRestore([el.dataset.path]);
    });
    const purgeBtn = el.querySelector("[data-purge]");
    if (purgeBtn) purgeBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      trashPurge([el.dataset.path]);
    });
  });
}

async function trashRestore(paths) {
  if (!paths.length) return;
  let ok = 0;
  const errors = [];
  for (const p of paths) {
    try {
      await API.trashRestore(p);
      ok++;
    } catch (e) {
      errors.push(`${p.split("/").pop()}: ${e.message}`);
    }
  }
  if (ok) UI.toast(`Restored ${ok} item(s).`, "ok");
  if (errors.length) UI.toast(errors[0], "error", 7000);
  clearSelection(true);
  renderTrash();
}

async function trashPurge(paths) {
  if (!paths.length) return;
  const msg = paths.length === 1
    ? `Permanently delete “${paths[0].split("/").pop()}”? This cannot be undone.`
    : `Permanently delete ${paths.length} items? This cannot be undone.`;
  const ok = await UI.confirm("Delete permanently", msg, {
    danger: true,
    confirmLabel: "Delete forever",
  });
  if (!ok) return;
  try {
    const res = await API.trashPurge(paths, true);
    if (res.failed === 0) UI.toast(`Permanently deleted ${res.completed} item(s).`, "ok");
    else {
      const firstErr = res.results.find((r) => !r.ok);
      UI.toast(`${res.failed} failed — ${firstErr ? firstErr.error : ""}`, "error", 7000);
    }
  } catch (e) {
    UI.toast(e.message, "error");
  }
  clearSelection(true);
  renderTrash();
}

/* ==========================================================================
   settings view
   ========================================================================== */
async function renderSettings() {
  renderHeaderTitle("Settings");
  const s = state.device || {};
  const c = content();

  c.innerHTML = `
    <div class="page-head"><h1>Storage Settings</h1></div>
    <div class="settings-section">
      <div class="card">
        <h2>USB device</h2>
        <div class="device-row" style="margin-bottom:14px">
          <div class="device-icon">${UI.icon("usb")}</div>
          <div class="device-meta">
            <div class="device-name">${UI.escapeHtml(s.device_name || "No device registered")}</div>
            <div class="device-path">${UI.escapeHtml(s.mount_path || "—")}</div>
            <div class="device-badges">${deviceBadges(s)}</div>
          </div>
        </div>
        <div class="kv">
          <span class="k">Volume identifier</span><span class="v">${UI.escapeHtml(s.volume_identifier || "—")}</span>
          <span class="k">Filesystem</span><span class="v">${UI.escapeHtml(s.filesystem_type || "—")}</span>
          <span class="k">Last seen</span><span class="v">${s.last_seen_at ? UI.formatDate(s.last_seen_at) : "—"}</span>
          <span class="k">Status</span><span class="v">${UI.escapeHtml(s.message || "—")}</span>
        </div>
      </div>

      <div class="card">
        <h2>Write access</h2>
        <div class="toggle-row">
          <div class="toggle-meta">
            <div class="toggle-title">Allow write operations on the USB</div>
            <div class="toggle-hint">
              When off (read-only safety mode), uploads, copies, moves, renames,
              folder creation, deletes, restores and permanent deletions are all
              blocked by the server. Browsing, previews and downloads stay available.
              New devices always start in read-only mode.
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:10px">
            <span class="mode-badge ${s.write_enabled ? "rw" : "ro"}" id="mode-badge">
              ${s.write_enabled ? "WRITES ON" : "READ-ONLY"}
            </span>
            <button class="switch" id="write-switch" role="switch"
                    aria-checked="${s.write_enabled ? "true" : "false"}"
                    title="Toggle write access"></button>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>Register a storage location</h2>
        <div class="field-row">
          <label for="reg-path">USB mount path</label>
          <input class="input" id="reg-path" placeholder="/media/you/USB or E:\\" spellcheck="false"
                 value="${UI.escapeHtml(s.mount_path || "")}">
          <div class="hint">Absolute path of the mounted USB drive. Linux Mint example:
            <code>/media/$USER/LABEL</code> · Windows example: <code>E:\\</code></div>
        </div>
        <div class="field-row">
          <label for="reg-name">Device name (optional)</label>
          <input class="input" id="reg-name" placeholder="USB Storage" value="${UI.escapeHtml(s.device_name || "")}">
        </div>
        <div class="actions-row">
          <button class="btn btn-primary" id="reg-btn">${UI.icon("usb")} Register device</button>
          <button class="btn" id="sync-btn" ${s.state === "ready" ? "" : "disabled"}>${UI.icon("refresh")} Sync metadata</button>
        </div>
        <div class="field-error" id="reg-error"></div>
      </div>

      <div class="card">
        <h2>Security</h2>
        <div class="kv">
          <span class="k">Server binding</span><span class="v">127.0.0.1 (loopback only)</span>
          <span class="k">Path validation</span><span class="v">Traversal &amp; symlink escapes blocked</span>
          <span class="k">File contents in database</span><span class="v">Never — metadata only</span>
          <span class="k">Recycle bin</span><span class="v">${UI.escapeHtml(".usb-vault-trash")} (inside the USB)</span>
        </div>
      </div>
    </div>`;

  $("#reg-btn").addEventListener("click", registerDevice);
  $("#write-switch").addEventListener("click", toggleWriteMode);
  $("#sync-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Syncing…";
    try {
      const r = await API.deviceSync();
      UI.toast(`Indexed ${r.indexed} item(s), removed ${r.removed} stale record(s).`, "ok");
      pollStatus(false);
    } catch (err) {
      UI.toast(err.message, "error");
    } finally {
      btn.innerHTML = `${UI.icon("refresh")} Sync metadata`;
      btn.disabled = state.device && state.device.state !== "ready";
    }
  });
}

/** Global read-only toggle — activation always requires confirmation. */
async function toggleWriteMode() {
  const enabling = !state.writeEnabled;
  if (enabling) {
    const ok = await UI.confirm(
      "Enable write access",
      "This allows modifying files on the USB drive (upload, copy, move, rename, " +
        "create, delete, restore, permanent delete). You can return to read-only " +
        "mode at any time.",
      { confirmLabel: "Enable writes" }
    );
    if (!ok) return;
  }
  try {
    await API.deviceWriteMode(enabling);
    // pollStatus detects the write-mode change, toasts and re-renders
    await pollStatus(false);
  } catch (e) {
    UI.toast(e.message, "error");
  }
}

async function registerDevice() {
  const path = $("#reg-path").value.trim();
  const name = $("#reg-name").value.trim();
  const errEl = $("#reg-error");
  errEl.textContent = "";
  if (!path) {
    errEl.textContent = "Enter the USB mount path.";
    return;
  }
  const btn = $("#reg-btn");
  btn.disabled = true;
  btn.textContent = "Registering…";
  try {
    const res = await API.deviceRegister(path, name || null);
    if (res.sync && res.sync.skipped) {
      UI.toast(`Registered, but sync was skipped: ${res.sync.reason}`, "warn", 7000);
    } else if (res.sync) {
      UI.toast(`Device registered — indexed ${res.sync.indexed} item(s).`, "ok");
    } else {
      UI.toast("Device registered.", "ok");
    }
    await pollStatus(false);
    renderSettings();
  } catch (e) {
    errEl.textContent = e.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = `${UI.icon("usb")} Register device`;
  }
}
