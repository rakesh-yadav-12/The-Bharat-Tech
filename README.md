# The Bharat Tech — Web Platform
*Your Ideas. Our Technology. Shared Success.*

## About the company group
**The Bharat Nexus** — *Connect • Innovate • Grow* — "A Unified Platform for a Stronger Tomorrow" — is the parent company.
It operates the following companies:

| Company | Domain | Notes |
|---|---|---|
| **The Bharat Tech** | Website development, AI solutions, business automation | This web platform |
| **The Bharat Steel** | Steel | Group company |

The footer of every page shows the Bharat Nexus logo and both group companies (`templates/base.html`, logos in `static/img/`:
`logo.png` = Bharat Tech, `logo-nexus.png` = Bharat Nexus, `logo-steel.png` = Bharat Steel). The site's structured data (JSON-LD) lists
The Bharat Nexus as the parent organization. To add another group company, add a `co-tile` block in the footer's `group-cos` section.

Flask + SQLAlchemy (SQLite/PostgreSQL) + Bootstrap 5 + Razorpay + Claude AI.

## Business model (implemented in code)
- First `FREE_WEBSITES` (2) projects per customer are flagged **FREE** automatically.
- Customer pays **₹1** (Razorpay) to activate before submitting projects.
- Once a project is **Live**, the customer reports monthly revenue/expenses. `profit = revenue − expenses`.
  Maintenance fee = `0` if profit ≤ 0, else `min(MAINTENANCE_FEE, profit)`. No profit → no fee.
  Admin can correct or waive records.

## Features needing external keys
| Feature | Needed | Without it |
|---|---|---|
| Payments (₹1 + maintenance) | `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | Pay buttons show "not configured" |
| AI chatbot, website generator, automation planner | `ANTHROPIC_API_KEY` | Chatbot gives a canned FAQ reply; generator disabled |
| Email notifications | `SMTP_*` | Emails silently skipped |
| WhatsApp | `WHATSAPP_NUMBER` (click-to-chat, no key) | — |

## Local setup
```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # fill in values; set a strong SECRET_KEY
python app.py                                         # http://127.0.0.1:5000
```
Tables, default services and the admin account (`ADMIN_EMAIL` / `ADMIN_PASSWORD`) are created on first start.
Generate a secret key: `python -c "import secrets;print(secrets.token_hex(32))"`.

**Logo:** your official logo is already at `static/img/logo.png`. Replace the file to update it everywhere.
**Colours:** brand navy/orange are CSS variables at the top of `static/css/style.css`.

## Razorpay setup
1. Create an account at dashboard.razorpay.com → Settings → API Keys (use *Test* keys first).
2. Put the key id/secret in `.env`. Payments are verified server-side via signature check.

## Deployment (Ubuntu VPS, PostgreSQL, Nginx)
```bash
sudo apt install python3-venv nginx postgresql certbot python3-certbot-nginx
sudo -u postgres createuser bt -P && sudo -u postgres createdb bharattech -O bt
# in .env: FLASK_ENV=production, DATABASE_URL=postgresql://bt:PASSWORD@localhost/bharattech, SITE_URL=https://yourdomain.com
gunicorn app:app --workers 3 --bind 127.0.0.1:8000     # run as a systemd service
```
Nginx: `proxy_pass http://127.0.0.1:8000;` with `client_max_body_size 10M;`, then `sudo certbot --nginx -d yourdomain.com`.
PaaS (Render/Railway/Heroku): `Procfile` is included; set env vars in the dashboard and attach a Postgres add-on
(note: PaaS disks are ephemeral, so move uploads to S3/Cloudinary for production there).

## Security included
Password hashing, CSRF on all forms/AJAX, login & API rate limiting, secure/HttpOnly/SameSite cookies, upload extension allow-list + size cap + owner-only downloads, security headers, HSTS in production, server-side payment verification.
**Before launch:** add a CSP header suited to your CDNs, move rate-limit storage to Redis if running multiple workers, set up DB backups, and consider a Razorpay webhook as a backup to client-side verification.

## Structure
```
app.py  models.py  requirements.txt  Procfile  .env.example
templates/  base index services auth dashboard project_new project_detail generator admin error
static/  css/style.css  js/main.js  img/
uploads/
```
