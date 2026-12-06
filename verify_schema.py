import os
from db import init_db, Base, engine, SessionLocal
init_db()
print('Tables created successfully')
from models import LiveLocation
cols = [c.name for c in LiveLocation.__table__.columns]
print('LiveLocation columns:', cols)
session = SessionLocal()
session.close()
print('Done')