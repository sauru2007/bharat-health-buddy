# create_tables.py
from app.db.session import Base, engine
from app import models

# Create all tables defined in models.py
Base.metadata.create_all(bind=engine)
print("Tables created successfully")
