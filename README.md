# AI Nova Backend

FastAPI backend shared by the website, Telegram bot, and admin panels.

## Start

Run the root installer once, configure local environment files, then start the backend:

```powershell
.\setup.ps1
.\scripts\set-admin-password.ps1
.\backend\run.ps1
```

- Website: `http://127.0.0.1:8000/`
- Main admin: `http://127.0.0.1:8000/admin/`
- Extended admin: `http://127.0.0.1:8000/admin/stage9-12.html`
- OpenAPI: `http://127.0.0.1:8000/docs`
- Health: `http://127.0.0.1:8000/api/health`

`SECRET_KEY`, `BOT_API_SECRET`, `ADMIN_EMAIL` and `ADMIN_PASSWORD` belong in the local `backend/.env`. Provider keys belong only in this file. Provider switches are off by default.

SQLite is the supported database target for this release candidate. PostgreSQL deployment has not been validated.
