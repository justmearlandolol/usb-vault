# USB Vault — Security Model

Threat model: a **local, single-user** application whose inputs come from a
browser (and therefore from any page or process that can make the user's
browser call `127.0.0.1:8000`). File contents on the USB may be untrusted.

## Controls

### 1. Network exposure
- Uvicorn binds to `127.0.0.1` only (`scripts/run_dev.sh`, `run_dev.ps1`,
  `HOST` setting) — never `0.0.0.0`.
- No CORS is enabled: only same-origin (the app's own pages) call the API.
- Optional `STRICT_HOST_CHECK=true` middleware rejects requests whose
  `Host` header is not loopback (DNS-rebinding guard).

### 2. Path handling (`backend/app/core/security.py`)
Every client-supplied path goes through:

1. `normalize_relative_path()` — rejects absolute paths, drive letters
   (`C:`), UNC paths (`\\`), `..` segments, null/control characters,
   over-long segments and over-deep paths.
2. `resolve_within_root()` — joins to the registered root and resolves with
   `os.path.realpath()` (follows *all* symlink components, including broken
   ones), then asserts the canonical result is the root or beneath it.
   Missing targets are allowed only where the operation requires them.
3. Filename rules — no separators, no `.`/`..`, no control chars, ≤ 255
   bytes, no Windows reserved device names (`CON`, `NUL`, `COM1`…), no
   trailing dot/space (Windows compatibility), reserved internal prefixes
   (`.usb-vault-*`).

Consequences:
- `../etc/passwd`, `/etc/passwd`, `C:\Windows`, `a/../../b` → **400**
- symlink to `/etc` (dir or file) inside the root → **400** (never followed)
- broken symlink → **404**, not a crash

### 3. Preview / content safety
- Preview MIME types come from an **allow-list**
  (jpg, jpeg, png, gif, webp, mp4, webm, pdf, txt, json, csv).
  Everything else → **415**, so `.html`/`.svg`/`.exe` are never rendered.
- Text-like types are served as `text/plain` or `application/json` with
  `X-Content-Type-Options: nosniff` — an uploaded file can never execute
  script in the app origin.
- Text previews are inserted with `textContent` (never `innerHTML`).
- Files are never executed by the backend; no shell interpolation anywhere.
- Streaming responses only — file bodies are read in 1 MiB chunks; HTTP
  `Range` lets the browser seek without downloading whole media files.

### 3b. Read-only safety mode (default)

- Every newly registered device is created with `devices.write_enabled =
  false`. While false, `runtime.require_writable()` — called at the top of
  **every** mutating service function (upload, copy, move, rename, mkdir,
  delete, restore, purge) — raises `403 read_only_mode`. Reads (list, search,
  metadata, download, preview, sync, status) use `require_ready()` and stay
  available.
- Activation is explicit: `POST /api/device/write-mode {"enabled": true}`
  from the Settings toggle (UI adds a confirmation dialog). The flag is
  persisted, survives restarts, is preserved on re-registration of the same
  volume, and a *new* registration always defaults back to read-only.
- Disconnection (`503`) and identity mismatch (`409`) are checked *before*
  the write flag, so device-level protection always takes precedence.
- The frontend reflects the mode (banner, status pill, disabled controls,
  filtered menus) but is **never** the enforcement point.

### 4. Destructive operations
| Operation | Guard |
|---|---|
| Delete | Only *moves* to `.usb-vault-trash/` on the same volume (`os.replace`). |
| Permanent delete | Restricted to trash paths + explicit `confirm: true`; otherwise 400. |
| Copy | Temp name → size (+ SHA-256 up to 1 GiB) verification → atomic rename; source untouched on failure. |
| Move | Destination collision/parent checks first; atomic `os.replace`; source removed only after the destination exists. |
| Upload | Filename sanitized to basename, size-capped (`MAX_UPLOAD_BYTES`), written to hidden temp then renamed; conflicts → 409 unless `overwrite=true`. |
| Registration | Path must exist and be a directory; never formats or partitions anything. |

### 5. Information disclosure
- Errors are mapped to a JSON envelope carrying only a curated message —
  absolute paths, SQL, and tracebacks never reach the client (covered by
  `test_error_responses_do_not_leak_paths`).
- Server logs (local only) contain full tracebacks for debugging.
- `.env` is git-ignored; `.env.example` ships placeholders only.

### 6. Data integrity
- PostgreSQL holds metadata only; the database can be rebuilt from the USB
  at any time (`POST /api/device/sync`).
- Disconnection or identity mismatch **freezes** writes and preserves all
  rows — a missing device is never treated as an empty directory, and
  metadata is never auto-deleted because a device is absent.
- Volume identity (UUID / device number / volume serial) is re-verified on
  startup and on every status poll; a mismatched volume yields `409` for all
  operations until the user re-registers.

### Not in scope
- Multi-user access control / authentication (single local user).
- Encryption at rest (delegated to the OS/filesystem).
- Malware scanning of uploaded files.
