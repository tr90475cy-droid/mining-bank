# app.py
import os
import random
from decimal import Decimal
from datetime import datetime, timedelta
from functools import wraps

from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, jsonify
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from flask_migrate import Migrate
from flask_login import (
    LoginManager, login_required, current_user,
    login_user, logout_user, UserMixin
)
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from flask_mail import Mail, Message
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

# ==============================================================
# CONFIG
# ==============================================================
load_dotenv()
app = Flask(__name__)

# Core app config
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-secret-key')
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', 'sqlite:///app.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=30)

# Email config
app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS', 'True').lower() in ('1', 'true', 'yes')
app.config['MAIL_USERNAME'] = os.getenv("MAIL_USERNAME")
app.config['MAIL_PASSWORD'] = os.getenv("MAIL_PASSWORD")
app.config['MAIL_DEFAULT_SENDER'] = os.getenv(
    'MAIL_DEFAULT_SENDER',
    app.config.get('MAIL_USERNAME')
)

mail = Mail(app)
serializer = URLSafeTimedSerializer(app.config['SECRET_KEY'])

# Database
db = SQLAlchemy(app)
migrate = Migrate(app, db)

# ==============================================================
# LOGIN MANAGER
# ==============================================================
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login_page"

# ==============================================================
# MODELS
# ==============================================================
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    coin_balance = db.Column(db.Integer, default=0)
    cash_balance = db.Column(db.Numeric(12, 2), default=Decimal('0.00'))
    balance = db.Column(db.Numeric(12, 2), default=Decimal('0.00'))
    is_admin = db.Column(db.Boolean, default=False)
    account_type = db.Column(db.String(50), default='Normal')
    premium_expiry = db.Column(db.DateTime, nullable=True)
    account_number = db.Column(db.String(64), nullable=True)
    last_auto_mine = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    failed_logins = db.Column(db.Integer, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)
    is_verified = db.Column(db.Boolean, default=False)

    def set_password(self, pw: str):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw: str) -> bool:
        return check_password_hash(self.password_hash, pw)


