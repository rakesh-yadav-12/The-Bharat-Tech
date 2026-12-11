"""The Bharat Tech - Flask application."""
import os, re, uuid, smtplib, threading
from datetime import datetime
from email.message import EmailMessage
from functools import wraps
from urllib.parse import quote

from dotenv import load_dotenv
from flask import (Flask, render_template, request, redirect, url_for, flash,
                   jsonify, abort, send_from_directory, Response)
from flask_login import (LoginManager, login_user, logout_user, login_required, current_user)
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix

from models import db, User, Project, Payment, Service, ProfitRecord

load_dotenv()
BASE = os.path.abspath(os.path.dirname(__file__))
PROD = os.getenv("FLASK_ENV") == "production"

app = Flask(__name__)
if os.getenv("RENDER"):  # behind Render's proxy: use the visitor's real IP (rate limits) and https URLs
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
db_url = os.getenv("DATABASE_URL", "sqlite:///" + os.path.join(BASE, "bharattech.db"))
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or ("dev-only-key" if not PROD else None),
    SQLALCHEMY_DATABASE_URI=db_url,
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},  # reconnect if the database dropped an idle link
    UPLOAD_FOLDER=os.path.join(BASE, "uploads"),
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=PROD,
)
if not app.config["SECRET_KEY"]:
    raise RuntimeError("SECRET_KEY must be set in production")

ALLOWED_EXT = {"png", "jpg", "jpeg", "pdf", "doc", "docx", "txt", "zip", "svg"}
MAINT_FEE = int(os.getenv("MAINTENANCE_FEE", 499))
FREE_SITES = int(os.getenv("FREE_WEBSITES", 2))
WA_NUMBER = os.getenv("WHATSAPP_NUMBER", "919999999999")
SUBSCRIPTION_PAISE = 100  # Rs.1
STATUSES = ["Requested", "In Progress", "Live", "Cancelled"]

db.init_app(app)
csrf = CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, default_limits=["300/hour"], storage_uri="memory://")
login_manager = LoginManager(app)
login_manager.login_view = "login"


@login_manager.user_loader
def load_user(uid): return db.session.get(User, int(uid))


# ---------- helpers ----------
def get_rzp():
    kid, sec = os.getenv("RAZORPAY_KEY_ID"), os.getenv("RAZORPAY_KEY_SECRET")
    if not (kid and sec): return None
    import razorpay
    return razorpay.Client(auth=(kid, sec))


def send_mail(to, subject, body):
    """Async SMTP email. Silently skipped if SMTP is not configured."""
    host, user, pw = os.getenv("SMTP_HOST"), os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD")
    if not (host and user and pw and to): return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = os.getenv("MAIL_FROM", user), to, subject
    msg.set_content(body)

    def _send():
        try:
            with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", 587)), timeout=15) as s:
                s.starttls(); s.login(user, pw); s.send_message(msg)
        except Exception as e:
            app.logger.warning("Mail failed: %s", e)
    threading.Thread(target=_send, daemon=True).start()


def notify_admin(subject, body):
    send_mail(os.getenv("ADMIN_NOTIFY_EMAIL"), "[Bharat Tech] " + subject, body)


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a, **kw):
        if not current_user.is_admin: abort(403)
        return f(*a, **kw)
    return wrapper


def compute_fee(profit):
    """No profit -> no maintenance. Fee never exceeds the profit itself."""
    return 0 if profit <= 0 else min(MAINT_FEE, profit)


def apply_fee(rec):
    rec.profit = (rec.revenue or 0) - (rec.expenses or 0)
    rec.fee_due = compute_fee(rec.profit)
    if rec.status != "paid":
        rec.status = "due" if rec.fee_due > 0 else "nil"


def free_slots_left(user):
    used = Project.query.filter_by(user_id=user.id, is_free=True).filter(Project.status != "Cancelled").count()
    return max(FREE_SITES - used, 0)


