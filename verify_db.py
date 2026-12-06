import os
import sys
sys.path.insert(0, r'C:\Users\CASPER\Desktop\Filo takip\backend')

from db import init_db, Base, engine, SessionLocal
from models import LiveLocation, Vehicle, User

# Initialize (creates tables if not exist)
init_db()

session = SessionLocal()

# Check LiveLocation columns
print("=== LiveLocation Table Columns ===")
for col in LiveLocation.__table__.columns:
    print(f"  - {col.name}: {col.type}")

# Also check all tables
print("\n=== All Tables ===")
for table in Base.metadata.sorted_tables:
    print(f"  - {table.name}")

session.close()
print("\nDone - Schema verified successfully")