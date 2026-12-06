import os
import sys

# Add backend to path
sys.path.insert(0, r'C:\Users\CASPER\Desktop\Filo takip\backend')

from db import init_db, Base, engine, SessionLocal
from models import LiveLocation, Vehicle, User

print("Starting schema verification...")
print(f"Current directory: {os.getcwd()}")
print(f"Backend exists: {os.path.exists('backend')}")

# Initialize database
print("Calling init_db()...")
init_db()
print("init_db() completed successfully")

# Check LiveLocation columns
print("\nLiveLocation columns:")
for col in LiveLocation.__table__.columns:
    print(f"  - {col.name}: {col.type}")

# List all tables
print("\nAll tables in Base.metadata:")
for table in Base.metadata.sorted_tables:
    print(f"  - {table.name}")

# Try to create a session and verify
session = SessionLocal()
print("\nSession created successfully")
session.close()

print("\n=== VERIFICATION COMPLETE ===")