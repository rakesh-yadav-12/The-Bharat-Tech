from datetime import datetime
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(30))
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    subscribed = db.Column(db.Boolean, default=False)  # paid the Rs.1 starter subscription
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    projects = db.relationship("Project", backref="owner", lazy=True)

    def set_password(self, pw): self.password_hash = generate_password_hash(pw)
    def check_password(self, pw): return check_password_hash(self.password_hash, pw)


class Service(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    icon = db.Column(db.String(60), default="bi-lightning-charge")
    active = db.Column(db.Boolean, default=True)


class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    service = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    file_path = db.Column(db.String(255))
    status = db.Column(db.String(30), default="Requested")  # Requested/In Progress/Live/Cancelled
    progress = db.Column(db.Integer, default=0)
    is_free = db.Column(db.Boolean, default=False)
    live_url = db.Column(db.String(300))
    admin_notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    records = db.relationship("ProfitRecord", backref="project", lazy=True, order_by="ProfitRecord.period.desc()")


class ProfitRecord(db.Model):
    """Monthly profit report. Maintenance fee is due ONLY if profit > 0."""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    period = db.Column(db.String(7), nullable=False)  # YYYY-MM
    revenue = db.Column(db.Integer, default=0)
    expenses = db.Column(db.Integer, default=0)
    profit = db.Column(db.Integer, default=0)
    fee_due = db.Column(db.Integer, default=0)  # INR
    status = db.Column(db.String(20), default="nil")  # nil / due / paid / waived
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint("project_id", "period"),)


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    record_id = db.Column(db.Integer, db.ForeignKey("profit_record.id"))
    kind = db.Column(db.String(20), nullable=False)  # subscription / maintenance
    amount = db.Column(db.Integer, nullable=False)  # paise
    razorpay_order_id = db.Column(db.String(100), index=True)
    razorpay_payment_id = db.Column(db.String(100))
    status = db.Column(db.String(20), default="created")  # created / paid / failed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship("User")
