# FileDrop — Project Plan

## 1. Folder Structure

```
filedrop/
├── docker-compose.yml
├── .env.example
│
├── nginx/
│   ├── Dockerfile
│   └── nginx.conf
│
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── wsgi.py                  # Gunicorn entry point
│   └── app/
│       ├── __init__.py          # Flask app factory
│       ├── config.py            # Configuration (env-driven)
│       ├── database.py          # SQLite connection + schema init
│       ├── models.py            # FileRecord dataclass / DB row mapper
│       ├── routes.py            # All HTTP routes (blueprint)
│       ├── storage.py           # File I/O helpers
│       └── utils.py             # Token generation
│
└── data/                        # Created at runtime by Docker volumes
    ├── uploads/                 # Stored files (named by UUID)
    └── db/                      # SQLite database file
```

---

## 2. Modules & Classes

### `backend/wsgi.py`
Entry point for Gunicorn. Imports the Flask app factory and exposes the `app` object.

### `backend/app/__init__.py` — App Factory
- `create_app() -> Flask`
  Instantiates the Flask app, loads `Config`, initialises the database schema, and registers the main blueprint.

### `backend/app/config.py` — Configuration
- `class Config`
  Reads all settings from environment variables with sensible defaults:
  - `UPLOAD_FOLDER` — absolute path to the uploads directory
  - `DATABASE_PATH` — absolute path to `filedrop.db`
  - `BASE_URL` — public base URL used when building download links
  - `MAX_CONTENT_LENGTH` — set to `None` (no limit)

### `backend/app/database.py` — Database
- `get_connection() -> sqlite3.Connection`
  Returns a thread-local SQLite connection with `row_factory = sqlite3.Row`.
- `init_db(app: Flask)`
  Creates the `files` table if it does not exist (called once at startup).

**Schema — table `files`:**

| Column              | Type     | Constraints              |
|---------------------|----------|--------------------------|
| `id`                | INTEGER  | PRIMARY KEY AUTOINCREMENT |
| `token`             | TEXT     | UNIQUE NOT NULL           |
| `original_filename` | TEXT     | NOT NULL                  |
| `stored_filename`   | TEXT     | NOT NULL                  |
| `content_type`      | TEXT     |                           |
| `file_size`         | INTEGER  |                           |
| `uploaded_at`       | DATETIME | DEFAULT CURRENT_TIMESTAMP |

### `backend/app/models.py` — Data Model
- `class FileRecord` (dataclass)
  Python representation of a database row. Fields mirror the table above.
- `FileRecord.from_row(row: sqlite3.Row) -> FileRecord`
  Constructs a `FileRecord` from a raw DB row.

### `backend/app/storage.py` — File I/O
- `save_file(file_storage: FileStorage, upload_folder: str) -> tuple[str, int]`
  Writes the uploaded stream to disk using a UUID4 hex string as the stored filename (preserves no original name to avoid path-traversal risks). Returns `(stored_filename, file_size_bytes)`.
- `get_file_path(stored_filename: str, upload_folder: str) -> Path`
  Returns the absolute `Path` for a stored file.

### `backend/app/utils.py` — Utilities
- `generate_token() -> str`
  Returns a URL-safe UUID4 hex string (32 characters, no hyphens) used as the unique download token.

### `backend/app/routes.py` — HTTP Routes (Blueprint)
All routes are registered on the `main` blueprint.

| Method | Path                     | Handler              | Description                                                                 |
|--------|--------------------------|----------------------|-----------------------------------------------------------------------------|
| GET    | `/`                      | `index()`            | Serves the upload page (`index.html`).                                      |
| POST   | `/upload`                | `upload_file()`      | Accepts multipart upload, calls `storage.save_file`, inserts DB record, returns JSON `{download_url}`. |
| GET    | `/download/<token>`      | `download_file()`    | Looks up token in DB, streams file with `Content-Disposition: attachment` and original filename. Returns 404 if token unknown. |

### `nginx/nginx.conf` — Reverse Proxy
- Listens on port 80.
- Serves frontend static files (`/`) from the Nginx container directly.
- Proxies `/upload` and `/download/*` to the `backend` service on port 8000.
- Sets `client_max_body_size 0` (no upload size limit).
- Sets appropriate proxy headers (`X-Real-IP`, `X-Forwarded-For`, `Host`).

### Frontend (plain HTML + CSS, no framework)

| File                        | Purpose                                                              |
|-----------------------------|----------------------------------------------------------------------|
| `nginx/static/index.html`   | Single-page upload form. Uses `fetch` to POST to `/upload` and displays the returned link inline. No page reload needed. |
| `nginx/static/style.css`    | Minimal, clean stylesheet. Mobile-friendly via `max-width` + flexbox. |

---

## 3. Docker Compose Architecture

### Containers

