"""Initialize PostgreSQL schema without creating the first ADMIN user."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.database import DB_BACKEND, init_db

if DB_BACKEND != "postgresql":
    raise SystemExit("Set DATABASE_URL to PostgreSQL in .env before running this script.")
init_db()
print("PostgreSQL schema initialized. No users or sample records were created.")
