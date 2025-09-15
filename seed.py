# seed.py
from app import db, User, Transaction
from app import app
from decimal import Decimal
with app.app_context():
    if not User.query.filter_by(username='alice').first():
        u = User(username='alice', email='alice@example.com')
        u.set_password('password')
        u.balance = Decimal('1.00')
        db.session.add(u)
        db.session.commit()
        print('alice created')
