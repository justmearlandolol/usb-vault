/* USB Vault — UI primitives: formatting, toasts, dialogs, context menu */
"use strict";

const UI = {
  // ---- formatting ------------------------------------------------------
  formatBytes(n) {
    if (n === 0 || n == null) return "0 B";
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    const i = Math.min(Math.floor(Math.log(Math.abs(n)) / Math.log(1024)), units.length - 1);
    const v = n / Math.pow(1024, i);
    return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(v >= 10 ? 1 : 2)} ${units[i]}`;
  },

  formatDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    const now = new Date();
    const diff = (now - d) / 1000;
    if (diff < 60) return "just now";
    if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
    if (diff < 86400 && d.getDate() === now.getDate()) return `${Math.floor(diff / 3600)} hours ago`;
    const sameYear = d.getFullYear() === now.getFullYear();
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      ...(sameYear ? {} : { year: "numeric" }),
      hour: "2-digit",
      minute: "2-digit",
    });
  },

  escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s == null ? "" : String(s);
    return div.innerHTML;
  },

  icon(name, cls = "") {
    return `<svg class="icon ${cls}"><use href="#i-${name}"></use></svg>`;
  },

  extOf(name) {
    const i = name.lastIndexOf(".");
    return i > 0 ? name.slice(i + 1).toLowerCase() : "";
  },

  fileIconName(entry) {
    if (entry.is_dir) return "folder";
    const e = entry.extension || UI.extOf(entry.name);
    if (["jpg", "jpeg", "png", "gif", "webp", "bmp", "svg"].includes(e)) return "image";
    if (["mp4", "webm", "mkv", "avi", "mov"].includes(e)) return "video";
    if (["zip", "7z", "tar", "gz", "xz", "rar", "iso", "deb", "rpm"].includes(e)) return "download-view";
    if (["exe", "msi", "sh", "run", "appimage"].includes(e)) return "settings";
    if (e === "pdf") return "document";
    if (["txt", "json", "csv", "md", "doc", "docx", "odt", "rtf", "xls", "xlsx", "ppt", "pptx"].includes(e)) return "document";
    return "document";
  },

  // ---- toasts ----------------------------------------------------------
  toast(message, type = "info", timeout = 4200) {
    const root = document.getElementById("toasts");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    const iconName = type === "ok" ? "check" : type === "error" ? "warning" : "info";
    el.innerHTML =
      UI.icon(iconName) +
      `<div class="t-body">${UI.escapeHtml(message)}</div>` +
      `<button class="icon-btn t-close">${UI.icon("x")}</button>`;
    const close = () => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 220);
    };
    el.querySelector(".t-close").addEventListener("click", close);
    root.appendChild(el);
    if (timeout) setTimeout(close, timeout);
    return el;
  },

  // ---- modal plumbing --------------------------------------------------
  _modalResolve: null,

  _openModal(title, bodyHtml, buttons, opts = {}) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("modal-overlay");
      const modal = document.getElementById("modal");
      document.getElementById("modal-title").textContent = title;
      document.getElementById("modal-body").innerHTML = bodyHtml;
      const foot = document.getElementById("modal-foot");
      foot.innerHTML = "";
      UI._modalResolve = resolve;

      const close = (value) => {
        overlay.hidden = true;
        modal.classList.remove("wide");
        UI._modalResolve = null;
        document.removeEventListener("keydown", onKey);
        resolve(value);
      };
      UI._closeModal = close;

      const onKey = (e) => {
        if (e.key === "Escape" && !overlay.hidden) {
          e.stopPropagation();
          close(opts.escapeValue !== undefined ? opts.escapeValue : null);
        }
        if (e.key === "Enter" && opts.enterSubmits && !overlay.hidden) {
          const primary = foot.querySelector(".btn-primary, .btn-danger");
          if (primary) primary.click();
        }
      };
      document.addEventListener("keydown", onKey);

      for (const b of buttons) {
        const btn = document.createElement("button");
        btn.className = `btn ${b.cls || ""}`;
        btn.textContent = b.label;
        btn.addEventListener("click", () => close(b.value));
        foot.appendChild(btn);
      }
      if (opts.wide) modal.classList.add("wide");
      overlay.hidden = false;
      const input = document.getElementById("modal-body").querySelector("input");
      if (input) {
        input.focus();
        input.select && input.select();
      }
      opts.onOpen && opts.onOpen(close);
    });
  },

  closeModal(value) {
    if (UI._closeModal) UI._closeModal(value);
  },

  confirm(title, message, { danger = false, confirmLabel = "Confirm" } = {}) {
    return UI._openModal(
      title,
      `<div>${UI.escapeHtml(message)}</div>`,
      [
        { label: "Cancel", value: false },
        { label: confirmLabel, value: true, cls: danger ? "btn-danger" : "btn-primary" },
      ],
      { enterSubmits: true, escapeValue: false }
    );
  },

  prompt(title, { label = "Name", value = "", confirmLabel = "Save", validate } = {}) {
    return UI._openModal(
      title,
      `<div class="field-row">
         <label>${UI.escapeHtml(label)}</label>
         <input class="input" id="prompt-input" value="${UI.escapeHtml(value)}" spellcheck="false" autocomplete="off">
         <div class="field-error" id="prompt-error"></div>
       </div>`,
      [
        { label: "Cancel", value: null },
        { label: confirmLabel, value: "__submit__", cls: "btn-primary" },
      ],
      {
        enterSubmits: true,
        escapeValue: null,
        onOpen: (close) => {
          const input = document.getElementById("prompt-input");
          const err = document.getElementById("prompt-error");
          const submit = () => {
            const v = input.value.trim();
            let problem = null;
            if (!v) problem = "Name cannot be empty.";
            else if (v.includes("/") || v.includes("\\")) problem = "Name cannot contain path separators.";
            else if (v === "." || v === "..") problem = "Invalid name.";
            else if (validate) problem = validate(v);
            if (problem) {
              err.textContent = problem;
              input.classList.add("error");
              return;
            }
            close(v);
          };
          // intercept the submit button
          const foot = document.getElementById("modal-foot");
          foot.querySelector(".btn-primary").addEventListener("click", (e) => {
            e.stopImmediatePropagation();
            submit();
          }, true);
          input.addEventListener("input", () => {
            err.textContent = "";
            input.classList.remove("error");
          });
        },
      }
    );
  },

  // ---- context menu ----------------------------------------------------
  showContextMenu(x, y, items) {
    const menu = document.getElementById("context-menu");
    menu.innerHTML = "";
    for (const it of items) {
      if (it.separator) {
        const sep = document.createElement("div");
        sep.className = "ctx-sep";
        menu.appendChild(sep);
        continue;
      }
      const el = document.createElement("div");
      el.className = `ctx-item ${it.danger ? "danger" : ""}`;
      el.innerHTML = `${UI.icon(it.icon)}<span>${UI.escapeHtml(it.label)}</span>`;
      if (it.disabled) el.classList.add("disabled");
      el.addEventListener("click", () => {
        UI.hideContextMenu();
        it.onClick && it.onClick();
      });
      menu.appendChild(el);
    }
    menu.hidden = false;
    // keep on screen
    const rect = menu.getBoundingClientRect();
    const px = Math.min(x, window.innerWidth - rect.width - 8);
    const py = Math.min(y, window.innerHeight - rect.height - 8);
    menu.style.left = `${Math.max(4, px)}px`;
    menu.style.top = `${Math.max(4, py)}px`;
  },

  hideContextMenu() {
    document.getElementById("context-menu").hidden = true;
  },

  // ---- folder picker (for copy/move destination) ------------------------
  /**
   * Opens a folder picker dialog. Resolves to a relative path ("" = root)
   * or null if cancelled.
   */
  pickFolder({ title = "Choose destination", confirmLabel = "Select", allowRoot = true, startPath = "" } = {}) {
    return new Promise((resolve) => {
      let current = startPath || "";
      let chosen = null;

      const render = () => {
        const body = document.getElementById("modal-body");
        const crumbs = [{ name: "Home", path: "" }];
        if (current) {
          let acc = "";
          for (const part of current.split("/")) {
            acc = acc ? `${acc}/${part}` : part;
            crumbs.push({ name: part, path: acc });
          }
        }
        const crumbHtml = crumbs
          .map(
            (c, i) =>
              `${i ? '<span class="crumb-sep">' + UI.icon("chevron-right") + "</span>" : ""}` +
              `<span class="pc" data-p="${UI.escapeHtml(c.path)}">${UI.escapeHtml(c.name)}</span>`
          )
          .join("");

        body.innerHTML = `
          <div class="picker-crumb">${crumbHtml}</div>
          <div class="picker-list" id="picker-list"><div class="picker-empty">Loading…</div></div>`;

        body.querySelectorAll(".pc").forEach((el) => {
          el.addEventListener("click", () => {
            current = el.dataset.p;
            chosen = null;
            render();
          });
        });

        API.list(current, { sortBy: "name", order: "asc" })
          .then((data) => {
            const folders = data.entries.filter((e) => e.is_dir);
            const list = document.getElementById("picker-list");
            if (!list) return;
            if (!folders.length) {
              list.innerHTML = `<div class="picker-empty">No subfolders here</div>`;
            } else {
              list.innerHTML = "";
              for (const f of folders) {
                const item = document.createElement("div");
                item.className = "picker-item";
                item.innerHTML = `${UI.icon("folder")}<span>${UI.escapeHtml(f.name)}</span>`;
                item.addEventListener("dblclick", () => {
                  current = f.path;
                  chosen = null;
                  render();
                });
                item.addEventListener("click", () => {
                  list.querySelectorAll(".picker-item").forEach((x) => x.classList.remove("active"));
                  item.classList.add("active");
                  chosen = f.path;
                  updateFooter();
                });
                list.appendChild(item);
              }
            }
            updateFooter();
          })
          .catch((e) => {
            const list = document.getElementById("picker-list");
            if (list) list.innerHTML = `<div class="picker-empty">${UI.escapeHtml(e.message)}</div>`;
          });
      };

      const updateFooter = () => {
        const foot = document.getElementById("modal-foot");
        const sel = foot.querySelector("[data-role=select]");
        if (sel) {
          const target = chosen || current;
          sel.disabled = !chosen && current === "" && !allowRoot;
          sel.textContent = `${confirmLabel}: /${target}`;
        }
      };

      UI._openModal(
        title,
        `<div class="picker-crumb"></div><div class="picker-list"></div>`,
        [
          { label: "Cancel", value: null },
          {
            label: confirmLabel,
            value: "__pick__",
            cls: "btn-primary",
          },
        ],
        {
          wide: true,
          escapeValue: null,
          onOpen: (close) => {
            const foot = document.getElementById("modal-foot");
            const selBtn = foot.querySelector(".btn-primary");
            selBtn.setAttribute("data-role", "select");
            // rewire: resolve with the picked folder (or current/"" for root)
            selBtn.addEventListener(
              "click",
              (e) => {
                e.stopImmediatePropagation();
                const target = chosen || (allowRoot ? current : null);
                if (target === null && !allowRoot) return;
                close(target || "");
              },
              true
            );
            render();
          },
        }
      ).then((v) => resolve(v));
    });
  },
};
