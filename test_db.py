#!/usr/bin/env python
import os
import sys

print(f"Python executable: {sys.executable}")
print(f"Working directory: {os.getcwd()}")
print(f"Backend dir exists: {os.path.isdir('backend')}")

# Add backend to path
sys.path.insert(0, os.path.join(os.getcwd(), 'backend'))

from db import init_db, Base, engine, SessionLocal
from models import LiveLocation, Vehicle, User

print("\n--- Initializing database ---")
try:
    init_db()
    print("init_db() succeeded!")
except Exception as e:
    print(f"init_db() FAILED: {e}")
    import traceback
    traceback.print_exc()

# Check if file was created
db_path = os.path.join(os.getcwd(), 'backend', 'fleet.db')
print(f"\nDB file path: {db_path}")
print(f"DB file exists: {os.path.exists(db_path)}")

# List what's in backend
print(f"\nBackend directory contents:")
if os.path.isdir('backend'):
    for f in os.listdir('backend'):
        print(f"  {f}")
else:
    print("  (backend directory does not exist)")

# Try creating session
print("\n--- Trying session creation ---")
try:
    session = SessionLocal()
    print("Session created successfully")
    session.close()
    print("Session closed successfully")
except Exception as e:
    print(f"Session creation FAILED: {e}")
    import traceback
    traceback.print_exc()

print("\nDone")