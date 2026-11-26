from app import app
from models import db

with app.app_context():
    # This deletes all existing tables in your PostgreSQL database
    db.drop_all()
    print("🗑️ Old tables dropped.")
    
    # This rebuilds them using your brand new models.py schema
    db.create_all()
    print("✨ New tables created successfully!")