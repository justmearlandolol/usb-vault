# USB Vault

**A local-only, secure USB file manager that runs entirely on `127.0.0.1`.**

USB Vault is a personal-use web application for browsing, organizing, copying,
downloading and managing files stored on a connected USB drive — built for
temporarily staging files before a Linux Mint installation (or any local USB
workflow). The USB filesystem is the **single source of truth** for file
contents; PostgreSQL stores **metadata only**. No cloud services, no external
storage, no internet access required during normal operation.

---

## Table of contents

1. [Project overview](#1-project-overview)
2. [Architecture](#2-architecture)
3. [Technology stack](#3-technology-stack)
4. [Prerequisites](#4-prerequisites)
5. [Windows 11 setup](#5-windows-11-setup)
6. [Linux Mint setup](#6-linux-mint-setup)
7. [PostgreSQL configuration](#7-postgresql-configuration)
8. [Environment configuration](#8-environment-configuration)
9. [USB registration](#9-usb-registration)
10. [Local development commands](#10-local-development-commands)
11. [Testing](#11-testing)
12. [Troubleshooting](#12-troubleshooting)
13. [Security considerations](#13-security-considerations)
14. [Project structure](#14-project-structure)

---

## 1. Project overview

| | |
|---|---|
| **Run at** | [http://127.0.0.1:8000](http://127.0.0.1:8000) |
| **Storage** | Direct access to the mounted USB filesystem (configurable) |
| **Database** | PostgreSQL — file *metadata* and operation records only |
| **Frontend** | Vanilla HTML5 / CSS3 / JavaScript — no frameworks |

**Features**

- 📁 Full file manager: browse, upload, download, copy, move, rename, create folders
- 🗂 Multi-select, grid/list views, sorting, search, category views
  (Images / Videos / Documents / Downloads)
- 🗑 Recycle Bin on the USB itself — restore or permanently delete (always with confirmation)
- 🖼 Native previews for JPG, PNG, GIF, WebP, MP4, WebM, PDF, TXT, JSON, CSV
  with HTTP `Range` support (streaming, no full-file buffering)
- 📊 Dashboard with **real** filesystem statistics (capacity, file/folder counts)
- 🔌 USB connect/disconnect detection with volume-identity verification
- 🛡 **Read-only safety mode by default** — every filesystem mutation is blocked
  at the backend until you explicitly enable write access in Settings
- 🛡 Hardened against path traversal and symbolic-link escapes; server binds to loopback only

## 2. Architecture

```
┌────────────────────┐      HTTP (loopback only)     ┌──────────────────────────┐
│  Frontend (static) │ ────────────────────────────► │  FastAPI backend         │
│  HTML/CSS/vanilla  │   JSON REST API + streaming   │  validation · services   │
│  JS (served by app)│ ◄──────────────────────────── │  path security layer     │
└────────────────────┘                               └───────┬──────────┬───────┘
                                                             │          │
                                              metadata only  │          │  direct R/W
                                                             ▼          ▼
                                                    ┌──────────────┐  ┌─────────────────┐
                                                    │  PostgreSQL  │  │  USB filesystem │
                                                    │  (metadata)  │  │  (source of     │
                                                    └──────────────┘  │   truth)        │
                                                                      └─────────────────┘
```

- **Frontend** — presentation only; never touches the filesystem directly.
- **Backend** — the *only* component allowed to interact with the USB. Every
  client-supplied path is independently validated, canonicalized
  (`realpath`) and proven to be inside the registered storage root.
- **PostgreSQL** — devices, indexed file metadata, operation records,
  recycle-bin records. *File contents are never stored in the database.*
- **Storage adapter** (`backend/app/storage/`) — isolates all OS-specific
  logic (drive letters vs. mount points, volume identification, permissions).

**Startup sequence:** initialize database → load the registered device →
validate the storage root → verify volume identity → synchronize metadata →
serve the UI.

## 3. Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, Uvicorn, Pydantic |
| Database | PostgreSQL 14+ (SQLAlchemy 2.x, psycopg 3, Alembic) |
| Frontend | HTML5, CSS3, vanilla JavaScript (Fetch API) |
| Tests | pytest, FastAPI TestClient (httpx) |

Deliberately **no** frontend frameworks, no Docker requirement, no cloud services.

## 4. Prerequisites

- Python **3.11+**
- **PostgreSQL 14+** running locally (see §7 for a bundled dev alternative)
- A USB drive, mounted and accessible by your user account
- Windows 11 or Linux Mint (any modern Linux)

## 5. Windows 11 setup

```powershell
# 1. Clone the repository
git clone https://github.com/justmearlandolol/usb-vault.git
cd usb-vault

# 2. Virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt

# 3. Configure the environment
Copy-Item .env.example .env
#    edit .env → set DATABASE_URL (see §7)

# 4. Create the schema
python scripts\init_db.py

# 5. Run (binds to 127.0.0.1:8000)
.\scripts\run_dev.ps1
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and register your USB
drive in **Settings** (e.g. `E:\` — see §9).

> **Tip:** if PowerShell blocks the script, run
> `Set-ExecutionPolicy -Scope Process RemoteSigned` first.

## 6. Linux Mint setup

```bash
# 1. Clone the repository
git clone https://github.com/justmearlandolol/usb-vault.git
cd usb-vault

# 2. Virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt

# 3. Configure the environment
cp .env.example .env
#    edit .env → set DATABASE_URL (see §7)

# 4. Create the schema
python scripts/init_db.py

# 5. Run (binds to 127.0.0.1:8000)
./scripts/run_dev.sh
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and register your USB
drive in **Settings** (e.g. `/media/$USER/LABEL` — see §9).

Make sure your user can read/write the mount:

```bash
sudo usermod -aG plugdev "$USER"   # then log out and back in
ls -la /media/$USER/               # confirm the mount point
```

## 7. PostgreSQL configuration

USB Vault needs a dedicated database (metadata only — never file contents).

```sql
-- connect as the postgres superuser, then:
CREATE USER usbvault WITH PASSWORD 'change-me';
CREATE DATABASE usbvault OWNER usbvault;
GRANT ALL PRIVILEGES ON DATABASE usbvault TO usbvault;
```

Point `.env` at it:

```
DATABASE_URL=postgresql+psycopg://usbvault:change-me@127.0.0.1:5432/usbvault
```

**No system PostgreSQL?** A development-only helper starts a bundled server
(uses `pgserver` from `requirements-dev.txt`; stores data in `.pgdata/`,
which is git-ignored):

```bash
python scripts/dev_db.py            # prints the DATABASE_URL to use
python scripts/dev_db.py --stop     # stop it
```

Apply schema migrations with Alembic (`python scripts/init_db.py` runs
`alembic upgrade head` automatically; the initial migration lives in
`migrations/versions/`).

## 8. Environment configuration

Copy `.env.example` → `.env`. All values have safe defaults except the
database URL.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | — | PostgreSQL connection string (metadata only) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Bind address — **must stay loopback** |
| `STORAGE_ROOT` | *(empty)* | Optional default mount path (runtime registration takes precedence) |
| `MAX_UPLOAD_BYTES` | 10 GiB | Per-upload size cap |
| `TRASH_DIR_NAME` | `.usb-vault-trash` | Recycle-bin folder inside the USB |
| `DEVICE_POLL_SECONDS` | 5 | UI device-status polling interval |
| `STRICT_HOST_CHECK` | `false` | Extra Host-header (DNS-rebinding) guard |

Never commit `.env` — it is git-ignored; only `.env.example` (placeholders)
is tracked.

## 9. USB registration

1. Plug in the USB drive and let the OS mount it.
2. In the app open **Settings**.
3. Enter the **mount path**:
   - Windows: `E:\` (or the drive letter shown in Explorer)
   - Linux Mint: `/media/$USER/LABEL` (shown in Files/Nautilus)
4. Optionally give the device a name and click **Register device**.

Registration validates the path, computes a **volume identity**
(Linux: filesystem UUID / device number — Windows: volume serial), stores it,
and synchronizes file metadata.

> ⚠️ **Never assume a mount path still points at the same device.**
> On every startup and status poll the backend re-verifies the volume
> identity. If a *different* device appears at the registered path, the app
> enters **identity mismatch** state and refuses all filesystem operations
> until you re-register.

The registered device is remembered across restarts (in the `devices` table).

## 9a. Read-only safety mode (write protection)

**New devices always start in read-only mode.** While read-only is active the
backend rejects *every* filesystem mutation with `403 read_only_mode` — this
is enforced in the service layer, not merely by hiding buttons:

- blocked: upload, copy, move, rename, create folder, delete, restore,
  permanent delete
- allowed: browsing, search, metadata, previews, downloads, metadata sync,
  device registration, status/capacity queries

To change the mode:

1. Open **Settings** → *Write access*.
2. Toggle **Allow write operations on the USB** — enabling writes requires an
   explicit confirmation dialog (this is the deliberate activation step).
3. The choice is persisted per device and survives restarts; re-registering
   the same device never silently changes it. A *new* registration always
   returns to read-only.

The status pill shows `USB Ready · Read-only` and an informational banner
appears above the file list while writes are disabled. Disconnection and
identity-mismatch protection always take precedence: even with writes
enabled, a missing or mismatched device blocks everything (`503` / `409`).

## 10. Local development commands

```bash
# run the server (127.0.0.1:8000)
./scripts/run_dev.sh                 # Linux / macOS / WSL
.\scripts\run_dev.ps1                # Windows PowerShell

# database
python scripts/init_db.py            # apply migrations (or create tables)
alembic revision --autogenerate -m "change description"   # new migration
alembic upgrade head

# code layout
backend/app/          FastAPI application (api · core · database · models ·
                      schemas · services · storage)
frontend/             static UI (index.html, assets/css, assets/js)
migrations/           Alembic migrations
scripts/              dev helpers
backend/tests/        pytest suite
docs/                 architecture & security notes
```

Interactive API docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

## 11. Testing

```bash
pip install -r backend/requirements-dev.txt
python -m pytest            # full suite
python -m pytest -v         # verbose
python -m pytest backend/tests/test_security.py   # one module
```

The suite is fully self-contained:

- a **throwaway PostgreSQL** instance is started per test session
  (never your real database);
- the "USB device" is a **temporary directory** — no test ever touches a
  real USB drive;
- coverage includes: USB detection/disconnection, device identity
  validation, path traversal prevention, symbolic-link escape prevention,
  upload, download (incl. HTTP Range), copy integrity, move integrity,
  rename, folder creation, Recycle Bin, restore, permanent-delete
  confirmation, metadata synchronization, and API validation.

## 12. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `usb_disconnected` banner | The mount path is gone — replug the drive, check it is mounted, click refresh. |
| `identity_mismatch` | A different device/filesystem now occupies the registered path — re-register in **Settings**. |
| `device_not_registered` | Open **Settings** and register the USB mount path (§9). |
| `connection refused` on the API | Server not running — start it with `./scripts/run_dev.sh`. |
| `psycopg.OperationalError` at startup | PostgreSQL not running or `DATABASE_URL` wrong — check §7. |
| Permission denied on the USB | You don't own the mount point — fix permissions or mount as your user (§6). |
| Files missing from the list | Dot-internal folders (`.usb-vault-trash`, `.usb-vault-tmp-*`) are intentionally hidden; refresh with the ↻ button. |
| Upload fails with 413 | File exceeds `MAX_UPLOAD_BYTES`. |
| Port 8000 already in use | `PORT=8001 ./scripts/run_dev.sh` (update nothing else — the frontend uses relative URLs). |
| `alembic` errors | Run `python scripts/init_db.py --create-only` to create tables directly from models. |

Check server logs and the browser console — errors are returned as
structured JSON: `{"success": false, "error": {"code": ..., "message": ...}}`.

## 13. Security considerations

USB Vault is designed for a **single local user** on a machine you control:

- **Loopback only** — the server binds to `127.0.0.1`; it is never exposed to
  the local network. Optional `STRICT_HOST_CHECK=true` additionally rejects
  non-loopback `Host` headers (DNS-rebinding guard).
- **Path validation** — every path from the client is normalized (no `..`, no
  absolute paths, no drive letters, no null bytes) and resolved with
  `realpath`; the result must be inside the registered storage root.
- **Symbolic-link escapes** — links that resolve outside the root are never
  followed or exposed; tree copies skip links entirely.
- **No code execution** — uploaded files are never executed. Previews are
  restricted to an explicit allow-list; text types are served as
  `text/plain`/`application/json` with `X-Content-Type-Options: nosniff`,
  so uploaded HTML/SVG can never run in the app's origin.
- **Streaming downloads** — HTTP `Range` responses with ETag; large files
  are never buffered in memory.
- **Read-only by default** — a freshly registered device rejects all
  filesystem mutations (`403 read_only_mode`) until write access is
  explicitly activated in Settings; the toggle is backend-enforced and
  persisted per device.
- **Destructive operations** — delete only ever moves items into the on-USB
  recycle bin; permanent deletion requires explicit `confirm: true`; existing
  files are never overwritten silently (conflicts → `409` unless an explicit
  overwrite flag is passed); copy is verified (size + SHA-256 checksum)
  *before* the temp file is renamed into place; move never removes the source
  until the destination exists.
- **Safe error handling** — errors never leak absolute paths, stack traces
  or system details.
- **Secrets** — `.env` is git-ignored; `.env.example` contains placeholders
  only. No credentials or personal USB files are committed.
- **Database** — metadata only. Losing the database never loses file data;
  re-sync from the device at any time.

## 14. Project structure

```
usb-vault/
├── backend/
│   ├── app/
│   │   ├── api/            # REST routers (device, files, trash, health)
│   │   ├── core/           # config, exceptions, path-security layer
│   │   ├── database/       # engine & session
│   │   ├── models/         # SQLAlchemy models (devices, files, operations, trash)
│   │   ├── schemas/        # Pydantic request/response schemas
│   │   ├── services/       # business logic (device, file, trash, sync, runtime)
│   │   ├── storage/        # storage adapter + OS-specific identification
│   │   └── main.py         # FastAPI app, startup, error handlers
│   ├── tests/              # pytest suite (96 tests)
│   └── requirements.txt
├── frontend/
│   ├── index.html          # application shell (SPA)
│   └── assets/
│       ├── css/app.css     # dark minimalist design system
│       ├── js/             # api.js · ui.js · app.js (vanilla JS)
│       └── icons/
├── migrations/             # Alembic migrations
├── scripts/                # run_dev.sh · run_dev.ps1 · init_db.py · dev_db.py
├── docs/                   # architecture & security notes
├── .env.example            # placeholder configuration
├── .gitignore
├── alembic.ini
├── pytest.ini
└── README.md
```

---

**License / usage** — personal, local-only tool. GitHub is used exclusively
for source version control; this project is not deployed to any hosting
platform.