@app.context_processor
def inject():
    return dict(WA_NUMBER=WA_NUMBER, MAINT_FEE=MAINT_FEE, FREE_SITES=FREE_SITES,
                SITE_URL=os.getenv("SITE_URL", ""), STATUSES=STATUSES, SERVICE_IMAGES=SERVICE_IMAGES,
                rzp_key=os.getenv("RAZORPAY_KEY_ID", ""), now=datetime.utcnow())


@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "SAMEORIGIN"
    r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    r.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if PROD: r.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return r


# ---------- public pages ----------
@app.route("/")
def index():
    return render_template("index.html", services=active_services())


@app.route("/services")
def services():
    return render_template("services.html", services=active_services())


@app.route("/robots.txt")
def robots():
    return Response(f"User-agent: *\nDisallow: /admin\nDisallow: /dashboard\nSitemap: {os.getenv('SITE_URL','')}/sitemap.xml\n", mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    base = os.getenv("SITE_URL", request.url_root.rstrip("/"))
    urls = [url_for("index"), url_for("services"), url_for("register"), url_for("login")]
    xml = "".join(f"<url><loc>{base}{u}</loc></url>" for u in urls)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{xml}</urlset>', mimetype="application/xml")


# ---------- auth ----------
@app.route("/register", methods=["GET", "POST"])
@limiter.limit("10/hour", methods=["POST"])
def register():
    if request.method == "POST":
        name, email = request.form.get("name", "").strip(), request.form.get("email", "").strip().lower()
        phone, pw = request.form.get("phone", "").strip(), request.form.get("password", "")
        if not name or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            flash("Please enter a valid name and email.", "danger")
        elif len(pw) < 8:
            flash("Password must be at least 8 characters.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
        else:
            u = User(name=name, email=email, phone=phone); u.set_password(pw)
            db.session.add(u); db.session.commit(); login_user(u)
            send_mail(email, "Welcome to The Bharat Tech",
                      f"Hi {name},\n\nWelcome! Your first {FREE_SITES} websites are FREE. Subscribe for just Rs.1 from your dashboard to get started.\n\nYour Ideas. Our Technology. Shared Success.")
            notify_admin("New customer", f"{name} <{email}> {phone} registered.")
            flash("Welcome aboard! Activate your Rs.1 subscription to start your first free project.", "success")
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10/minute", methods=["POST"])
def login():
    if request.method == "POST":
        u = User.query.filter_by(email=request.form.get("email", "").strip().lower()).first()
        if u and u.check_password(request.form.get("password", "")):
            login_user(u, remember=bool(request.form.get("remember")))
            return redirect(url_for("admin") if u.is_admin else url_for("dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template("auth.html", mode="login")


@app.route("/logout")
@login_required
def logout():
    logout_user(); return redirect(url_for("index"))


# ---------- customer dashboard & projects ----------
@app.route("/dashboard")
@login_required
def dashboard():
    projects = Project.query.filter_by(user_id=current_user.id).order_by(Project.created_at.desc()).all()
    due = [r for p in projects for r in p.records if r.status == "due"]
    pays = Payment.query.filter_by(user_id=current_user.id, status="paid").order_by(Payment.created_at.desc()).all()
    return render_template("dashboard.html", projects=projects, due=due, pays=pays,
                           slots=free_slots_left(current_user))


@app.route("/project/new", methods=["GET", "POST"])
@login_required
def project_new():
    if not current_user.subscribed:
        flash("Please activate your Rs.1 starter subscription first.", "warning")
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        title, desc = request.form.get("title", "").strip(), request.form.get("description", "").strip()
        service = request.form.get("service", "Web Development")
        if not title or not desc:
            flash("Title and description are required.", "danger")
        else:
            fname = None
            f = request.files.get("file")
            if f and f.filename:
                ext = f.filename.rsplit(".", 1)[-1].lower()
                if ext not in ALLOWED_EXT:
                    flash("File type not allowed.", "danger")
                    return render_template("project_new.html", services=active_services())
                fname = f"{uuid.uuid4().hex}_{secure_filename(f.filename)}"
                f.save(os.path.join(app.config["UPLOAD_FOLDER"], fname))
            p = Project(user_id=current_user.id, title=title[:200], service=service[:120], description=desc,
                        file_path=fname, is_free=free_slots_left(current_user) > 0)
            db.session.add(p); db.session.commit()
            notify_admin("New project request", f"{current_user.email} requested '{p.title}' ({p.service}). Free: {p.is_free}")
            send_mail(current_user.email, "We received your project request",
                      f"Hi {current_user.name},\n\nWe've received '{p.title}'. {'This one is FREE.' if p.is_free else ''} We'll start shortly.")
            flash("Project request submitted!" + (" This one is FREE." if p.is_free else ""), "success")
            return redirect(url_for("project_detail", pid=p.id))
    return render_template("project_new.html", services=active_services())


def own_project(pid):
    p = db.get_or_404(Project, pid)
    if p.user_id != current_user.id and not current_user.is_admin: abort(404)
    return p


@app.route("/project/<int:pid>")
@login_required
def project_detail(pid):
    return render_template("project_detail.html", p=own_project(pid), period=datetime.utcnow().strftime("%Y-%m"))


@app.route("/project/<int:pid>/report", methods=["POST"])
@login_required
def report_profit(pid):
    p = own_project(pid)
    if p.status != "Live":
        flash("Profit reporting opens once your project is Live.", "warning")
        return redirect(url_for("project_detail", pid=pid))
    try:
        revenue, expenses = max(int(request.form["revenue"]), 0), max(int(request.form["expenses"]), 0)
    except (KeyError, ValueError):
        flash("Enter valid numbers.", "danger"); return redirect(url_for("project_detail", pid=pid))
    period = request.form.get("period", "")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", period):
        flash("Invalid period.", "danger"); return redirect(url_for("project_detail", pid=pid))
    rec = ProfitRecord.query.filter_by(project_id=pid, period=period).first()
    if rec and rec.status == "paid":
        flash("That month is already settled.", "info"); return redirect(url_for("project_detail", pid=pid))
    rec = rec or ProfitRecord(project_id=pid, period=period)
    rec.revenue, rec.expenses = revenue, expenses
    apply_fee(rec); db.session.add(rec); db.session.commit()
    notify_admin("Profit report", f"Project #{pid} {period}: revenue {revenue}, expenses {expenses}, fee due {rec.fee_due}")
    flash(f"Recorded. Profit: Rs.{rec.profit}. " + (f"Maintenance due: Rs.{rec.fee_due}." if rec.fee_due else "No profit - no maintenance fee this month!"), "success")
    return redirect(url_for("project_detail", pid=pid))


@app.route("/uploads/<path:name>")
@login_required
def uploaded(name):
    p = Project.query.filter_by(file_path=name).first_or_404()
    if p.user_id != current_user.id and not current_user.is_admin: abort(404)
    return send_from_directory(app.config["UPLOAD_FOLDER"], name, as_attachment=True)


# ---------- payments (Razorpay) ----------
def make_order(kind, amount_paise, record=None):
    client = get_rzp()
    if not client: return jsonify(error="Payments are not configured yet (missing Razorpay keys)."), 503
    order = client.order.create({"amount": amount_paise, "currency": "INR", "receipt": f"{kind}-{uuid.uuid4().hex[:10]}"})
    db.session.add(Payment(user_id=current_user.id, kind=kind, amount=amount_paise,
                           razorpay_order_id=order["id"], record_id=record.id if record else None))
    db.session.commit()
    return jsonify(order_id=order["id"], amount=amount_paise, key=os.getenv("RAZORPAY_KEY_ID"),
                   prefill={"name": current_user.name, "email": current_user.email, "contact": current_user.phone or ""})


@app.route("/payment/subscribe/order", methods=["POST"])
@login_required
def subscribe_order():
    if current_user.subscribed: return jsonify(error="Already subscribed."), 400
    return make_order("subscription", SUBSCRIPTION_PAISE)


@app.route("/payment/maintenance/<int:rid>/order", methods=["POST"])
@login_required
def maintenance_order(rid):
    rec = db.get_or_404(ProfitRecord, rid)
    if rec.project.user_id != current_user.id: abort(404)
    if rec.status != "due" or rec.fee_due <= 0: return jsonify(error="Nothing due."), 400
    return make_order("maintenance", rec.fee_due * 100, rec)


@app.route("/payment/verify", methods=["POST"])
@login_required
def payment_verify():
    d = request.get_json(silent=True) or {}
    client = get_rzp()
    pay = Payment.query.filter_by(razorpay_order_id=d.get("razorpay_order_id"), user_id=current_user.id).first()
    if not (client and pay): return jsonify(ok=False, error="Unknown order."), 400
    if pay.status == "paid": return jsonify(ok=True)
    try:
        client.utility.verify_payment_signature({
            "razorpay_order_id": d["razorpay_order_id"], "razorpay_payment_id": d["razorpay_payment_id"],
            "razorpay_signature": d["razorpay_signature"]})
    except Exception:
        pay.status = "failed"; db.session.commit()
        return jsonify(ok=False, error="Signature verification failed."), 400
    pay.status, pay.razorpay_payment_id = "paid", d["razorpay_payment_id"]
    if pay.kind == "subscription":
        current_user.subscribed = True
    elif pay.kind == "maintenance" and pay.record_id:
        db.session.get(ProfitRecord, pay.record_id).status = "paid"
    db.session.commit()
    notify_admin("Payment received", f"{current_user.email} paid Rs.{pay.amount/100:.0f} ({pay.kind}).")
    send_mail(current_user.email, "Payment received - thank you!", f"We received Rs.{pay.amount/100:.0f} for {pay.kind}. Payment ID: {pay.razorpay_payment_id}")
    return jsonify(ok=True)


# ---------- AI features ----------
SYSTEM_CHAT = f"""You are the support assistant for The Bharat Tech, an Indian technology company.
Tagline: "Your Ideas. Our Technology. Shared Success."
Services: Web Development, Software Development, E-Commerce, Automation, AI & ML Solutions, Internal Business Tools.
Business model (state it accurately): the first {FREE_SITES} customer websites are completely FREE; customers pay Rs.1 to subscribe and get started;
a small monthly maintenance fee (about Rs.{MAINT_FEE}, never more than the month's profit) is charged ONLY after the project generates profit. No profit = no maintenance fee.
Be concise, friendly, and helpful. For quotes or complex needs, suggest the project request form or WhatsApp. Never invent prices beyond these facts."""


def ai_call(system, messages, max_tokens=1000):
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key: return None
    import anthropic
    r = anthropic.Anthropic(api_key=key).messages.create(
        model=os.getenv("AI_MODEL", "claude-sonnet-5-5"), max_tokens=max_tokens, system=system, messages=messages)
    return "".join(b.text for b in r.content if b.type == "text")


@app.route("/api/chat", methods=["POST"])
@limiter.limit("20/minute")
def api_chat():
    hist = (request.get_json(silent=True) or {}).get("messages", [])[-10:]
    msgs = [{"role": m["role"], "content": str(m["content"])[:2000]} for m in hist
            if m.get("role") in ("user", "assistant") and m.get("content")]
    if not msgs or msgs[-1]["role"] != "user": return jsonify(reply="Please type a message."), 400
    try:
        reply = ai_call(SYSTEM_CHAT, msgs, 600)
    except Exception as e:
        app.logger.error("AI chat error: %s", e); reply = None
    if reply is None:
        reply = (f"Our AI assistant is offline right now (service temporarily unavailable). Quick facts: "
                 f"first {FREE_SITES} websites are FREE, Rs.1 to start, "
                 "and maintenance is only charged after you earn profit. WhatsApp us for instant help!")
    return jsonify(reply=reply)


@app.route("/generator")
@login_required
def generator():
    return render_template("generator.html")


@app.route("/api/generate", methods=["POST"])
@login_required
@limiter.limit("10/hour")
def api_generate():
    d = request.get_json(silent=True) or {}
    prompt, mode = str(d.get("prompt", "")).strip()[:1500], d.get("mode", "website")
    if len(prompt) < 10: return jsonify(error="Please describe your idea in a bit more detail."), 400
    if mode == "automation":
        system = ("You are a business-automation architect. Given a business process, produce a clear step-by-step automation plan: "
                  "trigger, tools (prefer free/low-cost: Python, Google Sheets, WhatsApp Business API, Zapier/n8n), data flow, and a short Python sample if useful. Use plain text with short headings.")
    else:
        system = ("You are a senior front-end designer. Output ONE complete, self-contained, responsive HTML5 file (inline CSS, no external scripts, "
                  "no remote images, modern design) for the described business. Output ONLY the HTML, no markdown fences or commentary.")
    try:
        out = ai_call(system, [{"role": "user", "content": prompt}], 4000)
    except Exception as e:
        app.logger.error("AI generate error: %s", e)
        msg = str(e).lower()
        if "credit balance is too low" in msg or "insufficient_quota" in msg:
            return jsonify(error="Our AI service is temporarily paused (billing top-up in progress). "
                                  "Please try again shortly, or WhatsApp us for instant help."), 503
        if "rate_limit" in msg or "429" in msg:
            return jsonify(error="Our AI service is a bit busy right now. Please try again in a minute."), 429
        return jsonify(error="AI service error. Please try again."), 502
    if out is None: return jsonify(error="AI is not configured yet (missing ANTHROPIC_API_KEY)."), 503
    out = re.sub(r"^```(?:html)?\s*|\s*```$", "", out.strip())
    return jsonify(mode=mode, output=out)


# ---------- admin ----------
@app.route("/admin")
@admin_required
def admin():
    paid = Payment.query.filter_by(status="paid")
    stats = dict(users=User.query.filter_by(is_admin=False).count(), projects=Project.query.count(),
                 live=Project.query.filter_by(status="Live").count(),
                 revenue=sum(p.amount for p in paid) / 100,
                 due=sum(r.fee_due for r in ProfitRecord.query.filter_by(status="due")))
    return render_template("admin.html", stats=stats,
        users=User.query.order_by(User.created_at.desc()).all(),
        projects=Project.query.order_by(Project.created_at.desc()).all(),
        payments=Payment.query.order_by(Payment.created_at.desc()).limit(200).all(),
        records=ProfitRecord.query.order_by(ProfitRecord.created_at.desc()).all(),
        services=Service.query.all())


@app.route("/admin/project/<int:pid>", methods=["POST"])
@admin_required
def admin_project(pid):
    p = db.get_or_404(Project, pid)
    old = p.status
    p.status = request.form.get("status") if request.form.get("status") in STATUSES else p.status
    p.progress = max(0, min(100, int(request.form.get("progress") or 0)))
    if p.status == "Live": p.progress = 100
    p.live_url = request.form.get("live_url", "").strip()[:300] or None
    p.admin_notes = request.form.get("admin_notes", "").strip() or None
    db.session.commit()
    if old != p.status:
        send_mail(p.owner.email, f"Project update: {p.title}", f"Your project '{p.title}' is now: {p.status}. {p.live_url or ''}")
    flash(f"Project #{pid} updated.", "success")
    return redirect(url_for("admin") + "#projects")


@app.route("/admin/record/<int:rid>", methods=["POST"])
@admin_required
def admin_record(rid):
    rec = db.get_or_404(ProfitRecord, rid)
    if request.form.get("action") == "waive":
        rec.status = "waived"
    else:
        rec.revenue, rec.expenses = int(request.form.get("revenue") or 0), int(request.form.get("expenses") or 0)
        apply_fee(rec)
    db.session.commit(); flash("Maintenance record updated.", "success")
    return redirect(url_for("admin") + "#maintenance")


@app.route("/admin/service", methods=["POST"])
@admin_required
def admin_service():
    act, sid = request.form.get("action"), request.form.get("id")
    if act == "add" and request.form.get("name"):
        db.session.add(Service(name=request.form["name"][:120], description=request.form.get("description", ""),
                               icon=request.form.get("icon") or "bi-lightning-charge"))
    elif sid:
        s = db.get_or_404(Service, int(sid))
        if act == "toggle": s.active = not s.active
        elif act == "delete": db.session.delete(s)
    db.session.commit()
    return redirect(url_for("admin") + "#services")


@app.route("/admin/user/<int:uid>/toggle-admin", methods=["POST"])
@admin_required
def admin_toggle(uid):
    u = db.get_or_404(User, uid)
    if u.id != current_user.id: u.is_admin = not u.is_admin; db.session.commit()
    return redirect(url_for("admin") + "#users")


@app.errorhandler(403)
def e403(e): return render_template("error.html", code=403, msg="Access denied."), 403
@app.errorhandler(404)
def e404(e): return render_template("error.html", code=404, msg="Page not found."), 404
@app.errorhandler(413)
def e413(e): return render_template("error.html", code=413, msg="File too large (max 10 MB)."), 413


# ---------- bootstrap ----------
# (name, description, icon, Unsplash photo id) - list order = display order
DEFAULT_SERVICES = [
    ("Web Development", "Business websites, landing pages, web applications and custom platforms.", "bi-globe2", "photo-1547658719-da2b51169166"),
    ("Software Development", "Custom software solutions designed around specific business requirements.", "bi-code-slash", "photo-1461749280684-dccba630e2f6"),
    ("E-Commerce", "Online stores, product systems and commerce platforms.", "bi-cart3", "photo-1758524945013-b085b97d65d6"),
    ("Automation", "Business workflow automation, integrations and internal systems.", "bi-gear-wide-connected", "photo-1716191299980-a6e8827ba10b"),
    ("AI & ML Solutions", "AI-powered applications, intelligent automation and machine-learning projects where appropriate.", "bi-cpu", "photo-1485827404703-89b55fcc595e"),
    ("Internal Business Tools", "Dashboards, management systems, administrative platforms and operational tools.", "bi-speedometer2", "photo-1551288049-bebda4e38f71"),
]
SERVICE_IMAGES = {n: img for n, _, _, img in DEFAULT_SERVICES}
SERVICE_ORDER = list(SERVICE_IMAGES)
# old seeded names -> new names, so existing databases get upgraded once
LEGACY_SERVICES = {"Website Development": "Web Development", "AI Solutions": "AI & ML Solutions",
                   "Business Automation": "Automation"}


def active_services():
    rows = Service.query.filter_by(active=True).order_by(Service.id).all()
    return sorted(rows, key=lambda s: SERVICE_ORDER.index(s.name) if s.name in SERVICE_ORDER else len(SERVICE_ORDER))


def seed_services():
    """Fill an empty table, or upgrade the old 3-service set. Later admin edits are left alone."""
    legacy = Service.query.filter(Service.name.in_(list(LEGACY_SERVICES))).all()
    if not legacy and Service.query.count() > 0:
        return
    defaults = {n: (d, i) for n, d, i, _ in DEFAULT_SERVICES}
    for s in legacy:
        s.name = LEGACY_SERVICES[s.name]
        s.description, s.icon = defaults[s.name]
    have = {s.name for s in Service.query.all()}
    for n, d, i, _ in DEFAULT_SERVICES:
        if n not in have: db.session.add(Service(name=n, description=d, icon=i))


def init_db():
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    db.create_all()
    seed_services()
    em, pw = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
    if em and pw and not User.query.filter_by(email=em.lower()).first():
        a = User(name="Admin", email=em.lower(), is_admin=True, subscribed=True); a.set_password(pw); db.session.add(a)
    db.session.commit()


with app.app_context():
    init_db()

if __name__ == "__main__":
    # HOST=0.0.0.0 -> reachable on your LAN too (prints both 127.0.0.1 and 192.168.x.x links).
    # Debug is OFF by default because the debugger is unsafe on a network; set FLASK_DEBUG=1 in .env for local-only work.
    app.run(host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", 5000)),
            debug=(os.getenv("FLASK_DEBUG") == "1" and not PROD))