class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    type = db.Column(db.String(80))
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    status = db.Column(db.String(40), default='completed')
    note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Withdraw(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    account_number = db.Column(db.String(50), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(10), nullable=False)
    usd_amount = db.Column(db.Numeric(12, 2), nullable=True)
    status = db.Column(db.String(20), default="Pending")
    date = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", backref="withdraws")

# ==============================================================
# LOGIN MANAGER LOADER
# ==============================================================
@login_manager.user_loader
def load_user(user_id):
    try:
        return User.query.get(int(user_id))
    except Exception:
        return None

# ==============================================================
# UTILITIES
# ==============================================================
def convert_coins_to_cash(user: User, coins_mined: int):
    """Convert mined coins into cash. 20 coins = ₦5.00"""
    COINS_PER_BATCH = 20
    CASH_PER_BATCH = Decimal('5.00')

    user.coin_balance += coins_mined
    batches = user.coin_balance // COINS_PER_BATCH
    if batches > 0:
        coins_converted = batches * COINS_PER_BATCH
        cash_added = (CASH_PER_BATCH * Decimal(batches)).quantize(Decimal('0.01'))

        user.coin_balance -= coins_converted
        user.cash_balance = (Decimal(user.cash_balance) + cash_added).quantize(Decimal('0.01'))

        tx = Transaction(
            user_id=user.id,
            type="coin_to_cash",
            amount=cash_added,
            note=f"Converted {coins_converted} coins → ₦{cash_added}"
        )
        db.session.add(tx)
        db.session.commit()
        return coins_converted, cash_added

    return 0, Decimal('0.00')


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash("Admin access required", "danger")
            return redirect(url_for("dashboard"))
        return fn(*args, **kwargs)
    return wrapper

# ==============================================================
# ROUTES
# ==============================================================

@app.route('/')
def index():
    return render_template('index.html')

# ----------------- REGISTER -----------------
@app.route('/register', methods=['GET', 'POST'])
def register_page():
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        email = (request.form.get('email') or '').strip()
        password = request.form.get('password')
        account_number = (request.form.get('account_number') or '').strip()

        if not username or not email or not password:
            flash("Fill required fields", "danger")
            return redirect(url_for('register_page'))

        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash("Username or email exists", "danger")
            return redirect(url_for('register_page'))

        user = User(username=username, email=email, account_number=account_number)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        # Send verification mail
        token = serializer.dumps(user.email, salt="email-confirm")
        confirm_url = url_for("verify_email", token=token, _external=True)
        msg = Message("Confirm your email", recipients=[user.email])
        msg.body = f"Hi {user.username}, click to verify: {confirm_url}\n\nExpires in 1h."
        try:
            mail.send(msg)
        except Exception as e:
            print("Mail error:", str(e))
            flash("Could not send verification email.", "warning")

        flash("Account created. Check your email to verify.", "info")
        return redirect(url_for("login_page"))

    return render_template('register.html')

@app.route("/verify/<token>")
def verify_email(token):
    try:
        email = serializer.loads(token, salt="email-confirm", max_age=3600)
    except SignatureExpired:
        flash("Verification expired.", "danger")
        return redirect(url_for("login_page"))
    except BadSignature:
        flash("Invalid link.", "danger")
        return redirect(url_for("login_page"))

    user = User.query.filter_by(email=email).first()
    if user:
        user.is_verified = True
        db.session.commit()
        flash("Email verified. You can now log in.", "success")
    return redirect(url_for("login_page"))

# ----------------- LOGIN -----------------
@app.route('/login', methods=['GET', 'POST'])
def login_page():
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip()
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()

        if not user:
            flash("User not found", "danger")
            return redirect(url_for('login_page'))

        if user.locked_until and datetime.utcnow() < user.locked_until:
            flash(f"Account locked until {user.locked_until}", "danger")
            return redirect(url_for('login_page'))

        if not user.check_password(password):
            user.failed_logins += 1
            if user.failed_logins >= 5:
                user.locked_until = datetime.utcnow() + timedelta(minutes=15)
                flash("Too many failed attempts. Locked 15 min.", "danger")
            else:
                flash("Incorrect password", "danger")
            db.session.commit()
            return redirect(url_for('login_page'))

        if not user.is_verified:
            flash("Verify your email first.", "warning")
            return redirect(url_for("login_page"))

        user.failed_logins, user.locked_until = 0, None
        db.session.commit()

        login_user(user)
        return redirect(url_for('dashboard'))

    return render_template('login.html')

@app.route('/logout')
@login_required
def logout_page():
    logout_user()
    flash("Logged out", "info")
    return redirect(url_for('index'))

# ----------------- DASHBOARD -----------------
@app.route('/dashboard')
@login_required
def dashboard():
    transactions = Transaction.query.filter_by(user_id=current_user.id).order_by(Transaction.created_at.desc()).limit(20).all()
    return render_template('dashboard.html', user=current_user, transactions=transactions)

@app.route('/ads')
@login_required
def ads_page():
    # Record ad watch as transaction
    tx = Transaction(
        user_id=current_user.id,
        type="watch_ad",
        amount=Decimal("0.00"),
        note="User watched an ad"
    )
    db.session.add(tx)
    db.session.commit()
    return render_template('ads.html', user=current_user)

# ----------------- WITHDRAW -----------------
@app.route('/withdraw', methods=['GET', 'POST'])
@login_required
def withdraw_page():
    if request.method == 'POST':
        try:
            amount = Decimal(request.form['amount'])
        except Exception:
            flash("Invalid amount", "danger")
            return redirect(url_for('withdraw_page'))

        if current_user.cash_balance < amount:
            flash("Insufficient balance.", "danger")
        else:
            withdraw = Withdraw(
                user_id=current_user.id,
                account_number=request.form.get('accountNumber'),
                amount=amount,
                currency=request.form.get('currency'),
                usd_amount=amount
            )
            current_user.cash_balance -= amount
            db.session.add(withdraw)
            db.session.commit()
            flash("Withdrawal request submitted!", "success")

    withdraws = Withdraw.query.filter_by(user_id=current_user.id).order_by(Withdraw.date.desc()).all()
    return render_template("withdraw.html", user=current_user, withdraws=withdraws)

# ----------------- ADMIN -----------------
@app.route('/admin')
@login_required
@require_admin
def admin_page():
    withdraws = Withdraw.query.order_by(Withdraw.date.desc()).all()
    users = User.query.order_by(User.created_at.desc()).all()
    txs = Transaction.query.order_by(Transaction.created_at.desc()).all()
    return render_template('admin.html', withdraws=withdraws, users=users, transactions=txs)

@app.route('/admin/withdraw/<int:req_id>/approve', methods=['POST'])
@login_required
@require_admin
def admin_approve(req_id):
    req = Withdraw.query.get(req_id)
    if req and req.status == "Pending":
        req.status = "Approved"
        db.session.add(Transaction(user_id=req.user_id, type="withdraw_approved", amount=-req.amount, note=f"Approved withdraw #{req.id}"))
        db.session.commit()
        flash(f"Withdraw #{req.id} approved", "success")
    return redirect(url_for('admin_page'))

@app.route('/admin/withdraw/<int:req_id>/decline', methods=['POST'])
@login_required
@require_admin
def admin_decline(req_id):
    req = Withdraw.query.get(req_id)
    if req and req.status == "Pending":
        req.status = "Declined"
        db.session.commit()
        flash(f"Withdraw #{req.id} declined", "info")
    return redirect(url_for('admin_page'))

# ==============================================================
# INIT DB + ADMIN CREATION
# ==============================================================
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        # Ensure admin user exists
        admin = User.query.filter_by(email="admin@example.com").first()
        if not admin:
            admin = User(username="admin", email="admin@example.com", is_admin=True, is_verified=True)
            admin.set_password("AdminStrongPass123!")
            db.session.add(admin)
            db.session.commit()
            print("✅ Admin created: oladipobright12@gmail.com / AdminStrongPass123!")

    app.run(debug=True)
