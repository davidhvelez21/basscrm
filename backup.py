"""Genera un respaldo consistente de SQLite mientras el CRM está funcionando."""
import sqlite3
from datetime import datetime
from pathlib import Path
from server import DATA, DB_FILE, init_database

init_database()
folder = DATA.parent / 'backups'
folder.mkdir(parents=True, exist_ok=True)
path = folder / f'basscrm_{datetime.now():%Y%m%d_%H%M%S}.sqlite3'
with sqlite3.connect(DB_FILE) as source, sqlite3.connect(path) as target:
    source.backup(target)
print('Respaldo completado:', path)
