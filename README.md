# CompanyCheck

A no-database company research app built with Django, Vite, React and Tailwind CSS. It combines the bundled `companies.json` sample records with the supplied Falcon eBiz and Startup India utilities.

## Features

- Search companies by name, CIN or LLPIN and inspect company details, directors, GST records and business activity.
- Company profiles show available incorporation-record information and automatically check Startup India recognition (COR) and 80-IAC certificate status. A missing match is not proof that no certificate exists.
- Search a director by name or DIN and view linked companies. These records indicate directorship/association, not necessarily share ownership.
- Validate Startup India DPIIT recognition or 80-IAC certificates.
- Live lookups fall back to the bundled local dataset where available. Results indicate whether they came from live or local sources.
- Responsive interface, animated interactions, and persistent dark/light theme selection.
- Search terms and search type are stored in the URL, so reloading or sharing a search link restores the search and fetches its results again.
- No database, user accounts or saved search history.

## Requirements

- Python 3.10+
- Node.js 20.19+ or 22.12+

## Run locally

From the project root, install the Python requirements and start Django:

```powershell
python -m pip install -r backend\requirements.txt
python backend\manage.py runserver
```

In another terminal, install and start the Vite development server:

```powershell
cd frontend
npm install
npm run dev
```

Open the Vite URL shown in the terminal (usually `http://127.0.0.1:5173`). Vite proxies `/api` requests to Django at `http://127.0.0.1:8000`.

## Production-style local serving

Build the SPA, then run Django from the project root:

```powershell
cd frontend
npm run build
cd ..
python backend\manage.py runserver
```

Django serves the built app from `frontend\dist`.

## Deploy to Render

This repository includes a Render Blueprint in `render.yaml`. It deploys the frontend and Django API together as one Python web service: Render installs Python dependencies, installs frontend dependencies from `frontend/package-lock.json`, builds the Vite SPA, and starts Django with Gunicorn. No database or separate static-site service is needed.

1. Push the project to a GitHub repository. Include `render.yaml`, `.python-version`, and `frontend/package-lock.json`; do not commit `.env` or API keys.
2. In Render, choose **New → Blueprint**, connect the repository, and apply the `company-check` service.
3. Render generates `DJANGO_SECRET_KEY` and configures production mode, the `.onrender.com` host allowlist, HTTPS CSRF origin, and `/api/health` health check through the Blueprint.
4. Wait for the first deploy to finish, then open the service's `https://<service-name>.onrender.com` URL. Subsequent pushes to the connected branch deploy automatically.

For a manual Web Service instead of a Blueprint, use the repository root as the root directory, set the build command to:

```sh
python -m pip install -r backend/requirements.txt && npm --prefix frontend ci && npm --prefix frontend run build
```

and the start command to:

```sh
cd backend && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 --access-logfile - --error-logfile -
```

Add these environment variables in the Render dashboard for a manual setup:

```text
DJANGO_SECRET_KEY=<generate a unique random secret>
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=.onrender.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://*.onrender.com
```

Render's free web services may sleep when idle and have limited CPU/RAM. The app has no persistent database; in-memory caches and rate-limit counters reset when the service restarts or redeploys. The compiled frontend is rebuilt on every deploy, so it does not depend on a persistent disk.

### Live lookups from cloud hosts

Searches for companies outside the bundled `companies.json` call falconebiz.com. That site's WAF may answer profile-page requests from cloud/datacenter IPs (including Render) with HTTP 403. When that happens, the API reports `live_error` (for example `"HttpError:403"`), local records still work, and failures are not cached. To restore live lookups from such a host, set `FALCONEBIZ_PROXY_URL` to an HTTP(S) proxy that falconebiz accepts, or run the service from a network it allows. `companies.json` can also be extended with additional local records.

## Configuration and security

Copy `.env.example` to `.env`, create a key at [OpenRouter Keys](https://openrouter.ai/keys), and set `OPENROUTER_API_KEY` in the root `.env`. The default `OPENROUTER_MODEL=openrouter/free` automatically routes inference to an available free model. The key stays server-side and is never included in browser code or API responses. Do not commit `.env`. AI verification is unavailable unless an OpenRouter key is configured; company search and the other utilities do not require one.

Before deploying:

1. Set a strong, unique `DJANGO_SECRET_KEY`.
2. Set `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS`, and `DJANGO_CSRF_TRUSTED_ORIGINS` for the deployment.
3. If behind a reverse proxy, set `DJANGO_TRUSTED_PROXY_IPS` to its exact source IP addresses; forwarded client IPs are ignored otherwise.
4. Serve over HTTPS and configure the reverse proxy's forwarded-protocol header correctly.
5. Review the external data providers' terms and privacy requirements.

The app validates input before external lookups, restricts returned source links to HTTPS, uses a per-IP API rate limit, and adds browser security headers. The rate limiter and TTL caches are in-memory and reset when the process restarts; use an external gateway for production-scale distributed rate limiting.

Search queries are stored in the browser URL so the page can restore them on reload. Do not put sensitive or private information in a search query.

## API

- `GET /api/health`
- `GET /api/companies`
- `GET /api/company/suggest?q=...`
- `GET /api/company?q=...&live=true`
- `POST /api/company/verify` with `{"company_name":"..."}`
- `POST /api/company/certificates` with `{"company_name":"..."}` to check both Startup India certificate types
- `GET /api/director/suggest?q=...`
- `GET /api/director/companies?name=...` or `?din=...`
- `POST /api/startup/validate` with `entity_name`, `certificate_number`, and `certificate_type` (`recognition` or `eighty-iac`)

Use `live=false` on the read endpoints to force local-only lookups.

## Checks

```powershell
python backend\manage.py check
python backend\manage.py test api
cd frontend
npm run build
```
