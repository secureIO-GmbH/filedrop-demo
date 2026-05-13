# FileDrop

A minimal, no-authentication file-sharing web app. Upload any file and receive a permanent download link.

**Stack:** Python · Flask · Gunicorn · SQLite · Nginx · Docker Compose

---

## Prerequisites

| Tool           | Minimum Version | Check command            |
|----------------|-----------------|--------------------------|
| Docker Engine  | 24.0            | `docker --version`       |
| Docker Compose | 2.20 (plugin)   | `docker compose version` |
| Git            | any             | `git --version`          |

Install Docker Engine on Ubuntu/Debian:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker
```

---

## Running Locally (Development)

Local dev uses Flask's built-in server with `--reload`, so changes to Python files
and static assets take effect immediately without rebuilding the image.

### 1. Clone and enter the project

```bash
git clone https://github.com/your-org/filedrop.git
cd filedrop
```

### 2. Start the dev stack

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

Open **http://localhost** in your browser. The upload page appears.

### What the dev stack changes vs production

| Aspect | Development | Production |
|---|---|---|
| Python server | `flask run --reload` (1 worker) | Gunicorn (`WORKERS` workers) |
| Hot-reload Python | Yes — source mounted as volume | No |
| Hot-reload HTML/CSS | Yes — static dir mounted as volume | No |
| Flask debugger | Enabled (`FLASK_DEBUG=1`) | Disabled |
| Backend port on host | Exposed at `:8000` for direct testing | Internal only |

### Edit files while running

- **Python changes** — saved immediately; Flask reloads the process automatically.
- **HTML/CSS changes** — saved immediately; reload the browser tab.
- **nginx.conf changes** — requires `docker compose ... restart nginx`.

### Stop

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml down
```

Data in the named volumes (`uploads_data`, `db_data`) persists across restarts.
To wipe everything:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml down -v
```

---

## Deploying to a Linux Server (Production)

### 1. Clone the repository on the server

```bash
git clone https://github.com/your-org/filedrop.git
cd filedrop
```

### 2. Create the environment file

```bash
cp .env.example .env
```

Open `.env` and set at minimum:

```ini
# The public URL browsers use to reach the app — no trailing slash.
BASE_URL=http://your-server-ip-or-domain

# Gunicorn workers — 2 is fine for most servers.
WORKERS=2
```

### 3. (Optional) Configure a domain and TLS

If you have a domain:

1. Add a DNS A record pointing to your server's public IP.
2. Set `BASE_URL=https://yourdomain.com` in `.env`.
3. Obtain a certificate with Certbot:

```bash
sudo apt install certbot
sudo certbot certonly --standalone -d yourdomain.com
```

4. Uncomment the HTTPS `server` block in `nginx/nginx.conf` and set `server_name yourdomain.com`.
5. Rebuild: `docker compose up -d --build nginx`.

For an IP-only deployment, skip this step.

### 4. Build and start

```bash
docker compose up -d --build
```

### 5. Verify

```bash
docker compose ps
```

Expected output:

```
NAME                 IMAGE             STATUS    PORTS
filedrop-nginx-1     filedrop-nginx    Up        0.0.0.0:80->80/tcp
filedrop-backend-1   filedrop-backend  Up        (internal only)
```

Open `http://your-server-ip-or-domain` — the upload page should appear.

### 6. Smoke test

```bash
curl -F "file=@/etc/hostname" http://your-server-ip-or-domain/upload
# → {"download_url":"http://your-server-ip-or-domain/download/<token>"}

curl -OJ http://your-server-ip-or-domain/download/<token>
# → downloads the file with its original name
```

---

## Managing the Application

### View logs

```bash
docker compose logs -f            # all containers
docker compose logs -f backend    # backend only
docker compose logs -f nginx      # nginx only
```

### Restart after a config change

```bash
docker compose restart
```

### Rebuild after a code change

```bash
docker compose up -d --build
```

### Stop (data preserved)

```bash
docker compose down
```

### Stop and delete all data

```bash
docker compose down -v   # WARNING: permanently deletes all uploaded files and the database
```

---

## Backups

### Uploaded files

```bash
mkdir -p backups
docker run --rm \
  -v filedrop_uploads_data:/data \
  -v "$(pwd)/backups":/backup \
  alpine \
  tar czf /backup/uploads-$(date +%Y%m%d).tar.gz -C /data .
```

### Database

```bash
mkdir -p backups
docker run --rm \
  -v filedrop_db_data:/data \
  -v "$(pwd)/backups":/backup \
  alpine \
  cp /data/filedrop.db /backup/filedrop-$(date +%Y%m%d).db
```

### Automate with cron

```bash
crontab -e
# Add (adjust the path to your clone):
0 3 * * * cd /opt/filedrop && docker run --rm -v filedrop_uploads_data:/data -v "$(pwd)/backups":/backup alpine tar czf /backup/uploads-$(date +\%Y\%m\%d).tar.gz -C /data .
0 3 * * * cd /opt/filedrop && docker run --rm -v filedrop_db_data:/data -v "$(pwd)/backups":/backup alpine cp /data/filedrop.db /backup/filedrop-$(date +\%Y\%m\%d).db
```

---

## Updating

```bash
git pull
docker compose up -d --build
```

Existing uploads and database records are preserved — they live in named Docker volumes, not inside the image.

---

## Project Structure

```
filedrop/
├── docker-compose.yml          # Production stack
├── docker-compose.dev.yml      # Development overrides
├── .env.example                # Environment variable template
│
├── nginx/
│   ├── Dockerfile
│   ├── nginx.conf              # Reverse proxy + static file serving
│   └── static/
│       ├── index.html          # Upload page (single page, no framework)
│       └── style.css
│
└── backend/
    ├── Dockerfile
    ├── requirements.txt
    ├── wsgi.py                 # Gunicorn / flask run entry point
    └── app/
        ├── __init__.py         # App factory
        ├── config.py           # Env-driven configuration
        ├── database.py         # SQLite connection + schema init
        ├── models.py           # FileRecord dataclass
        ├── routes.py           # /upload and /download/<token>
        ├── storage.py          # File I/O (UUID-named files on disk)
        └── utils.py            # Token generation
```

---

## Troubleshooting

| Symptom | Likely cause | Resolution |
|---|---|---|
| Browser shows "connection refused" | Nginx not running or firewall blocking port 80 | `docker compose ps`; run `sudo ufw allow 80/tcp` |
| Upload succeeds but download returns 404 | `BASE_URL` mismatch or DB not persisted | Check `docker compose logs backend`; verify `.env` |
| "413 Request Entity Too Large" | Stale Nginx image without `client_max_body_size 0` | `docker compose up -d --build nginx` |
| Database locked errors in logs | SQLite contention with multiple Gunicorn workers | Set `WORKERS=1` in `.env`, then `docker compose restart backend` |
| Container exits on startup | Missing or malformed `.env` | Run `docker compose up` (no `-d`) to see the full error |
| Hot-reload not working in dev | Source not bind-mounted | Confirm you used both `-f` flags; see dev command above |

---

## Security Notes

- No authentication is required by design. Restrict access at the firewall level if the app should not be public.
- Files are stored on disk under opaque UUID names — original filenames are only stored in the database and returned via `Content-Disposition`.
- The backend container is not exposed externally — only Nginx on port 80 is reachable from outside the host.
- For production, enabling HTTPS (step 3 above) is strongly recommended to protect file contents in transit.

---

## Architecture

See [PLAN.md](PLAN.md) for the full module descriptions, Docker Compose breakdown, and Mermaid architecture diagrams.
