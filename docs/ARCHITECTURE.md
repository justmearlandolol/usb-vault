# USB Vault — Architecture

## Layers

| Layer | Location | Responsibility |
|---|---|---|
| Presentation | `frontend/` | SPA shell: routing, views, selection, dialogs. Talks **only** to the REST API. |
| API | `backend/app/api/` | Request validation, envelope responses, streaming file responses, error mapping. |
| Services | `backend/app/services/` | Business rules: registration, listing/sorting, verified copy/move, recycle bin, metadata sync, operation records. |
| Storage | `backend/app/storage/` | The **only** code that touches the USB filesystem. `StorageAdapter` ABC + `LocalStorageAdapter` implementation + cross-platform volume identification. |
| Core | `backend/app/core/` | Settings, safe exception types, path-security primitives. |
| Database | `backend/app/models/`, `backend/app/database/` | Metadata-only schema (devices, files, operations, trash_items). |

## Key invariants

1. **USB filesystem = source of truth.** Listings, previews, downloads and
   dashboard statistics are computed from the real filesystem, never from
   PostgreSQL rows. The database is a rebuildable index.
2. **Backend-only filesystem access.** The frontend submits *relative* paths;
   the backend re-validates every one of them against the registered root
   before any `open`/`stat`/`mkdir` call.
3. **One active device registration.** `devices.is_active` marks the current
   registration; `runtime.VaultRuntime` caches it in memory and re-verifies
   the live volume identity against `volume_identifier` on every status
   computation.
4. **No destructive operation without a safety net.**
   - copy → temp name → verify (size + SHA-256 ≤ 1 GiB) → atomic rename
   - move → destination verified → `os.replace` (atomic on volume)
   - delete → moved into `.usb-vault-trash/` inside the USB
   - purge → only reachable for trash paths, requires `confirm: true`
   - existing files are never overwritten without an explicit flag
5. **Read-only by default.** `devices.write_enabled` starts `false`; every
   mutating service entry point calls `runtime.require_writable()`
   (ready → identity → write-flag), which raises `403 read_only_mode` until
   the user explicitly activates writes (`POST /api/device/write-mode`).
6. **Disconnect ≠ empty.** When the root is missing/unreadable the API
   returns `503 usb_disconnected`; metadata rows are preserved untouched.

## Device lifecycle

```
            register(mount_path)
                 │
                 ▼
   ┌──────── not_registered ────────┐
   │  (no row / runtime empty)      │
   └──────────────┬─────────────────┘
                  ▼
   ┌──────────── ready ◄────────────── identity re-verified each poll
   │  probe OK · identity matches     │
   │  operations allowed             │
   └───┬───────────────────────┬─────┘
       │ mount path disappears │ different volume at path
       ▼                       ▼
  disconnected            identity_mismatch
  ops → 503               ops → 409
  metadata preserved       re-register to fix
       │
       │ path returns + identity matches
       ▼
     ready  (startup also runs a full metadata sync)
```

## Request flow (example: copy)

```
POST /api/files/copy {paths, destination}
  → Pydantic validation (shapes/limits)
  → runtime.require_ready()            # device online & identity OK
  → security.normalize_relative_path() # reject traversal/absolute
  → adapter.copy(src, dest_dir)
       ├─ resolve_within_root(realpath containment check)
       ├─ collision / self-copy checks
       ├─ copy → .usb-vault-tmp-<uuid> (hidden from listings)
       ├─ verify size (+ checksum for ≤1 GiB)
       └─ os.replace → final name      # only after verification
  → Operation row (status=completed|failed)
  → {"success": true, "data": {completed, failed, results[]}}
```

## Frontend structure

Hash-based SPA (`#/overview`, `#/files/<path>`, `#/category/<name>`,
`#/search/<q>`, `#/trash`, `#/settings`), no build step:

- `api.js` — fetch wrapper, envelope/error handling
- `ui.js` — formatting, toasts, modal/confirm/prompt, context menu, folder picker
- `app.js` — state, router, views, explorer interactions, status polling (5 s)

The UI reacts to device state: status pill, disconnected banner, disabled
actions, and error/empty/loading (skeleton) states.
