# AGPostMaster — API Workspace in Python & Django

A full-featured Postman clone built with Python & Django supporting user authentication, collaborative team workspaces with `edit` / `view` permissions, HTTP/HTTPS requests, JSON/HTML response rendering, workspace-isolated environments (`base_url`, `auth_token`), and dynamic Pre-request / Post-response scripts.

## Features Implemented

1. **User Authentication**: Sign up, Sign in, and Logout (`django.contrib.auth`). Each new user automatically receives a personal starter workspace.
2. **Workspace Sharing (`edit` / `view` permissions)**:
   - Share any owned workspace with multiple registered users by username or email.
   - Assign `edit` (can create/modify/delete collections, requests, environments, and persist script env updates) or `view` (read-only access; can inspect and test-send requests without mutating saved requests or workspace environments).
3. **HTTP/HTTPS Client**:
   - Methods: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, `OPTIONS`.
   - Query Params, Headers, Bearer Token (`{{auth_token}}`), Basic Auth, and Payloads (`none`, `raw` JSON/HTML/XML/Text, `x-www-form-urlencoded`, `form-data`).
   - Response Viewer with status badge, timing (ms), size (KB), Headers table, JSON pretty-printing & syntax highlighting, and HTML rendered preview (`iframe` sandbox) + raw source.
4. **Environment Variables (`base_url`, `auth_token`, etc.)**:
   - Create and switch environments per workspace.
   - Interpolate `{{variable}}` anywhere in URLs, params, headers, auth tokens, and bodies.
5. **Pre-request & Post-response Scripts**:
   - Dynamically read and update environment variables (e.g. saving `auth_token` from a login JSON response).
   - Supports Python syntax natively as well as common Postman JS patterns (`const`/`let`/`var`, `//` comments, `if (...) { ... }`, `pm.environment.get/set`, `pm.response.json()`, `console.log()`).
6. **Strict Workspace Isolation**:
   - Every environment, variable, pre/post script execution, collection, and history entry is scoped strictly to its workspace. Scripts and `{{variables}}` in Workspace A cannot read or modify environments in Workspace B.
7. **PWA Install & Localhost API Execution**:
   - Installable as a desktop/mobile app via `/manifest.webmanifest` and `/sw.js` (**Install App** button in the navbar).
   - **Auto (Localhost -> Browser)** route automatically sends `localhost` / `127.0.0.1` APIs directly from the user's browser/PWA (using `/execute/prepare/` -> browser `fetch()` -> `/execute/finalize/`) so local APIs work even when AGPostMAster is deployed on Render.
8. **Automatic Build Versioning & Cache Busting**:
   - `APP_VERSION` in `postman_project/settings.py` automatically appends `RENDER_GIT_COMMIT` on Render deploys (or reads `APP_VERSION` env var) and appends `?v={{ APP_VERSION }}` to CSS/JS/manifest/SW assets while purging old Service Worker caches on activation.

## Setup & Run Instructions

```powershell
# 1. Create and activate a virtual environment (recommended)
python -m venv venv
.\venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Apply database migrations
python manage.py migrate

# 4. Start the development server (binds to 0.0.0.0:8000 for IPv4 / LAN access)
python manage.py runserver
```

Then open `http://127.0.0.1:8000/` or your machine's `ipconfig` IPv4 address (e.g. `http://192.168.1.61:8000/`) in your browser, register an account, and start using the starter collection or create your own workspaces.

### Accessing from Other Devices on Your LAN (IPv4)
- `manage.py` automatically defaults `runserver` to `0.0.0.0:8000` (or run `start_server.bat`).
- If another PC/phone on the same Wi-Fi cannot reach `http://<your-ipv4>:8000/`, allow TCP port `8000` in Windows Defender Firewall (PowerShell as Administrator):
  ```powershell
  New-NetFirewallRule -DisplayName "Django PostClone 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
  ```

### Deploying on Render Without Losing Data
Render's container filesystem resets on every GitHub push, so `db.sqlite3` inside the repo directory is wiped unless you use an external database or a persistent disk:
- **Option 1 (Recommended — Works on Free Tier): PostgreSQL (`DATABASE_URL`)**
  1. Create a PostgreSQL database (Render PostgreSQL, Neon, or Supabase) and copy its connection string.
  2. In your Render Web Service -> **Environment** -> add `DATABASE_URL` = `<your-postgres-url>`.
  3. On every deploy, `pip install -r requirements.txt && python manage.py safe_migrate` will skip any already-existing tables/columns and apply only new schema changes without erasing existing rows.
- **Option 2 (Paid Render Disk): Persistent SQLite (`SQLITE_DB_PATH`)**
  1. Attach a Render Disk mounted at `/var/data`.
  2. In Render **Environment**, set `SQLITE_DB_PATH=/var/data/db.sqlite3`.

### Razorpay Payment Configuration (Subscriptions)
Users get **1 hour/day free**, then must complete a verified Razorpay payment for **₹5/day (until 23:59:59 IST)** or **₹100/month (30 days)**:
- **Local:** Copy `.env.example` to `.env` in the project root and set `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` (loaded automatically by `postman_project/settings.py`).
- **Render:** Add `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` under Web Service -> **Environment**.

