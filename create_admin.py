# create_admin.py
from app import db, User
from app import app
with app.app_context():
    if not User.query.filter_by(username='admin').first():
        u = User(username='admin', email='admin@example.com', is_admin=True)
        u.set_password('adminpass')
        db.session.add(u)
        db.session.commit()
        print('admin created')
    else:
        print('admin exists')
