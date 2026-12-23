/* USB Vault — API client (fetch wrapper with envelope handling) */
"use strict";

class ApiError extends Error {
  constructor(message, code, status) {
    super(message);
    this.code = code || "error";
    this.status = status || 0;
  }
}

const API = {
  async _request(method, url, body, isForm = false) {
    const opts = { method, headers: {} };
    if (body !== undefined && body !== null) {
      if (isForm) {
        opts.body = body; // FormData sets its own content-type
      } else {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      throw new ApiError("Cannot reach the USB Vault server.", "network", 0);
    }
    let payload = null;
    try {
      payload = await res.json();
    } catch (e) {
      /* non-JSON body */
    }
    if (!res.ok || (payload && payload.success === false)) {
      const err = (payload && payload.error) || {};
      throw new ApiError(
        err.message || `Request failed (${res.status})`,
        err.code || "http_error",
        res.status
      );
    }
    return payload ? payload.data : null;
  },

  // ---- system ----------------------------------------------------------
  health: () => API._request("GET", "/api/health"),

  // ---- device ----------------------------------------------------------
  deviceStatus: () => API._request("GET", "/api/device/status"),
  deviceStorage: () => API._request("GET", "/api/device/storage"),
  deviceRegister: (mountPath, deviceName) =>
    API._request("POST", "/api/device/register", {
      mount_path: mountPath,
      device_name: deviceName || null,
    }),
  deviceSync: () => API._request("POST", "/api/device/sync", {}),
  deviceWriteMode: (enabled) =>
    API._request("POST", "/api/device/write-mode", { enabled: !!enabled }),

  // ---- files -----------------------------------------------------------
  list: (path = "", opts = {}) => {
    const params = new URLSearchParams();
    if (path) params.set("path", path);
    if (opts.sortBy) params.set("sort_by", opts.sortBy);
    if (opts.order) params.set("order", opts.order);
    if (opts.category) params.set("category", opts.category);
    const qs = params.toString();
    return API._request("GET", "/api/files" + (qs ? "?" + qs : ""));
  },
  search: (q) =>
    API._request("GET", "/api/files/search?" + new URLSearchParams({ q })),
  overview: () => API._request("GET", "/api/files/overview"),
  metadata: (path) =>
    API._request("GET", "/api/files/metadata?" + new URLSearchParams({ path })),
  downloadUrl: (path) =>
    "/api/files/download?" + new URLSearchParams({ path }),
  previewUrl: (path) =>
    "/api/files/preview?" + new URLSearchParams({ path }),

  upload: (destination, files, overwrite = false) => {
    const fd = new FormData();
    fd.append("destination", destination || "");
    fd.append("overwrite", overwrite ? "true" : "false");
    for (const f of files) fd.append("files", f, f.name);
    return API._request("POST", "/api/files/upload", fd, true);
  },
  copy: (paths, destination) =>
    API._request("POST", "/api/files/copy", { paths, destination: destination || "" }),
  move: (paths, destination) =>
    API._request("POST", "/api/files/move", { paths, destination: destination || "" }),
  rename: (path, newName) =>
    API._request("POST", "/api/files/rename", { path, new_name: newName }),
  mkdir: (parent, name) =>
    API._request("POST", "/api/files/folder", { parent: parent || "", name }),
  remove: (paths) => API._request("DELETE", "/api/files", { paths }),

  // ---- trash -----------------------------------------------------------
  trash: () => API._request("GET", "/api/trash"),
  trashRestore: (path) =>
    API._request("POST", "/api/trash/restore", { path }),
  trashPurge: (paths, confirm = true) =>
    API._request("DELETE", "/api/trash/permanent", { paths, confirm }),
};
