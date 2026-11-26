from app import app, db
from sqlalchemy import text

with app.app_context():
    try:
        # This manually injects the missing column into your existing PostgreSQL table
        db.session.execute(text("ALTER TABLE users ADD COLUMN is_verified BOOLEAN DEFAULT FALSE;"))
        db.session.commit()
        print("✅ Successfully added 'is_verified' column to the users table!")
    except Exception as e:
        print(f"❌ Error: {e}")