| Service    | Base Image          | Role                              | Internal Port | External Port |
|------------|---------------------|-----------------------------------|---------------|---------------|
| `nginx`    | `nginx:1.27-alpine` | Reverse proxy + static file host  | 80            | **80** (host) |
| `backend`  | `python:3.12-slim`  | Flask app via Gunicorn            | 8000          | None          |

### Networking

```
Internet
   │
   ▼ :80
[ nginx ]  ── proxy /upload, /download/* ──▶  [ backend :8000 ]
   │                                                │
   │ serves /static directly                        │ reads/writes
   ▼                                                ▼
nginx/static/                               uploads volume + db volume
```

- Both containers share a single custom bridge network `filedrop_net`.
- Only `nginx` binds to the host network on port 80; `backend` is unreachable from the outside.
- Container DNS: `nginx` resolves `backend` by service name.

### Volumes

| Volume Name        | Mount in `nginx`           | Mount in `backend`         | Purpose                          |
|--------------------|----------------------------|----------------------------|----------------------------------|
| `uploads_data`     | `/var/filedrop/uploads` (read-only) | `/var/filedrop/uploads`  | Shared uploaded files            |
| `db_data`          | —                          | `/var/filedrop/db`         | Persistent SQLite database       |

> Nginx mounts `uploads_data` read-only so it could optionally serve large files directly via `X-Accel-Redirect` in a future iteration without involving Gunicorn.

### Environment Variables (`.env` file)

| Variable        | Default                          | Description                             |
|-----------------|----------------------------------|-----------------------------------------|
| `BASE_URL`      | `http://localhost`               | Public URL used to build download links |
| `UPLOAD_FOLDER` | `/var/filedrop/uploads`          | Path inside the backend container       |
| `DATABASE_PATH` | `/var/filedrop/db/filedrop.db`   | Path inside the backend container       |
| `WORKERS`       | `2`                              | Number of Gunicorn worker processes     |

---

## 4. Architecture Mermaid Diagram

```mermaid
graph TD
    subgraph Host["Linux Server (Host)"]
        direction TB

        subgraph DC["Docker Compose — filedrop_net bridge network"]
            direction LR

            subgraph NG["nginx container\nnginx:1.27-alpine"]
                NP["Port 80\nReverse Proxy"]
                NS["Static files\n/index.html, /style.css"]
            end

            subgraph BE["backend container\npython:3.12-slim"]
                GU["Gunicorn\n(n workers)"]
                FL["Flask App\nroutes.py"]
                ST["storage.py\nFile I/O"]
                DB["database.py\nSQLite"]
            end

            V1[("Volume\nuploads_data")]
            V2[("Volume\ndb_data")]
        end

        HP["Host Port :80"]
    end

    USER["Browser / Client"] -->|"HTTP :80"| HP
    HP -->|"mapped"| NP

    NP -->|"GET /\nstatic assets"| NS
    NP -->|"POST /upload\nGET /download/:token"| GU

    GU --> FL
    FL --> ST
    FL --> DB

    ST -->|"write file"| V1
    DB -->|"read/write DB"| V2

    NG -.->|"read-only mount\nuploads_data"| V1

    style HOST fill:#f0f4ff,stroke:#6b7280
    style DC fill:#e8f5e9,stroke:#4caf50
    style NG fill:#e3f2fd,stroke:#2196f3
    style BE fill:#fff3e0,stroke:#ff9800
    style V1 fill:#fce4ec,stroke:#e91e63
    style V2 fill:#fce4ec,stroke:#e91e63
```

---

## 5. Request Flow — Upload

```mermaid
sequenceDiagram
    actor User
    participant Nginx
    participant Gunicorn
    participant Routes
    participant Storage
    participant Database

    User->>Nginx: POST /upload (multipart file)
    Nginx->>Gunicorn: proxy request
    Gunicorn->>Routes: upload_file()
    Routes->>Storage: save_file(file_storage)
    Storage-->>Routes: (stored_filename, file_size)
    Routes->>Routes: generate_token()
    Routes->>Database: INSERT INTO files (...)
    Database-->>Routes: ok
    Routes-->>Gunicorn: JSON { download_url }
    Gunicorn-->>Nginx: response
    Nginx-->>User: JSON { download_url }
    User->>User: display link on page (no reload)
```

## 6. Request Flow — Download

```mermaid
sequenceDiagram
    actor User
    participant Nginx
    participant Gunicorn
    participant Routes
    participant Database
    participant Storage

    User->>Nginx: GET /download/<token>
    Nginx->>Gunicorn: proxy request
    Gunicorn->>Routes: download_file(token)
    Routes->>Database: SELECT * FROM files WHERE token=?
    Database-->>Routes: FileRecord (or None)
    alt token not found
        Routes-->>User: 404 Not Found
    else found
        Routes->>Storage: get_file_path(stored_filename)
        Storage-->>Routes: Path
        Routes-->>Gunicorn: send_file(path, as_attachment, download_name)
        Gunicorn-->>Nginx: file stream
        Nginx-->>User: file download
    end
```
