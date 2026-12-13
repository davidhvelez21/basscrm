"""BassCRM: CRM privado con SQLite y servidor HTTP, sin dependencias externas."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BASE = Path(__file__).resolve().parent
DATA = Path(os.getenv('BASSCRM_DATA_DIR', str(BASE / 'data'))).resolve()
DB_FILE = DATA / 'basscrm.sqlite3'
DATA.mkdir(parents=True, exist_ok=True)
COOKIE_NAME = 'basscrm_session'
COOKIE_SECURE = os.getenv('BASSCRM_COOKIE_SECURE', '0') == '1'
SESSION_SECONDS = 7 * 24 * 60 * 60
STATUSES = ['Nuevo', 'Call Back', 'Potencial'] + [f'No Answer {i}' for i in range(1, 10)] + ['Contactado', 'No interesado', 'Cerrado']
APPOINTMENT_STATUSES = ('scheduled', 'completed', 'cancelled')
LOGIN_FAILURES = defaultdict(deque)
LOCK = threading.Lock()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def hash_password(password):
    salt = secrets.token_bytes(16)
    rounds = 450000
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, rounds)
    return f'pbkdf2_sha256${rounds}${salt.hex()}${digest.hex()}'


def verify_password(password, encoded):
    try:
        _, rounds, salt, stored = encoded.split('$')
        digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(digest, bytes.fromhex(stored))
    except (ValueError, TypeError):
        return False


@contextmanager
def db_open():
    db = sqlite3.connect(DB_FILE, timeout=8)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=8000')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_database():
    with db_open() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL CHECK(role IN ('admin', 'agent')),
                password_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                country TEXT NOT NULL DEFAULT '',
                campaign TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Nuevo',
                assigned_to INTEGER REFERENCES users(id),
                created_by INTEGER REFERENCES users(id),
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_clients_assigned ON clients(assigned_to, archived);
            CREATE INDEX IF NOT EXISTS idx_clients_status ON clients(status);
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                author_id INTEGER NOT NULL REFERENCES users(id),
                body TEXT NOT NULL,
                is_private INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id),
                title TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','completed','cancelled')),
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments(starts_at);
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id),
                csrf TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );
        ''')
        db.execute('DELETE FROM sessions WHERE expires_at < ?', (int(time.time()),))
        if db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0:
            initial = os.getenv('BASSCRM_ADMIN_PASSWORD', '')
            initial_hash = os.getenv('BASSCRM_ADMIN_PASSWORD_HASH', '').strip()
            if initial_hash.startswith('pbkdf2_sha256$') and initial_hash.count('$') == 3:
                # Despliegue en la nube: se entrega solo el hash, nunca la contraseña en claro.
                db.execute('INSERT INTO users(username,full_name,role,password_hash,must_change_password,created_at) VALUES(?,?,?,?,0,?)',
                           ('david', 'David', 'admin', initial_hash, utc_now()))
                print('Cuenta inicial: david (hash tomado de BASSCRM_ADMIN_PASSWORD_HASH).')
            elif initial:
                # Despliegue en la nube: contraseña inicial fuerte definida por variable de entorno.
                clean_password(initial)
                db.execute('INSERT INTO users(username,full_name,role,password_hash,must_change_password,created_at) VALUES(?,?,?,?,0,?)',
                           ('david', 'David', 'admin', hash_password(initial), utc_now()))
                print('Cuenta inicial: david (contraseña tomada de BASSCRM_ADMIN_PASSWORD).')
            else:
                db.execute('INSERT INTO users(username,full_name,role,password_hash,must_change_password,created_at) VALUES(?,?,?,?,1,?)',
                           ('david', 'David', 'admin', hash_password('1234'), utc_now()))
                print('Cuenta inicial: david / 1234. Cambia esta contraseña antes de publicar en internet.')


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def fail(code, message):
    raise ApiError(code, message)


def clean(value, label, maxlen=150, required=False):
    value = str(value or '').strip()
    if len(value) > maxlen:
        fail(400, f'{label}: máximo {maxlen} caracteres.')
    if required and not value:
        fail(400, f'{label} es obligatorio.')
    return value


def email_valid(value):
    return not value or bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value))


# ---------- Importación de Excel (.xlsx) sin dependencias externas ----------
XLSX_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
XLSX_MAX_XML = 40 * 1024 * 1024  # límite de XML descomprimido (protección contra zip bomb)
XLSX_HEADERS = {
    'full_name': ('nombre', 'nombres', 'fullname', 'name', 'cliente', 'nombrecompleto', 'nombreyapellido', 'contacto', 'lead'),
    'email': ('correo', 'email', 'mail', 'correoelectronico', 'emailaddress'),
    'phone': ('telefono', 'phone', 'numero', 'celular', 'movil', 'whatsapp', 'tel', 'phonenumber'),
    'country': ('pais', 'country'),
    'campaign': ('campana', 'campaign', 'fuente', 'origen'),
    'status': ('estado', 'status'),
    'note': ('description', 'descripcion', 'notas', 'nota', 'comentario', 'comentarios', 'observaciones', 'info', 'detalles'),
}


def _xlsx_xml(z, name):
    info = z.getinfo(name)
    if info.file_size > XLSX_MAX_XML:
        fail(400, 'El Excel es demasiado grande.')
    raw = z.read(name)
    if b'<!DOCTYPE' in raw[:2000] or b'<!ENTITY' in raw:
        fail(400, 'Excel inválido.')
    import xml.etree.ElementTree as ET
    return ET.fromstring(raw)


def read_xlsx_rows(blob):
    """Devuelve las filas (listas de texto) de la primera hoja del Excel."""
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        names = z.namelist()
        shared = []
        if 'xl/sharedStrings.xml' in names:
            for si in _xlsx_xml(z, 'xl/sharedStrings.xml').findall(XLSX_NS + 'si'):
                shared.append(''.join(t.text or '' for t in si.iter(XLSX_NS + 't')))
        sheets = sorted((n for n in names if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n)),
                        key=lambda n: int(re.search(r'(\d+)\.xml$', n).group(1)))
        if not sheets:
            fail(400, 'El Excel no tiene hojas.')
        rows = []
        for r in _xlsx_xml(z, sheets[0]).iter(XLSX_NS + 'row'):
            row = {}
            for c in r.findall(XLSX_NS + 'c'):
                ref = re.match(r'[A-Z]+', c.get('r', 'A'))
                col = 0
                for ch in ref.group():
                    col = col * 26 + ord(ch) - 64
                t, v = c.get('t'), c.find(XLSX_NS + 'v')
                if t == 's' and v is not None:
                    val = shared[int(v.text)]
                elif t == 'inlineStr':
                    val = ''.join(x.text or '' for x in c.iter(XLSX_NS + 't'))
                else:
                    val = v.text if v is not None and v.text else ''
                    if re.fullmatch(r'\d+\.0', val):
                        val = val[:-2]
                    elif re.fullmatch(r'\d(\.\d+)?E\+\d+', val):  # teléfonos guardados como número científico
                        val = str(int(float(val)))
                row[col - 1] = str(val).strip()
            if any(row.values()):
                rows.append([row.get(i, '') for i in range(max(row) + 1)])
            if len(rows) > 5001:
                fail(400, 'Máximo 5000 clientes por importación.')
        return rows
    except (zipfile.BadZipFile, KeyError, ValueError, IndexError):
        fail(400, 'No se pudo leer el archivo. Asegúrate de que sea un Excel .xlsx.')


def _norm_header(s):
    return re.sub(r'[^a-z0-9]', '', str(s).lower().translate(str.maketrans('áéíóúüñ', 'aeiouun')))


def detect_xlsx_columns(rows):
    """Devuelve (mapa campo->columna, filas de datos). Funciona con o sin fila de encabezados."""
    if not rows:
        return {}, [], None
    width = max(len(r) for r in rows)
    header = [_norm_header(c) for c in rows[0]]
    mapping = {}
    for field, opts in XLSX_HEADERS.items():
        for i, h in enumerate(header):
            if h in opts and i not in mapping.values():
                mapping[field] = i
                break
    if any(k in mapping for k in ('full_name', 'email', 'phone')):
        return mapping, rows[1:], [str(c).strip() for c in rows[0]]
    # Sin encabezados: deducir cada columna por su contenido
    sample = rows[:200]
    def ratio(i, test):
        vals = [r[i] for r in sample if i < len(r) and r[i]]
        return (sum(1 for v in vals if test(v)) / len(vals)) if vals else 0, vals
    is_email = lambda v: bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', v))
    is_phone = lambda v: bool(re.fullmatch(r'\+?[\d\s\-().]{7,20}', v)) and 7 <= len(re.sub(r'\D', '', v)) <= 15
    is_country = lambda v: bool(re.fullmatch(r'[A-Za-z]{2,3}', v))
    free = []
    for i in range(width):
        r_email, vals = ratio(i, is_email)
        if not vals:
            continue
        if r_email > 0.6 and 'email' not in mapping:
            mapping['email'] = i; continue
        if ratio(i, is_phone)[0] > 0.6 and 'phone' not in mapping:
            mapping['phone'] = i; continue
        if ratio(i, is_country)[0] > 0.8 and 'country' not in mapping:
            mapping['country'] = i; continue
        free.append((i, sum(len(v) for v in vals) / len(vals)))
    free.sort(key=lambda x: x[1])
    if free:
        mapping['full_name'] = free[0][0]
    if len(free) > 1:
        mapping['note'] = free[-1][0]
    return mapping, rows, None


def tidy_note(text):
    text = str(text or '').replace('_', ' ').replace(' | ', '\n')
    return re.sub(r'[ \t]+', ' ', text).strip()[:3000]


def clean_password(v):
    if not isinstance(v, str) or len(v) < 8 or len(v) > 128 or not re.search('[A-Za-z]', v) or not re.search('[0-9]', v):
        fail(400, 'La contraseña debe tener al menos 8 caracteres, una letra y un número.')
    return v


def public_user(row):
    if row is None:
        return None
    return {k: row[k] for k in ('id','username','full_name','email','role','is_active','must_change_password','created_at')}


def get_client(db, cid, user):
    row = db.execute('''SELECT c.*,u.full_name AS assigned_name FROM clients c
                        LEFT JOIN users u ON u.id=c.assigned_to WHERE c.id=? AND c.archived=0''', (cid,)).fetchone()
    if not row:
        fail(404, 'Cliente no encontrado.')
    if user['role'] != 'admin' and row['assigned_to'] != user['id']:
        fail(403, 'No tienes acceso a este cliente.')
    return dict(row)


def resolve_assignee(db, value):
    if value in (None, '', 'null'):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        fail(400, 'Trabajador asignado inválido.')
    row = db.execute('SELECT id FROM users WHERE id=? AND is_active=1', (value,)).fetchone()
    if not row:
        fail(400, 'El trabajador asignado no está activo.')
    return value


def normalize_iso(v):
    try:
        d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        if d.tzinfo is None:
            fail(400, 'La cita debe incluir zona horaria.')
        d = d.astimezone(timezone.utc)
        return d.isoformat(timespec='seconds')
    except ValueError:
        fail(400, 'Fecha y hora de la cita inválidas.')


def session_from_header(header):
    try:
        cookie = SimpleCookie()
        cookie.load(header or '')
        raw = cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else None
        if not raw or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', raw):
            return None, None
        thash = hashlib.sha256(raw.encode('ascii')).hexdigest()
        with db_open() as db:
            s = db.execute('SELECT * FROM sessions WHERE token_hash=? AND expires_at>?', (thash, int(time.time()))).fetchone()
            if not s:
                return None, None
            u = None
            if s['user_id'] is not None:
                u = db.execute('SELECT * FROM users WHERE id=? AND is_active=1', (s['user_id'],)).fetchone()
            return dict(s), dict(u) if u else None
    except Exception:
        return None, None


def new_session(user_id=None):
    raw = secrets.token_urlsafe(40)
    token_hash = hashlib.sha256(raw.encode('ascii')).hexdigest()
    csrf = secrets.token_urlsafe(32)
    with db_open() as db:
        db.execute('INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES(?,?,?,?)',
                   (token_hash, user_id, csrf, int(time.time())+SESSION_SECONDS))
    return raw, csrf


def delete_session(s):
    if s:
        with db_open() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (s['token_hash'],))


class CRMHandler(BaseHTTPRequestHandler):
    server_version = 'BassCRM/1.0'
    sys_version = ''

    def log_message(self, fmt, *args):
        print('%s - [%s] %s' % (self.address_string(), self.log_date_time_string(), fmt % args))

    def end_common(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")

    def send_blob(self, body, content_type, status=200, cookie=None, attachment=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_common()
        if cookie is not None:
            flags = '; Secure' if COOKIE_SECURE else ''
            self.send_header('Set-Cookie', f'{COOKIE_NAME}={cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_SECONDS}{flags}')
        if attachment:
            self.send_header('Content-Disposition', f'attachment; filename="{attachment}"')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_json(self, data, status=200, cookie=None):
        self.send_blob(json.dumps(data, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8', status, cookie)

    def body_json(self, maxsize=1024*1024):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            fail(400, 'Longitud de solicitud inválida.')
        if size < 1 or size > maxsize:
            fail(413, 'Solicitud demasiado grande o vacía.')
        if 'application/json' not in self.headers.get('Content-Type', ''):
            fail(415, 'Se requiere application/json.')
        try:
            data = json.loads(self.rfile.read(size).decode('utf-8'))
        except (UnicodeError, json.JSONDecodeError):
            fail(400, 'JSON inválido.')
        if not isinstance(data, dict):
            fail(400, 'Se requiere un objeto JSON.')
        return data

    def do_GET(self): self.process('GET')
    def do_POST(self): self.process('POST')
    def do_PATCH(self): self.process('PATCH')
    def do_DELETE(self): self.process('DELETE')
    def do_HEAD(self): self.process('HEAD')

    def process(self, method):
        path = urlsplit(self.path).path
        try:
            if path.startswith('/api/'):
                self.api(method, path)
            elif method in ('GET', 'HEAD'):
                static_map = {'/':BASE/'templates/index.html', '/index.html':BASE/'templates/index.html',
                              '/static/css/app.css':BASE/'static/css/app.css', '/static/js/app.js':BASE/'static/js/app.js'}
                file = static_map.get(path)
                if not file or not file.is_file():
                    fail(404, 'Página no encontrada.')
                ct = mimetypes.guess_type(str(file))[0] or 'text/html'
                self.send_blob(file.read_bytes(), ct + '; charset=utf-8')
            else:
                fail(405, 'Método no permitido.')
        except ApiError as e:
            self.send_json({'error':e.message}, e.status)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            import traceback
            traceback.print_exc()
            try: self.send_json({'error':'Error interno del servidor.'}, 500)
            except (BrokenPipeError, ConnectionResetError): pass

    def api(self, method, path):
        session, user = session_from_header(self.headers.get('Cookie', ''))
        q = parse_qs(urlsplit(self.path).query)
        if path == '/api/session' and method == 'GET':
            if session:
                self.send_json({'csrf':session['csrf'], 'user':public_user(user)})
            else:
                cookie, csrf = new_session()
                self.send_json({'csrf':csrf, 'user':None}, cookie=cookie)
            return
        if method in ('POST','PATCH','DELETE'):
            csrf = self.headers.get('X-CSRF-Token', '')
            if not session or not csrf or not hmac.compare_digest(csrf, session['csrf']):
                fail(403, 'Sesión o token CSRF inválido. Actualiza la página.')
            origin = self.headers.get('Origin', '')
            if origin and origin != 'null':
                host = self.headers.get('Host', '')
                if origin not in (f'http://{host}', f'https://{host}'):
                    fail(403, 'Origen no permitido.')
        if path == '/api/login' and method == 'POST':
            data = self.body_json()
            username = clean(data.get('username'), 'Usuario', 60).lower()
            pwd = str(data.get('password',''))
            key = (self.client_address[0], username)
            with LOCK:
                fails = LOGIN_FAILURES[key]
                while fails and fails[0] < time.time()-900: fails.popleft()
                if len(fails)>=6: fail(429, 'Demasiados intentos. Intenta más tarde.')
            with db_open() as db:
                row = db.execute('SELECT * FROM users WHERE username=? AND is_active=1', (username,)).fetchone()
            if not row or not verify_password(pwd, row['password_hash']):
                with LOCK: LOGIN_FAILURES[key].append(time.time())
                fail(401, 'Usuario o contraseña incorrectos.')
            with LOCK: LOGIN_FAILURES.pop(key, None)
            delete_session(session)
            cookie, csrf = new_session(row['id'])
            self.send_json({'user':public_user(row), 'csrf':csrf}, cookie=cookie)
            return
        if path == '/api/logout' and method == 'POST':
            delete_session(session)
            cookie, csrf = new_session()
            self.send_json({'csrf':csrf}, cookie=cookie)
            return
        if not user:
            fail(401, 'Inicia sesión para continuar.')
        is_admin = user['role'] == 'admin'
        uid = user['id']

        if path == '/api/me' and method == 'GET':
            self.send_json({'user':public_user(user)})
            return
        if path == '/api/me/password' and method == 'POST':
            d = self.body_json()
            if not verify_password(str(d.get('current_password','')), user['password_hash']):
                fail(400, 'Contraseña actual incorrecta.')
            newpass = clean_password(d.get('new_password'))
            if newpass == str(d.get('current_password')):
                fail(400, 'Elige una contraseña diferente.')
            with db_open() as db:
                db.execute('UPDATE users SET password_hash=?,must_change_password=0 WHERE id=?', (hash_password(newpass),uid))
                db.execute('DELETE FROM sessions WHERE user_id=? AND token_hash<>?', (uid, session['token_hash']))
            self.send_json({'message':'Contraseña actualizada.'})
            return

        if path == '/api/users' and method == 'GET':
            with db_open() as db:
                if is_admin:
                    rows = db.execute('''SELECT u.id,u.username,u.full_name,u.email,u.role,u.is_active,u.must_change_password,u.created_at,
                         COUNT(c.id) AS client_count FROM users u LEFT JOIN clients c ON c.assigned_to=u.id AND c.archived=0
                         GROUP BY u.id ORDER BY u.role DESC,u.full_name''').fetchall()
                else:
                    rows = db.execute('''SELECT u.id,u.username,u.full_name,u.email,u.role,u.is_active,u.must_change_password,u.created_at,
                         COUNT(c.id) AS client_count FROM users u LEFT JOIN clients c ON c.assigned_to=u.id AND c.archived=0
                         WHERE u.id=? GROUP BY u.id''', (uid,)).fetchall()
            self.send_json({'users':[dict(row) for row in rows]})
            return
        if path == '/api/users' and method == 'POST':
            if not is_admin: fail(403, 'Solo el administrador puede crear trabajadores.')
            d = self.body_json()
            username = clean(d.get('username'), 'Usuario', 60, True).lower()
            if not re.fullmatch('[a-z0-9._-]{3,60}', username): fail(400, 'Usuario: 3–60 caracteres, letras, números, punto, guion o guion bajo.')
            name = clean(d.get('full_name'), 'Nombre', 150, True)
            email = clean(d.get('email'), 'Correo', 150)
            if not email_valid(email): fail(400, 'Correo inválido.')
            pwd = clean_password(d.get('password'))
            role = d.get('role','agent')
            if role not in ('admin','agent'): fail(400, 'Rol inválido.')
            try:
                with db_open() as db:
                    cur = db.execute('INSERT INTO users(username,full_name,email,role,password_hash,created_at) VALUES(?,?,?,?,?,?)',
                                     (username,name,email,role,hash_password(pwd),utc_now()))
                self.send_json({'id':cur.lastrowid},201)
            except sqlite3.IntegrityError:
                fail(409,'Ese nombre de usuario ya existe.')
            return
        match = re.fullmatch(r'/api/users/(\d+)', path)
        if match and method == 'PATCH':
            if not is_admin: fail(403, 'Solo el administrador puede modificar trabajadores.')
            target = int(match.group(1))
            d = self.body_json()
            updates = []
            vals = []
            if 'full_name' in d:
                updates.append('full_name=?'); vals.append(clean(d['full_name'],'Nombre',150,True))
            if 'email' in d:
                em = clean(d['email'],'Correo',150)
                if not email_valid(em): fail(400,'Correo inválido.')
                updates.append('email=?'); vals.append(em)
            if 'is_active' in d:
                if target==uid and not d['is_active']: fail(400,'No puedes desactivar tu propia cuenta.')
                updates.append('is_active=?'); vals.append(1 if d['is_active'] else 0)
            if not updates: fail(400, 'No hay cambios.')
            with db_open() as db:
                c = db.execute('UPDATE users SET '+','.join(updates)+' WHERE id=?', (*vals,target))
                if not c.rowcount: fail(404,'Trabajador no encontrado.')
                if 'is_active' in d and not d['is_active']:
                    db.execute('DELETE FROM sessions WHERE user_id=?', (target,))
            self.send_json({'message':'Trabajador actualizado.'})
            return
        match = re.fullmatch(r'/api/users/(\d+)/password',path)
        if match and method == 'POST':
            if not is_admin: fail(403,'Solo el administrador puede restablecer contraseñas.')
            target = int(match.group(1))
            d = self.body_json()
            pwd = clean_password(d.get('password'))
            with db_open() as db:
                cur = db.execute('UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?', (hash_password(pwd),target))
                if not cur.rowcount: fail(404,'Trabajador no encontrado.')
                db.execute('DELETE FROM sessions WHERE user_id=? AND token_hash<>?', (target, session['token_hash'] if target==uid else ''))
            self.send_json({'message':'Contraseña restablecida. El trabajador deberá cambiarla.'})
            return

        if path == '/api/dashboard' and method == 'GET':
            where = 'WHERE c.archived=0' + ('' if is_admin else ' AND c.assigned_to=?')
            args = [] if is_admin else [uid]
            with db_open() as db:
                total = db.execute('SELECT COUNT(*) FROM clients c '+where, args).fetchone()[0]
                statuses = [dict(r) for r in db.execute('SELECT c.status,COUNT(*) AS count FROM clients c '+where+' GROUP BY c.status',args).fetchall()]
                appointments = [dict(r) for r in db.execute('''SELECT a.*,c.full_name AS client_name,u.full_name AS agent_name
                     FROM appointments a JOIN clients c ON c.id=a.client_id JOIN users u ON u.id=a.user_id
                     WHERE c.archived=0 AND a.status='scheduled' AND a.starts_at>=? ''' + ('' if is_admin else ' AND c.assigned_to=?') + ''' ORDER BY a.starts_at LIMIT 8''', (utc_now(), *args)).fetchall()]
                due = db.execute('''SELECT COUNT(*) FROM appointments a JOIN clients c ON c.id=a.client_id
                    WHERE c.archived=0 AND a.status='scheduled' AND a.starts_at>=? AND a.starts_at<=?''' + ('' if is_admin else ' AND c.assigned_to=?'),
                    (utc_now(),(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(timespec='seconds'),*args)).fetchone()[0]
            self.send_json({'total_clients':total,'statuses':statuses,'appointments':appointments,'appointments_24h':due})
            return

        if path == '/api/clients' and method == 'GET':
            filters=['c.archived=0']
            params=[]
            if not is_admin:
                filters.append('c.assigned_to=?');params.append(uid)
            search = clean(q.get('search',[''])[0], 'Búsqueda', 120)
            if search:
                filters.append('(c.full_name LIKE ? OR c.phone LIKE ? OR c.email LIKE ? OR c.country LIKE ?)')
                params.extend(['%'+search+'%']*4)
            st = q.get('status',[''])[0]
            if st and st!='all':
                if st not in STATUSES: fail(400,'Estado inválido.')
                filters.append('c.status=?');params.append(st)
            assignee = q.get('assignee',[''])[0]
            if is_admin and assignee:
                if assignee=='unassigned': filters.append('c.assigned_to IS NULL')
                else:
                    try: aid=int(assignee)
                    except ValueError: fail(400,'Trabajador inválido.')
                    filters.append('c.assigned_to=?');params.append(aid)
            try: page=max(1,min(100000,int(q.get('page',['1'])[0])))
            except ValueError: page=1
            condition=' AND '.join(filters)
            with db_open() as db:
                total=db.execute('SELECT COUNT(*) FROM clients c WHERE '+condition,params).fetchone()[0]
                rows = db.execute('''SELECT c.*,u.full_name AS assigned_name,
                  (SELECT COUNT(*) FROM comments cm WHERE cm.client_id=c.id AND (cm.is_private=0 OR cm.author_id=?)) AS comment_count
                  FROM clients c LEFT JOIN users u ON u.id=c.assigned_to WHERE '''+condition+''' ORDER BY c.updated_at DESC,c.id DESC LIMIT 100 OFFSET ?''',
                  (uid,*params,(page-1)*100)).fetchall()
            self.send_json({'clients':[dict(r) for r in rows],'total':total,'page':page,'page_size':100})
            return
        if path == '/api/clients' and method == 'POST':
            d = self.body_json()
            name = clean(d.get('full_name'),'Nombre',150,True)
            fields = self.client_fields(d, include_name=False)
            with db_open() as db:
                assigned_id = resolve_assignee(db,d.get('assigned_to',uid)) if is_admin else uid
                now = utc_now()
                cur = db.execute('''INSERT INTO clients(full_name,phone,email,country,campaign,status,assigned_to,created_by,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)''', (name,fields['phone'],fields['email'],fields['country'],fields['campaign'],fields['status'],assigned_id,uid,now,now))
                cid = cur.lastrowid
            self.send_json({'id':cid},201)
            return
        match = re.fullmatch(r'/api/clients/(\d+)',path)
        if match and method == 'GET':
            cid=int(match.group(1))
            with db_open() as db:
                client=get_client(db,cid,user)
                comments=[dict(r) for r in db.execute('''SELECT m.*,u.full_name AS author_name FROM comments m JOIN users u ON u.id=m.author_id
                  WHERE m.client_id=? AND (m.is_private=0 OR m.author_id=?) ORDER BY m.created_at DESC,m.id DESC''',(cid,uid)).fetchall()]
                appointments=[dict(r) for r in db.execute('''SELECT a.*,u.full_name AS agent_name FROM appointments a JOIN users u ON u.id=a.user_id
                  WHERE a.client_id=? ORDER BY a.starts_at DESC''',(cid,)).fetchall()]
            self.send_json({'client':client,'comments':comments,'appointments':appointments})
            return
        if match and method == 'PATCH':
            cid=int(match.group(1))
            d=self.body_json()
            updates=[]; vals=[]
            if 'full_name' in d: updates.append('full_name=?');vals.append(clean(d['full_name'],'Nombre',150,True))
            fields=self.client_fields(d, include_name=False, partial=True)
            for k,v in fields.items():updates.append(k+'=?');vals.append(v)
            if 'assigned_to' in d:
                if not is_admin: fail(403,'Solo el administrador puede reasignar clientes.')
                with db_open() as db: aid=resolve_assignee(db,d['assigned_to'])
                updates.append('assigned_to=?'); vals.append(aid)
            if not updates: fail(400,'No hay cambios.')
            with db_open() as db:
                get_client(db,cid,user)
                db.execute('UPDATE clients SET '+','.join(updates)+',updated_at=? WHERE id=?',(*vals,utc_now(),cid))
            self.send_json({'message':'Cliente actualizado.'})
            return
        if match and method == 'DELETE':
            if not is_admin: fail(403,'Solo el administrador puede archivar clientes.')
            cid=int(match.group(1))
            with db_open() as db:
                get_client(db,cid,user)
                db.execute('UPDATE clients SET archived=1,updated_at=? WHERE id=?',(utc_now(),cid))
            self.send_json({'message':'Cliente archivado. Sus comentarios y citas se conservan.'})
            return
        match=re.fullmatch(r'/api/clients/(\d+)/comments',path)
        if match and method=='POST':
            cid=int(match.group(1));d=self.body_json()
            body=clean(d.get('body'),'Comentario',3000,True)
            private=1 if d.get('is_private') else 0
            with db_open() as db:
                get_client(db,cid,user)
                db.execute('INSERT INTO comments(client_id,author_id,body,is_private,created_at) VALUES(?,?,?,?,?)',
                           (cid,uid,body,private,utc_now()))
                db.execute('UPDATE clients SET updated_at=? WHERE id=?',(utc_now(),cid))
            self.send_json({'message':'Comentario guardado.'},201)
            return
        match=re.fullmatch(r'/api/clients/(\d+)/appointments',path)
        if match and method=='POST':
            cid=int(match.group(1));d=self.body_json()
            title=clean(d.get('title'),'Asunto',180,True)
            starts=normalize_iso(d.get('starts_at'))
            if datetime.fromisoformat(starts) < datetime.now(timezone.utc)-timedelta(minutes=2):
                fail(400,'Selecciona una fecha futura para la cita.')
            with db_open() as db:
                cl=get_client(db,cid,user)
                requested=d.get('user_id') if is_admin else uid
                owner=resolve_assignee(db,requested) if is_admin and requested not in (None,'') else (cl['assigned_to'] or uid)
                db.execute('INSERT INTO appointments(client_id,user_id,title,starts_at,created_at) VALUES(?,?,?,?,?)',
                           (cid,owner,title,starts,utc_now()))
            self.send_json({'message':'Cita registrada.'},201)
            return
        if path=='/api/appointments' and method=='GET':
            with db_open() as db:
                rows=[dict(r) for r in db.execute('''SELECT a.*,c.full_name AS client_name,c.phone AS client_phone,u.full_name AS agent_name
                FROM appointments a JOIN clients c ON c.id=a.client_id JOIN users u ON u.id=a.user_id
                WHERE c.archived=0''' + ('' if is_admin else ' AND c.assigned_to=?') + ''' ORDER BY CASE WHEN a.status='scheduled' THEN 0 ELSE 1 END,a.starts_at ASC LIMIT 500''',
                [] if is_admin else [uid]).fetchall()]
            self.send_json({'appointments':rows})
            return
        match=re.fullmatch(r'/api/appointments/(\d+)',path)
        if match and method=='PATCH':
            apid=int(match.group(1));d=self.body_json()
            status=d.get('status')
            if status not in APPOINTMENT_STATUSES: fail(400,'Estado de cita inválido.')
            with db_open() as db:
                row=db.execute('SELECT client_id FROM appointments WHERE id=?',(apid,)).fetchone()
                if not row: fail(404,'Cita no encontrada.')
                get_client(db,row['client_id'],user)
                db.execute('UPDATE appointments SET status=? WHERE id=?',(status,apid))
            self.send_json({'message':'Cita actualizada.'})
            return
        if path=='/api/export' and method=='GET':
            if not is_admin:fail(403,'Solo el administrador puede exportar la base.')
            buf=io.StringIO();writer=csv.writer(buf)
            writer.writerow(['id','nombre','telefono','correo','pais','campana','estado','asignado_usuario','creado'])
            def csvsafe(v):
                s=str(v or '')
                return "'"+s if s.lstrip().startswith(('=','+','-','@','\t','\r')) else s
            with db_open() as db:
                for r in db.execute('''SELECT c.*,u.username AS assigned_username FROM clients c
                    LEFT JOIN users u ON u.id=c.assigned_to WHERE c.archived=0 ORDER BY c.id'''):
                    writer.writerow([r['id'],*[csvsafe(r[k]) for k in ('full_name','phone','email','country','campaign','status')],
                        csvsafe(r['assigned_username']),r['created_at']])
            blob=('\ufeff'+buf.getvalue()).encode('utf-8')
            self.send_blob(blob,'text/csv; charset=utf-8',attachment='basscrm_clientes.csv')
            return
        if path=='/api/import' and method=='POST':
            if not is_admin: fail(403,'Solo el administrador puede importar bases de datos.')
            d=self.body_json(maxsize=3*1024*1024)
            csvtext=d.get('csv')
            if not isinstance(csvtext,str) or len(csvtext)>2*1024*1024:fail(400,'Archivo CSV inválido o demasiado grande (máximo 2 MB).')
            try:
                lines=csv.DictReader(io.StringIO(csvtext.lstrip('\ufeff')))
                if not lines.fieldnames:fail(400,'CSV sin encabezados.')
                keys={re.sub(r'[^a-z0-9]','',k.lower().translate(str.maketrans('áéíóúñ','aeioun'))):k for k in lines.fieldnames if k}
                def field(row,*options):
                    for opt in options:
                        if opt in keys:return row.get(keys[opt],'') or ''
                    return ''
                if not any(k in keys for k in ('nombre','fullname','name','cliente')):
                    fail(400,'CSV debe incluir columna nombre.')
                inserted=0;skipped=0
                with db_open() as db:
                    usernames={r['username'].lower():r['id'] for r in db.execute('SELECT id,username FROM users WHERE is_active=1')}
                    seen=set()
                    for i,row in enumerate(lines):
                        if i>=5000: fail(400,'Máximo 5000 clientes por importación.')
                        name=clean(field(row,'nombre','fullname','name','cliente'),'Nombre',150)
                        phone=clean(field(row,'telefono','phone','numero','celular'),'Teléfono',45)
                        em=clean(field(row,'correo','email'),'Correo',150)
                        country=clean(field(row,'pais','country'),'País',100)
                        campaign=clean(field(row,'campana','campaign'),'Campaña',150)
                        status=field(row,'estado','status').strip() or 'Nuevo'
                        assigned=field(row,'asignado','asignadousuario','agent','agente','trabajador').strip().lower()
                        if not name or status not in STATUSES or (em and not email_valid(em)):
                            skipped+=1;continue
                        key=(phone.strip().lower(),em.strip().lower())
                        if (phone or em) and key in seen: skipped+=1;continue
                        seen.add(key)
                        if (phone or em) and db.execute('SELECT 1 FROM clients WHERE archived=0 AND (phone=? AND phone<>\'\' OR email=? AND email<>\'\') LIMIT 1',(phone,em)).fetchone():
                            skipped+=1;continue
                        now=utc_now()
                        db.execute('''INSERT INTO clients(full_name,phone,email,country,campaign,status,assigned_to,created_by,created_at,updated_at)
                                     VALUES(?,?,?,?,?,?,?,?,?,?)''',
                                    (name,phone,em,country,campaign,status,usernames.get(assigned,uid),uid,now,now))
                        inserted+=1
                self.send_json({'inserted':inserted,'skipped':skipped})
            except csv.Error: fail(400,'Error al leer el CSV.')
            return
        if path=='/api/import-xlsx' and method=='POST':
            if not is_admin: fail(403,'Solo el administrador puede importar bases de datos.')
            d=self.body_json(maxsize=14*1024*1024)
            import base64, binascii
            try: blob=base64.b64decode(str(d.get('data','')).split(',')[-1], validate=True)
            except (binascii.Error, ValueError): fail(400,'Archivo inválido.')
            if not blob or len(blob)>10*1024*1024: fail(400,'El Excel debe pesar menos de 10 MB.')
            filename=clean(d.get('filename'),'Archivo',200)
            default_campaign=clean(re.sub(r'\.xlsx$','',filename,flags=re.I),'Campaña',150)
            mapping,rows,headers=detect_xlsx_columns(read_xlsx_rows(blob))
            if not any(k in mapping for k in ('full_name','email','phone')):
                fail(400,'No encontré columnas de nombre, correo o teléfono en el Excel.')
            def cell(row,field):
                i=mapping.get(field)
                return row[i].strip() if i is not None and i<len(row) else ''
            used=set(mapping.values())
            def extras(row):
                # Todo lo que no es nombre/correo/teléfono/país/campaña/estado se guarda en el comentario
                out=[]
                for i,v in enumerate(row):
                    v=v.strip()
                    if i in used or not v: continue
                    label=(headers[i] if headers and i<len(headers) and headers[i] else '')
                    out.append(f'{label}: {v}' if label else v)
                return out
            inserted=dup=0
            with db_open() as db:
                emails={r[0].lower() for r in db.execute("SELECT email FROM clients WHERE archived=0 AND email<>''")}
                phones={r[0] for r in db.execute("SELECT phone FROM clients WHERE archived=0 AND phone<>''")}
                for row in rows:
                    name=cell(row,'full_name')[:150]; em=cell(row,'email')[:150]; phone=cell(row,'phone')[:45]
                    if not name and not em and not phone: continue
                    if em and not email_valid(em): em=''
                    if not name: name=em or phone
                    if (em and em.lower() in emails) or (not em and phone and phone in phones):
                        dup+=1; continue
                    status=cell(row,'status')
                    if status not in STATUSES: status='Nuevo'
                    now=utc_now()
                    cur=db.execute('''INSERT INTO clients(full_name,phone,email,country,campaign,status,assigned_to,created_by,created_at,updated_at)
                                      VALUES(?,?,?,?,?,?,NULL,?,?,?)''',
                                   (name,phone,em,cell(row,'country')[:100],(cell(row,'campaign') or default_campaign)[:150],status,uid,now,now))
                    note=tidy_note('\n'.join(p for p in [cell(row,'note')]+extras(row) if p))
                    if note:
                        db.execute('INSERT INTO comments(client_id,author_id,body,is_private,created_at) VALUES(?,?,?,0,?)',(cur.lastrowid,uid,note,now))
                    if em: emails.add(em.lower())
                    if phone: phones.add(phone)
                    inserted+=1
            labels={'full_name':'nombre','email':'correo','phone':'teléfono','country':'país','campaign':'campaña','status':'estado','note':'descripción'}
            cols=[labels[k] for k in labels if k in mapping]
            n_extra=len({i for r in rows[:200] for i,v in enumerate(r) if v.strip() and i not in used})
            if n_extra: cols.append(f'{n_extra} columna(s) más como comentario')
            self.send_json({'inserted':inserted,'skipped':dup,'columns':cols})
            return
        fail(404,'Endpoint no encontrado.')

    @staticmethod
    def client_fields(d,include_name=False,partial=False):
        specs={'phone':('Teléfono',45),'email':('Correo',150),'country':('País',100),'campaign':('Campaña',150),'status':('Estado',30)}
        out={}
        for k,(label,maxlen) in specs.items():
            if k in d or not partial:
                out[k]=clean(d.get(k,'Nuevo' if k=='status' else ''),label,maxlen)
        if 'email' in out and not email_valid(out['email']):fail(400,'Correo inválido.')
        if 'status' in out and out['status'] not in STATUSES:fail(400,'Estado de cliente inválido.')
        return out


def serve(host='127.0.0.1',port=8000):
    init_database()
    if host not in ('127.0.0.1','localhost','::1'):
        if not COOKIE_SECURE:
            raise RuntimeError('No se permite escucha pública sin BASSCRM_COOKIE_SECURE=1 y HTTPS mediante proxy inverso.')
        with db_open() as db:
            row=db.execute("SELECT must_change_password FROM users WHERE username='david'").fetchone()
            if row and row['must_change_password']:
                raise RuntimeError('Cambia la contraseña inicial de david desde Mi perfil antes de exponer el sistema.')
    httpd=ThreadingHTTPServer((host,port), CRMHandler)
    print(f'BassCRM listo: http://{host}:{httpd.server_address[1]}')
    print('Para cerrar, presiona Ctrl+C. La base se guarda en data/basscrm.sqlite3')
    return httpd


if __name__=='__main__':
    port=int(os.getenv('BASSCRM_PORT') or os.getenv('PORT') or '8000')
    host=os.getenv('BASSCRM_HOST','127.0.0.1')
    with serve(host,port) as server:
        try: server.serve_forever()
        except KeyboardInterrupt:print('\nServidor detenido.')
