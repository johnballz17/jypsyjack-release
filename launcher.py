import os
import sys
import hmac
import hashlib
import json
import time
import copy
import shutil
import socket
import sqlite3
import zipfile
import tempfile
import subprocess
import threading
import webbrowser
import urllib.request
import urllib.error
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# Safely handle std streams when running in windowed mode
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

CURRENT_DB_SCHEMA_VERSION = 4
DEFAULT_APP_VERSION = '1.7.0'
GITHUB_REPO_URL = 'https://github.com/johnballz17/jypsyjack.git'
GITHUB_OWNER = 'johnballz17'
GITHUB_REPO = 'jypsyjack'


def get_base_dir():
    # If frozen with PyInstaller
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        if os.path.exists(os.path.join(exe_dir, 'index.html')):
            return exe_dir
        if hasattr(sys, '_MEIPASS'):
            return sys._MEIPASS
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


def get_exe_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_persistent_data_dir():
    """
    Returns a dedicated local data folder outside the installation directory
    so updates or moving/replacing the .exe never overwrite or lose user data.
    - Custom override via environment variable: JYPSYJACK_DATA_DIR
    - Default on Windows: %LOCALAPPDATA%\\JypsyJacksShack_Data
    - Default on Linux/Ubuntu: ~/.local/share/JypsyJacksShack_Data (or /var/lib/jypsyjack)
    """
    custom_dir = os.environ.get('JYPSYJACK_DATA_DIR')
    if custom_dir:
        os.makedirs(custom_dir, exist_ok=True)
        return custom_dir

    if sys.platform == 'win32':
        local_app_data = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
        if not local_app_data:
            local_app_data = os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
        data_dir = os.path.join(local_app_data, 'JypsyJacksShack_Data')
    else:
        # Linux / Ubuntu / macOS
        xdg_data = os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
        data_dir = os.path.join(xdg_data, 'JypsyJacksShack_Data')

    os.makedirs(data_dir, exist_ok=True)
    return data_dir


BASE_DIR = get_base_dir()
EXE_DIR = get_exe_dir()
DATA_DIR = get_persistent_data_dir()
INSTALLED_APP_DIR = os.path.join(DATA_DIR, 'installed_app_files')


def get_active_serve_dir():
    """
    Returns the directory from which static web assets (index.html, js/, css/) should be served.
    If the user installed a newer version from GitHub into INSTALLED_APP_DIR while running a
    standalone single-file .exe, serve from INSTALLED_APP_DIR so updates apply immediately.
    """
    if os.path.exists(os.path.join(EXE_DIR, 'index.html')):
        return EXE_DIR
    if os.path.exists(os.path.join(INSTALLED_APP_DIR, 'index.html')):
        return INSTALLED_APP_DIR
    return BASE_DIR


def deep_merge_schema(default_schema, existing_data):
    """
    Non-destructively merges a new schema/baseline structure with existing user data.
    - All existing user values, custom keys, arrays, and objects in `existing_data` are preserved.
    - Any new keys or nested structures introduced in `default_schema` that are missing from
      `existing_data` are automatically added so the database remains forward- and backward-compatible.
    - Dynamic user override maps (e.g., renovationsTheme, customLevels, customRooms, uiThemesAndSettings,
      tabOverrides) are treated as authoritative in `existing_data` so intentionally deleted/reset
      colors, themes, or overrides are never resurrected.
    """
    if existing_data is None:
        return copy.deepcopy(default_schema)
    if not isinstance(default_schema, dict) or not isinstance(existing_data, dict):
        return existing_data

    AUTHORITATIVE_USER_DICTS = {
        'renovationsTheme', 'renovationsThemeStorage', '_scopes', 'uiThemesAndSettings',
        'customLevels', 'customRooms', 'tabOverrides', 'conceptOverrides',
        'careerOverrides', 'appraisalOverrides', 'taskChecklists', 'taskMaterials',
        'taskTools', 'taskPriorities', 'taskDonations', 'taskOrder'
    }

    merged = copy.deepcopy(existing_data)
    for key, default_val in default_schema.items():
        if key not in merged or merged[key] is None:
            merged[key] = copy.deepcopy(default_val)
        elif key in AUTHORITATIVE_USER_DICTS:
            # Keep existing_data's dictionary as-is so reset/deleted keys do not come back
            continue
        elif isinstance(default_val, dict) and isinstance(merged[key], dict):
            # Recursively ensure new nested keys in dicts exist without overwriting user keys
            merged[key] = deep_merge_schema(default_val, merged[key])
    return merged


class PersistentDatabaseManager:
    """
    Manages the standalone SQLite3 database (`jypsy_jacks_database.sqlite`) and JSON mirror
    stored in the external `DATA_DIR` (`%LOCALAPPDATA%\\JypsyJacksShack_Data`).
    Guarantees:
    - Separation from installation files so updates never wipe user data.
    - Automatic import/migration from older install-folder saves (`EXE_DIR` / `BASE_DIR`).
    - Automatic schema evolution (adding new tables/columns/fields while preserving all old data).
    - Integrity checks (`PRAGMA integrity_check`) and rolling backups before migrations.
    """

    def __init__(self, data_dir, exe_dir, base_dir):
        self.data_dir = data_dir
        self.exe_dir = exe_dir
        self.base_dir = base_dir
        self.db_path = os.path.join(self.data_dir, 'jypsy_jacks_database.sqlite')
        self.state_json_path = os.path.join(self.data_dir, 'fixer_upper_state.json')
        self.backups_dir = os.path.join(self.data_dir, 'backups')
        os.makedirs(self.backups_dir, exist_ok=True)
        self._lock = threading.Lock()
        self.init_and_migrate()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA foreign_keys=ON;')
        return conn

    def check_integrity(self):
        if not os.path.exists(self.db_path):
            return True
        try:
            with self._connect() as conn:
                cur = conn.execute('PRAGMA integrity_check;')
                row = cur.fetchone()
                return bool(row and row[0] == 'ok')
        except Exception:
            return False

    def _load_bundled_baseline(self):
        baseline_candidates = [
            os.path.join(self.base_dir, 'fixer_upper_state.json'),
            os.path.join(self.exe_dir, 'fixer_upper_state.json')
        ]
        for path in baseline_candidates:
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        return data
                except Exception:
                    pass
        return {
            'saveVersion': 3,
            'dbSchemaVersion': CURRENT_DB_SCHEMA_VERSION,
            'customLevels': {},
            'customRooms': {},
            'customTasks': [],
            'uiThemesAndSettings': {}
        }

    def ensure_tables_and_columns(self, conn):
        conn.execute('''
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at INTEGER
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS app_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                schema_version INTEGER NOT NULL DEFAULT 4,
                save_version INTEGER NOT NULL DEFAULT 3,
                saved_at TEXT,
                updated_at INTEGER,
                full_state_json TEXT NOT NULL
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS settings_and_themes (
                setting_key TEXT PRIMARY KEY,
                setting_value_json TEXT,
                updated_at INTEGER
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS projects_and_tasks (
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                parent_id TEXT,
                sort_order INTEGER DEFAULT 0,
                data_json TEXT NOT NULL,
                is_deleted INTEGER DEFAULT 0,
                updated_at INTEGER,
                PRIMARY KEY (entity_type, entity_id)
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS migration_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_version INTEGER,
                to_version INTEGER,
                migrated_at INTEGER,
                source_path TEXT,
                notes TEXT
            )
        ''')

        # Ensure any new columns added in future schema versions are dynamically altered onto existing tables
        self._ensure_column(conn, 'app_state', 'schema_version', 'INTEGER NOT NULL DEFAULT 4')
        self._ensure_column(conn, 'app_state', 'save_version', 'INTEGER NOT NULL DEFAULT 3')
        self._ensure_column(conn, 'projects_and_tasks', 'parent_id', 'TEXT')
        self._ensure_column(conn, 'projects_and_tasks', 'sort_order', 'INTEGER DEFAULT 0')
        self._ensure_column(conn, 'projects_and_tasks', 'is_deleted', 'INTEGER DEFAULT 0')

    def _ensure_column(self, conn, table_name, col_name, col_def):
        cur = conn.execute(f"PRAGMA table_info({table_name});")
        existing_cols = {row[1] for row in cur.fetchall()}
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def};")

    def init_and_migrate(self):
        with self._lock:
            if os.path.exists(self.db_path) and not self.check_integrity():
                # Back up corrupted DB file and recreate cleanly from JSON mirror/backups
                corrupt_copy = os.path.join(self.backups_dir, f"corrupt_db_{int(time.time())}.sqlite")
                try:
                    shutil.copy2(self.db_path, corrupt_copy)
                    os.remove(self.db_path)
                except Exception:
                    pass

            with self._connect() as conn:
                self.ensure_tables_and_columns(conn)
                now_ms = int(time.time() * 1000)

                # Check current schema version in DB
                cur = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version';")
                row = cur.fetchone()
                db_ver = int(row[0]) if (row and str(row[0]).isdigit()) else 0

                # Check if app_state already has a record in SQLite
                cur_state = conn.execute("SELECT full_state_json, schema_version FROM app_state WHERE id = 1;")
                state_row = cur_state.fetchone()

                baseline = self._load_bundled_baseline()

                if state_row and state_row[0]:
                    try:
                        existing_state = json.loads(state_row[0])
                    except Exception:
                        existing_state = {}
                    # Also check if persistent fixer_upper_state.json is newer than SQLite
                    if os.path.exists(self.state_json_path):
                        try:
                            with open(self.state_json_path, 'r', encoding='utf-8') as f:
                                disk_json = json.load(f)
                            if isinstance(disk_json, dict):
                                existing_state = deep_merge_schema(existing_state, disk_json)
                        except Exception:
                            pass

                    merged_state = self._upgrade_state_structure(existing_state, baseline, conn)
                    if db_ver < CURRENT_DB_SCHEMA_VERSION:
                        # Create pre-migration backup snapshot
                        self._create_backup_file(existing_state, prefix=f"pre_migration_v{db_ver}_to_v{CURRENT_DB_SCHEMA_VERSION}")
                        conn.execute(
                            "INSERT INTO migration_history (from_version, to_version, migrated_at, source_path, notes) VALUES (?, ?, ?, ?, ?)",
                            (db_ver, CURRENT_DB_SCHEMA_VERSION, now_ms, self.db_path, 'Automatic schema upgrade preserving all existing data')
                        )
                    self._save_state_in_conn(conn, merged_state, now_ms)
                else:
                    # First time initializing SQLite DB: look for existing state in DATA_DIR or install folder (EXE_DIR)
                    imported_state = None
                    imported_source = 'bundled_default'
                    candidates = [
                        (self.state_json_path, 'persistent_data_dir'),
                        (os.path.join(self.exe_dir, 'fixer_upper_state.json'), 'exe_install_dir'),
                        (os.path.join(self.base_dir, 'fixer_upper_state.json'), 'bundled_base_dir')
                    ]
                    for c_path, c_label in candidates:
                        if os.path.exists(c_path):
                            try:
                                with open(c_path, 'r', encoding='utf-8') as f:
                                    loaded = json.load(f)
                                if isinstance(loaded, dict) and len(loaded) > 0:
                                    imported_state = loaded
                                    imported_source = f"{c_label}:{c_path}"
                                    break
                            except Exception:
                                pass

                    merged_state = self._upgrade_state_structure(imported_state or {}, baseline, conn)
                    conn.execute(
                        "INSERT INTO migration_history (from_version, to_version, migrated_at, source_path, notes) VALUES (?, ?, ?, ?, ?)",
                        (0, CURRENT_DB_SCHEMA_VERSION, now_ms, imported_source, 'Initial persistent database migration')
                    )
                    self._save_state_in_conn(conn, merged_state, now_ms)

                # Also migrate window_geometry.json from install folder if not yet in DATA_DIR
                pers_geom = os.path.join(self.data_dir, 'window_geometry.json')
                exe_geom = os.path.join(self.exe_dir, 'window_geometry.json')
                if not os.path.exists(pers_geom) and os.path.exists(exe_geom):
                    try:
                        shutil.copy2(exe_geom, pers_geom)
                    except Exception:
                        pass

                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta (key, value, updated_at) VALUES ('schema_version', ?, ?)",
                    (str(CURRENT_DB_SCHEMA_VERSION), now_ms)
                )
                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta (key, value, updated_at) VALUES ('last_exe_dir', ?, ?)",
                    (str(self.exe_dir), now_ms)
                )
                conn.commit()

    def _upgrade_state_structure(self, user_state, baseline_schema, conn=None):
        """
        Ensures any old database state is upgraded to the latest schema structure:
        1. Deep-merges `baseline_schema` defaults into `user_state` without overwriting any user values.
        2. Reconciles any granular rows stored in `settings_and_themes` and `projects_and_tasks`.
        3. Preserves all unknown/custom keys added by the user or future versions.
        """
        merged = deep_merge_schema(baseline_schema, user_state)
        merged['saveVersion'] = max(int(merged.get('saveVersion') or 3), 3)
        merged['dbSchemaVersion'] = CURRENT_DB_SCHEMA_VERSION

        if not isinstance(merged.get('uiThemesAndSettings'), dict):
            merged['uiThemesAndSettings'] = {}
        if isinstance(merged.get('renovationsTheme'), dict):
            merged['uiThemesAndSettings']['renovationsThemeStorage'] = merged['renovationsTheme']
        if not isinstance(merged.get('customLevels'), dict):
            merged['customLevels'] = {}
        if not isinstance(merged.get('customRooms'), dict):
            merged['customRooms'] = {}
        if not isinstance(merged.get('customTasks'), list):
            merged['customTasks'] = []

        # Reconcile granular settings from settings_and_themes table if present
        if conn is not None:
            try:
                cur = conn.execute("SELECT setting_key, setting_value_json FROM settings_and_themes;")
                for s_key, s_val_json in cur.fetchall():
                    if s_key == 'renovationsThemeStorage' and 'renovationsTheme' in merged:
                        continue
                    if s_key and s_val_json is not None and s_key not in merged['uiThemesAndSettings']:
                        try:
                            merged['uiThemesAndSettings'][s_key] = json.loads(s_val_json)
                        except Exception:
                            merged['uiThemesAndSettings'][s_key] = s_val_json
            except Exception:
                pass

            # Reconcile granular levels/rooms/tasks from projects_and_tasks table if missing in JSON
            try:
                cur = conn.execute("SELECT entity_type, entity_id, data_json, is_deleted FROM projects_and_tasks;")
                existing_task_ids = {str(t.get('id')) for t in merged['customTasks'] if isinstance(t, dict) and t.get('id')}
                for e_type, e_id, d_json, is_del in cur.fetchall():
                    if is_del:
                        continue
                    try:
                        obj = json.loads(d_json)
                    except Exception:
                        continue
                    if e_type == 'level' and e_id not in merged['customLevels']:
                        merged['customLevels'][e_id] = obj
                    elif e_type == 'room' and e_id not in merged['customRooms']:
                        merged['customRooms'][e_id] = obj
                    elif e_type == 'task' and e_id not in existing_task_ids and isinstance(obj, dict):
                        merged['customTasks'].append(obj)
                        existing_task_ids.add(e_id)
            except Exception:
                pass

        return merged

    def _save_state_in_conn(self, conn, state_data, now_ms=None):
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        state_data['dbSchemaVersion'] = CURRENT_DB_SCHEMA_VERSION
        state_data['saveVersion'] = max(int(state_data.get('saveVersion') or 3), 3)
        saved_at_str = state_data.get('savedAt') or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

        full_json = json.dumps(state_data, ensure_ascii=False)
        conn.execute('''
            INSERT OR REPLACE INTO app_state (id, schema_version, save_version, saved_at, updated_at, full_state_json)
            VALUES (1, ?, ?, ?, ?, ?)
        ''', (CURRENT_DB_SCHEMA_VERSION, state_data['saveVersion'], saved_at_str, now_ms, full_json))

        # Sync granular settings_and_themes table
        ui_settings = state_data.get('uiThemesAndSettings')
        if isinstance(ui_settings, dict):
            for k, v in ui_settings.items():
                conn.execute('''
                    INSERT OR REPLACE INTO settings_and_themes (setting_key, setting_value_json, updated_at)
                    VALUES (?, ?, ?)
                ''', (str(k), json.dumps(v, ensure_ascii=False), now_ms))

        # Sync granular projects_and_tasks table (levels, rooms, tasks)
        deleted_levels = set(state_data.get('deletedLevelIds') or [])
        custom_levels = state_data.get('customLevels')
        if isinstance(custom_levels, dict):
            for idx, (lvl_id, lvl_obj) in enumerate(custom_levels.items()):
                if isinstance(lvl_obj, dict):
                    is_del = 1 if (lvl_obj.get('isDeleted') or lvl_id in deleted_levels) else 0
                    conn.execute('''
                        INSERT OR REPLACE INTO projects_and_tasks (entity_type, entity_id, parent_id, sort_order, data_json, is_deleted, updated_at)
                        VALUES ('level', ?, NULL, ?, ?, ?, ?)
                    ''', (str(lvl_id), idx, json.dumps(lvl_obj, ensure_ascii=False), is_del, now_ms))

        deleted_rooms = set(state_data.get('deletedRoomKeys') or [])
        custom_rooms = state_data.get('customRooms')
        if isinstance(custom_rooms, dict):
            for idx, (rm_key, rm_obj) in enumerate(custom_rooms.items()):
                if isinstance(rm_obj, dict):
                    is_del = 1 if (rm_obj.get('isDeleted') or rm_key in deleted_rooms) else 0
                    parent_lvl = rm_obj.get('levelId') or rm_obj.get('level') or None
                    conn.execute('''
                        INSERT OR REPLACE INTO projects_and_tasks (entity_type, entity_id, parent_id, sort_order, data_json, is_deleted, updated_at)
                        VALUES ('room', ?, ?, ?, ?, ?, ?)
                    ''', (str(rm_key), str(parent_lvl) if parent_lvl else None, idx, json.dumps(rm_obj, ensure_ascii=False), is_del, now_ms))

        deleted_tasks = set(state_data.get('deletedTaskIds') or [])
        custom_tasks = state_data.get('customTasks')
        if isinstance(custom_tasks, list):
            for idx, t_obj in enumerate(custom_tasks):
                if isinstance(t_obj, dict) and t_obj.get('id'):
                    t_id = str(t_obj['id'])
                    is_del = 1 if (t_obj.get('isDeleted') or t_id in deleted_tasks) else 0
                    parent_rm = t_obj.get('room') or t_obj.get('_taskRoomKey') or None
                    conn.execute('''
                        INSERT OR REPLACE INTO projects_and_tasks (entity_type, entity_id, parent_id, sort_order, data_json, is_deleted, updated_at)
                        VALUES ('task', ?, ?, ?, ?, ?, ?)
                    ''', (t_id, str(parent_rm) if parent_rm else None, idx, json.dumps(t_obj, ensure_ascii=False), is_del, now_ms))

        # Write atomic JSON mirror in persistent DATA_DIR
        tmp_file = self.state_json_path + '.tmp'
        with open(tmp_file, 'w', encoding='utf-8') as f:
            json.dump(state_data, f, indent=2)
        os.replace(tmp_file, self.state_json_path)

    @staticmethod
    def get_central_time(dt=None):
        import datetime
        if dt is None:
            dt = datetime.datetime.now(datetime.timezone.utc)
        elif getattr(dt, 'tzinfo', None) is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        else:
            dt = dt.astimezone(datetime.timezone.utc)
        year = dt.year
        mar1 = datetime.datetime(year, 3, 1, 2, tzinfo=datetime.timezone.utc)
        dst_start = mar1 + datetime.timedelta(days=(6 - mar1.weekday()) % 7 + 7)
        nov1 = datetime.datetime(year, 11, 1, 2, tzinfo=datetime.timezone.utc)
        dst_end = nov1 + datetime.timedelta(days=(6 - nov1.weekday()) % 7)
        if dst_start <= dt < dst_end:
            tz_offset = datetime.timedelta(hours=-5)
            tz_name = 'CDT'
        else:
            tz_offset = datetime.timedelta(hours=-6)
            tz_name = 'CST'
        return dt.astimezone(datetime.timezone(tz_offset, tz_name)), tz_name

    @staticmethod
    def get_save_alphabet_code(num, capitalize=True):
        letters = [
            'alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf',
            'hotel', 'india', 'juliett', 'kilo', 'lima', 'mike', 'november',
            'oscar', 'papa', 'quebec', 'romeo', 'sierra', 'tango', 'uniform',
            'victor', 'whiskey', 'xray', 'yankee', 'zulu'
        ]
        try:
            n = max(1, int(num))
        except Exception:
            n = 1
        letter_idx = (n - 1) % 26
        cycle = (n - 1) // 26
        base_word = letters[letter_idx]
        cycle_words = [
            '', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
            'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen',
            'seventeen', 'eighteen', 'nineteen', 'twenty', 'twentyone', 'twentytwo',
            'twentythree', 'twentyfour', 'twentyfive', 'twentysix', 'twentyseven',
            'twentyeight', 'twentynine', 'thirty'
        ]
        suffix = cycle_words[cycle] if cycle < len(cycle_words) else str(cycle + 1)
        code = base_word + suffix
        return code.capitalize() if capitalize else code

    def _create_backup_file(self, state_data, prefix='state_backup'):
        try:
            os.makedirs(self.backups_dir, exist_ok=True)
            ct, tz_name = self.get_central_time()
            ct_mil = ct.strftime('%H%M')
            ct_date = ct.strftime('%Y%m%d')
            existing_backups = [f for f in os.listdir(self.backups_dir) if f.endswith('.json')]
            code = self.get_save_alphabet_code(len(existing_backups) + 1)
            backup_file = os.path.join(self.backups_dir, f"{prefix}_{code}_{ct_date}_{ct_mil}{tz_name}_{int(time.time())}.json")
            with open(backup_file, 'w', encoding='utf-8') as f:
                json.dump(state_data, f, indent=2)
            all_backups = sorted(
                [os.path.join(self.backups_dir, bf) for bf in os.listdir(self.backups_dir) if bf.endswith('.json')],
                key=lambda p: os.path.getmtime(p),
                reverse=True
            )
            for old_bf in all_backups[50:]:
                try:
                    os.remove(old_bf)
                except Exception:
                    pass
        except Exception:
            pass

    def load_state(self):
        with self._lock:
            baseline = self._load_bundled_baseline()
            try:
                with self._connect() as conn:
                    self.ensure_tables_and_columns(conn)
                    cur = conn.execute("SELECT full_state_json FROM app_state WHERE id = 1;")
                    row = cur.fetchone()
                    if row and row[0]:
                        data = json.loads(row[0])
                        return self._upgrade_state_structure(data, baseline, conn)
            except Exception:
                pass
            if os.path.exists(self.state_json_path):
                try:
                    with open(self.state_json_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    return self._upgrade_state_structure(data, baseline, None)
                except Exception:
                    pass
            return baseline

    def save_state(self, incoming_state):
        if not isinstance(incoming_state, dict):
            return False
        with self._lock:
            now_ms = int(time.time() * 1000)
            baseline = self._load_bundled_baseline()
            with self._connect() as conn:
                self.ensure_tables_and_columns(conn)
                # Merge over current database state so any fields not sent by an older client are never lost
                cur = conn.execute("SELECT full_state_json FROM app_state WHERE id = 1;")
                row = cur.fetchone()
                existing_state = {}
                if row and row[0]:
                    try:
                        existing_state = json.loads(row[0])
                    except Exception:
                        existing_state = {}
                merged = deep_merge_schema(existing_state, incoming_state)
                merged = self._upgrade_state_structure(merged, baseline, conn)
                self._save_state_in_conn(conn, merged, now_ms)
                conn.commit()
            self._create_backup_file(merged, prefix='state_backup')
            return True

    def replace_state(self, authoritative_state, backup_prefix='pre_authority_sync'):
        """
        Replaces the local SQLite database and JSON mirror with an authoritative state
        (either from Web Server Authority or Client Authority), creating a safety backup first.
        """
        if not isinstance(authoritative_state, dict):
            return False
        with self._lock:
            now_ms = int(time.time() * 1000)
            baseline = self._load_bundled_baseline()
            with self._connect() as conn:
                self.ensure_tables_and_columns(conn)
                cur = conn.execute("SELECT full_state_json FROM app_state WHERE id = 1;")
                row = cur.fetchone()
                if row and row[0]:
                    try:
                        prev_state = json.loads(row[0])
                        self._create_backup_file(prev_state, prefix=backup_prefix)
                    except Exception:
                        pass
                # Clear stale granular rows before writing authoritative state
                conn.execute("DELETE FROM projects_and_tasks;")
                upgraded = self._upgrade_state_structure(authoritative_state, baseline, None)
                self._save_state_in_conn(conn, upgraded, now_ms)
                conn.commit()
            self._create_backup_file(upgraded, prefix='state_backup')
            return True

    def save_window_geometry(self, geom_dict):
        geom_file = os.path.join(self.data_dir, 'window_geometry.json')
        try:
            with open(geom_file, 'w', encoding='utf-8') as gf:
                json.dump(geom_dict, gf)
            with self._lock:
                with self._connect() as conn:
                    conn.execute('''
                        INSERT OR REPLACE INTO settings_and_themes (setting_key, setting_value_json, updated_at)
                        VALUES ('native_window_geometry', ?, ?)
                    ''', (json.dumps(geom_dict), int(time.time() * 1000)))
                    conn.commit()
        except Exception:
            pass

    def load_window_geometry(self):
        geom = {'width': 1440, 'height': 900, 'x': None, 'y': None}
        loaded = None
        geom_file = os.path.join(self.data_dir, 'window_geometry.json')
        if os.path.exists(geom_file):
            try:
                with open(geom_file, 'r', encoding='utf-8') as gf:
                    loaded = json.load(gf)
            except Exception:
                loaded = None
        if not loaded:
            try:
                with self._connect() as conn:
                    cur = conn.execute("SELECT setting_value_json FROM settings_and_themes WHERE setting_key = 'native_window_geometry';")
                    row = cur.fetchone()
                    if row and row[0]:
                        loaded = json.loads(row[0])
            except Exception:
                loaded = None
        if isinstance(loaded, dict):
            try:
                w = int(loaded.get('width', 1440))
                h = int(loaded.get('height', 900))
                if 800 <= w <= 7680:
                    geom['width'] = w
                if 600 <= h <= 4320:
                    geom['height'] = h
                if loaded.get('x') is not None and loaded.get('y') is not None:
                    x_val = int(loaded['x'])
                    y_val = int(loaded['y'])
                    if -3000 <= x_val <= 7680 and -100 <= y_val <= 4320:
                        geom['x'] = x_val
                        geom['y'] = y_val
            except Exception:
                pass
        return geom

    def get_diagnostics(self):
        integrity_ok = self.check_integrity()
        backup_files = []
        if os.path.exists(self.backups_dir):
            backup_files = [f for f in os.listdir(self.backups_dir) if f.endswith('.json')]
        migrations = 0
        last_updated = None
        try:
            with self._connect() as conn:
                cur = conn.execute("SELECT COUNT(*) FROM migration_history;")
                r = cur.fetchone()
                if r:
                    migrations = r[0]
                cur2 = conn.execute("SELECT updated_at FROM app_state WHERE id = 1;")
                r2 = cur2.fetchone()
                if r2:
                    last_updated = r2[0]
        except Exception:
            pass
        return {
            'success': True,
            'dataDir': self.data_dir,
            'dbPath': self.db_path,
            'stateJsonPath': self.state_json_path,
            'schemaVersion': CURRENT_DB_SCHEMA_VERSION,
            'integrityOk': integrity_ok,
            'backupCount': len(backup_files),
            'migrationCount': migrations,
            'lastUpdated': last_updated
        }


DB_MANAGER = PersistentDatabaseManager(DATA_DIR, EXE_DIR, BASE_DIR)


def _parse_semver(v_str):
    if not v_str:
        return (0, 0, 0)
    cleaned = str(v_str).strip().lstrip('vV')
    parts = []
    for token in cleaned.replace('-', '.').split('.'):
        digits = ''.join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


class GitHubUpdateManager:
    """
    Searches for the next version on https://github.com/johnballz17/jypsyjack.git
    and installs new versions while keeping the external SQLite database in DATA_DIR untouched.
    """

    def __init__(self, db_manager, data_dir, exe_dir, base_dir, installed_app_dir):
        self.db = db_manager
        self.data_dir = data_dir
        self.exe_dir = exe_dir
        self.base_dir = base_dir
        self.installed_app_dir = installed_app_dir
        self.repo_url = GITHUB_REPO_URL
        self.owner = GITHUB_OWNER
        self.repo = GITHUB_REPO

    def get_local_version_info(self):
        info = {
            'version': DEFAULT_APP_VERSION,
            'commitSha': '',
            'releasedAt': '',
            'repoUrl': self.repo_url
        }
        # Check version.json files in priority order: installed_app_dir -> exe_dir -> base_dir
        for candidate_dir in (self.installed_app_dir, self.exe_dir, self.base_dir):
            v_path = os.path.join(candidate_dir, 'version.json')
            if os.path.exists(v_path):
                try:
                    with open(v_path, 'r', encoding='utf-8') as f:
                        v_data = json.load(f)
                    if isinstance(v_data, dict):
                        if v_data.get('version'):
                            info['version'] = str(v_data['version'])
                        if v_data.get('commitSha'):
                            info['commitSha'] = str(v_data['commitSha'])
                        if v_data.get('releasedAt'):
                            info['releasedAt'] = str(v_data['releasedAt'])
                        break
                except Exception:
                    pass

        # Also check SQLite schema_meta for any installed update version record
        try:
            with self.db._connect() as conn:
                cur = conn.execute("SELECT key, value FROM schema_meta WHERE key IN ('installed_version', 'installed_commit_sha', 'last_github_update_at');")
                meta = {r[0]: r[1] for r in cur.fetchall()}
                if meta.get('installed_version') and _parse_semver(meta['installed_version']) >= _parse_semver(info['version']):
                    info['version'] = meta['installed_version']
                if meta.get('installed_commit_sha'):
                    info['commitSha'] = meta['installed_commit_sha']
                if meta.get('last_github_update_at'):
                    info['lastUpdatedAt'] = meta['last_github_update_at']
        except Exception:
            pass

        # If .git exists in exe_dir, also check local HEAD commit
        git_dir = os.path.join(self.exe_dir, '.git')
        if not info['commitSha'] and os.path.exists(git_dir):
            try:
                out = subprocess.check_output(
                    ['git', 'rev-parse', '--short', 'HEAD'],
                    cwd=self.exe_dir,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                ).decode('utf-8', errors='ignore').strip()
                if out:
                    info['commitSha'] = out
            except Exception:
                pass

        return info

    def _github_get_json(self, url, timeout=8):
        req = urllib.request.Request(
            url,
            headers={
                'User-Agent': 'JypsyJacksShackv3-Updater/3.1',
                'Accept': 'application/vnd.github+json'
            }
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8', errors='replace'))

    def check_for_updates(self):
        local_info = self.get_local_version_info()
        local_ver = local_info.get('version') or DEFAULT_APP_VERSION
        local_sha = (local_info.get('commitSha') or '')[:7].lower()

        remote_version = None
        remote_sha = ''
        remote_branch = 'master'
        release_notes = ''
        published_at = ''
        exe_download_url = None
        zip_download_url = None
        source_type = 'github_repo'
        errors = []

        # 1. Check latest GitHub Release first
        try:
            rel = self._github_get_json(f"https://api.github.com/repos/{self.owner}/{self.repo}/releases/latest")
            if isinstance(rel, dict):
                tag = rel.get('tag_name') or rel.get('name')
                if tag:
                    remote_version = str(tag).lstrip('vV')
                release_notes = rel.get('body') or rel.get('name') or ''
                published_at = rel.get('published_at') or ''
                zip_download_url = rel.get('zipball_url')
                source_type = 'github_release'
                for asset in (rel.get('assets') or []):
                    if isinstance(asset, dict):
                        a_name = str(asset.get('name') or '').lower()
                        dl_url = asset.get('browser_download_url')
                        if dl_url and a_name.endswith('.exe'):
                            exe_download_url = dl_url
                            break
                        elif dl_url and a_name.endswith('.zip') and not zip_download_url:
                            zip_download_url = dl_url
        except urllib.error.HTTPError as he:
            if he.code != 404:
                errors.append(f"Releases API HTTP {he.code}")
        except Exception as e:
            errors.append(str(e))

        # 2. Check repository default branch & latest commit via GitHub API
        try:
            repo_meta = self._github_get_json(f"https://api.github.com/repos/{self.owner}/{self.repo}")
            if isinstance(repo_meta, dict) and repo_meta.get('default_branch'):
                remote_branch = str(repo_meta['default_branch'])
        except Exception:
            pass

        for branch_candidate in ([remote_branch] + [b for b in ('main', 'master') if b != remote_branch]):
            try:
                commit_data = self._github_get_json(
                    f"https://api.github.com/repos/{self.owner}/{self.repo}/commits/{branch_candidate}"
                )
                if isinstance(commit_data, dict) and commit_data.get('sha'):
                    remote_branch = branch_candidate
                    remote_sha = str(commit_data['sha'])[:7].lower()
                    commit_obj = commit_data.get('commit') or {}
                    if not release_notes and commit_obj.get('message'):
                        release_notes = str(commit_obj['message'])
                    author_obj = commit_obj.get('committer') or commit_obj.get('author') or {}
                    if not published_at and author_obj.get('date'):
                        published_at = str(author_obj['date'])
                    if not zip_download_url:
                        zip_download_url = f"https://github.com/{self.owner}/{self.repo}/archive/refs/heads/{remote_branch}.zip"
                    break
            except Exception as e:
                errors.append(str(e))

        # 3. Check remote version.json on raw.githubusercontent.com
        if remote_branch:
            try:
                raw_ver_data = self._github_get_json(
                    f"https://raw.githubusercontent.com/{self.owner}/{self.repo}/{remote_branch}/version.json",
                    timeout=5
                )
                if isinstance(raw_ver_data, dict) and raw_ver_data.get('version'):
                    rv = str(raw_ver_data['version']).lstrip('vV')
                    if not remote_version or _parse_semver(rv) >= _parse_semver(remote_version):
                        remote_version = rv
            except Exception:
                pass

        # 4. Fallback: use `git ls-remote https://github.com/johnballz17/jypsyjack.git` if API had no SHA
        if not remote_sha:
            try:
                out = subprocess.check_output(
                    ['git', 'ls-remote', self.repo_url, 'HEAD'],
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                ).decode('utf-8', errors='ignore').strip()
                if out:
                    first_sha = out.split()[0]
                    if len(first_sha) >= 7:
                        remote_sha = first_sha[:7].lower()
                        if not zip_download_url:
                            zip_download_url = f"https://github.com/{self.owner}/{self.repo}/archive/HEAD.zip"
            except Exception as e:
                errors.append(str(e))

        if not zip_download_url:
            zip_download_url = f"https://github.com/{self.owner}/{self.repo}/archive/refs/heads/{remote_branch}.zip"

        # Determine if a newer version is available on GitHub
        update_available = False
        status_reason = 'Up to date with GitHub'
        if remote_version and _parse_semver(remote_version) > _parse_semver(local_ver):
            update_available = True
            status_reason = f"New version v{remote_version} is available on GitHub!"
        elif remote_sha and local_sha and remote_sha != local_sha:
            update_available = True
            if not remote_version or remote_version == local_ver:
                # Bump patch display or label with commit SHA
                remote_version = f"{local_ver} ({remote_sha})"
            status_reason = f"New GitHub commit ({remote_sha}) is available to install!"
        elif remote_sha and not local_sha:
            update_available = True
            remote_version = remote_version or f"{local_ver} ({remote_sha})"
            status_reason = f"Latest GitHub build ({remote_sha}) ready to install!"
        elif not remote_sha and not remote_version:
            status_reason = "Connected to updater. Ready to pull latest build from GitHub repository."

        display_remote_ver = remote_version or local_ver

        return {
            'success': True,
            'repoUrl': self.repo_url,
            'owner': self.owner,
            'repo': self.repo,
            'branch': remote_branch,
            'currentVersion': local_ver,
            'currentCommitSha': local_sha or 'local',
            'latestVersion': display_remote_ver,
            'latestCommitSha': remote_sha or 'HEAD',
            'updateAvailable': update_available,
            'statusMessage': status_reason,
            'releaseNotes': release_notes or 'Latest updates from https://github.com/johnballz17/jypsyjack.git',
            'publishedAt': published_at,
            'exeDownloadUrl': exe_download_url,
            'zipDownloadUrl': zip_download_url,
            'sourceType': source_type,
            'dataDirProtected': self.data_dir,
            'checkedAt': int(time.time() * 1000)
        }

    def install_update(self, client_state=None):
        """
        Downloads and installs the latest version from https://github.com/johnballz17/jypsyjack.git
        while preserving 100% of the user's SQLite database and settings in DATA_DIR.
        """
        # 1. Save & back up user state to external SQLite database first
        if isinstance(client_state, dict) and len(client_state) > 0:
            self.db.save_state(client_state)
        current_db_state = self.db.load_state()
        self.db._create_backup_file(current_db_state, prefix='pre_github_update_backup')

        check_info = self.check_for_updates()
        target_version = check_info.get('latestVersion') or DEFAULT_APP_VERSION
        target_sha = check_info.get('latestCommitSha') or ''
        exe_url = check_info.get('exeDownloadUrl')
        zip_url = check_info.get('zipDownloadUrl')
        branch = check_info.get('branch') or 'master'

        staging_dir = tempfile.mkdtemp(prefix='jypsyjack_github_update_')
        updated_files_count = 0
        exe_restart_scheduled = False
        install_method = 'github_zipball'

        try:
            # 2. Download repository archive from GitHub (tries branch zipball, main, master, and HEAD)
            zip_candidates = []
            if zip_url:
                zip_candidates.append(zip_url)
            for b_name in (branch, 'main', 'master'):
                u = f"https://github.com/{self.owner}/{self.repo}/archive/refs/heads/{b_name}.zip"
                if u not in zip_candidates:
                    zip_candidates.append(u)
            head_u = f"https://github.com/{self.owner}/{self.repo}/archive/HEAD.zip"
            if head_u not in zip_candidates:
                zip_candidates.append(head_u)

            downloaded_zip = os.path.join(staging_dir, 'repo_update.zip')
            zip_ok = False
            last_dl_err = None

            for candidate_url in zip_candidates:
                try:
                    req = urllib.request.Request(
                        candidate_url,
                        headers={'User-Agent': 'JypsyJacksShackv3-Updater/3.1'}
                    )
                    with urllib.request.urlopen(req, timeout=30) as resp, open(downloaded_zip, 'wb') as out_f:
                        shutil.copyfileobj(resp, out_f)
                    if os.path.exists(downloaded_zip) and os.path.getsize(downloaded_zip) > 200:
                        zip_ok = True
                        break
                except Exception as dl_e:
                    last_dl_err = dl_e

            # Fallback: if git CLI is available, clone/fetch from https://github.com/johnballz17/jypsyjack.git
            extracted_root = os.path.join(staging_dir, 'extracted')
            os.makedirs(extracted_root, exist_ok=True)

            if zip_ok:
                with zipfile.ZipFile(downloaded_zip, 'r') as zf:
                    zf.extractall(extracted_root)
                # GitHub zipballs contain a single top-level folder <repo>-<branch/sha>
                entries = [os.path.join(extracted_root, e) for e in os.listdir(extracted_root)]
                if len(entries) == 1 and os.path.isdir(entries[0]):
                    extracted_root = entries[0]
            else:
                # Try git clone --depth 1 https://github.com/johnballz17/jypsyjack.git
                git_clone_dir = os.path.join(staging_dir, 'git_clone')
                try:
                    subprocess.check_call(
                        ['git', 'clone', '--depth', '1', self.repo_url, git_clone_dir],
                        stderr=subprocess.STDOUT,
                        timeout=45,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                    )
                    extracted_root = git_clone_dir
                    install_method = 'git_clone'
                except Exception:
                    raise RuntimeError(
                        f"Could not download update from {self.repo_url} ({last_dl_err or 'Repository unreachable or empty'})."
                    )

            # 3. Copy updated application files into INSTALLED_APP_DIR (and EXE_DIR if unpacked)
            # Never overwrite user state or database files!
            protected_names = {
                '.git', 'backups', 'webview_storage', 'jypsy_jacks_database.sqlite',
                'window_geometry.json', 'fixer_upper_state.json', '__pycache__', 'build', 'dist'
            }

            os.makedirs(self.installed_app_dir, exist_ok=True)
            target_dirs = [self.installed_app_dir]
            if os.path.exists(os.path.join(self.exe_dir, 'index.html')):
                target_dirs.append(self.exe_dir)

            new_exe_in_repo = None
            for candidate_exe_name in ('JypsyJacksShackv8.exe', 'dist/JypsyJacksShackv8.exe', 'JypsyJacksShackv7.exe', 'dist/JypsyJacksShackv7.exe', 'JypsyJacksShackv6.exe', 'dist/JypsyJacksShackv6.exe', 'JypsyJacksShackv5.exe', 'dist/JypsyJacksShackv5.exe', 'JypsyJacksShackv4.exe', 'dist/JypsyJacksShackv4.exe', 'JypsyJacksShackv3.exe', 'dist/JypsyJacksShackv3.exe'):
                p_exe = os.path.join(extracted_root, candidate_exe_name.replace('/', os.sep))
                if os.path.exists(p_exe) and os.path.getsize(p_exe) > 100000:
                    new_exe_in_repo = p_exe
                    break

            for root, dirs, files in os.walk(extracted_root):
                dirs[:] = [d for d in dirs if d not in protected_names]
                rel_dir = os.path.relpath(root, extracted_root)
                if rel_dir == '.':
                    rel_dir = ''
                for fname in files:
                    if fname in protected_names or fname.endswith('.pyc'):
                        continue
                    src_file = os.path.join(root, fname)
                    for dest_base in target_dirs:
                        dest_dir = os.path.join(dest_base, rel_dir) if rel_dir else dest_base
                        os.makedirs(dest_dir, exist_ok=True)
                        dest_file = os.path.join(dest_dir, fname)
                        # If running frozen .exe, don't directly overwrite the locked running .exe here
                        if getattr(sys, 'frozen', False) and os.path.abspath(dest_file) == os.path.abspath(sys.executable):
                            continue
                        try:
                            shutil.copy2(src_file, dest_file)
                            updated_files_count += 1
                        except Exception:
                            pass

            # 4. If a new .exe asset is on the GitHub Release or inside the repo, download/stage self-replacement
            staged_new_exe = os.path.join(self.data_dir, 'JypsyJacksShackv8_update_new.exe')
            if exe_url:
                try:
                    req = urllib.request.Request(exe_url, headers={'User-Agent': 'JypsyJacksShackv8-Updater/8.0'})
                    with urllib.request.urlopen(req, timeout=60) as resp, open(staged_new_exe, 'wb') as out_f:
                        shutil.copyfileobj(resp, out_f)
                except Exception:
                    staged_new_exe = None
            elif new_exe_in_repo:
                try:
                    shutil.copy2(new_exe_in_repo, staged_new_exe)
                except Exception:
                    staged_new_exe = None
            else:
                staged_new_exe = None

            if staged_new_exe and os.path.exists(staged_new_exe) and os.path.getsize(staged_new_exe) > 100000:
                target_exe_path = sys.executable if getattr(sys, 'frozen', False) else os.path.join(self.exe_dir, 'JypsyJacksShackv8.exe')
                if getattr(sys, 'frozen', False):
                    # Write self-updating batch script to swap .exe and relaunch after exit
                    bat_path = os.path.join(self.data_dir, 'apply_github_exe_update.bat')
                    with open(bat_path, 'w', encoding='utf-8') as bf:
                        bf.write('@echo off\r\n')
                        bf.write('timeout /t 2 /nobreak >nul\r\n')
                        bf.write(f'copy /Y "{staged_new_exe}" "{target_exe_path}" >nul\r\n')
                        bf.write(f'start "" "{target_exe_path}"\r\n')
                        bf.write(f'del "{staged_new_exe}" >nul 2>&1\r\n')
                    subprocess.Popen(
                        ['cmd.exe', '/c', bat_path],
                        creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                        close_fds=True
                    )
                    exe_restart_scheduled = True
                else:
                    try:
                        shutil.copy2(staged_new_exe, target_exe_path)
                        updated_files_count += 1
                    except Exception:
                        pass

            # 5. Update version.json and SQLite metadata
            now_iso = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            now_ms = int(time.time() * 1000)
            new_ver_meta = {
                'version': str(target_version).split()[0],
                'appName': 'JypsyJacksShackv8',
                'repoUrl': self.repo_url,
                'repoOwner': self.owner,
                'repoName': self.repo,
                'commitSha': target_sha or 'latest',
                'releasedAt': now_iso
            }
            for dest_base in target_dirs:
                try:
                    with open(os.path.join(dest_base, 'version.json'), 'w', encoding='utf-8') as vf:
                        json.dump(new_ver_meta, vf, indent=2)
                except Exception:
                    pass

            with self.db._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta (key, value, updated_at) VALUES ('installed_version', ?, ?)",
                    (str(target_version), now_ms)
                )
                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta (key, value, updated_at) VALUES ('installed_commit_sha', ?, ?)",
                    (str(target_sha), now_ms)
                )
                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta (key, value, updated_at) VALUES ('last_github_update_at', ?, ?)",
                    (now_iso, now_ms)
                )
                conn.execute(
                    "INSERT INTO migration_history (from_version, to_version, migrated_at, source_path, notes) VALUES (?, ?, ?, ?, ?)",
                    (CURRENT_DB_SCHEMA_VERSION, CURRENT_DB_SCHEMA_VERSION, now_ms, self.repo_url, f"Installed GitHub update {target_version} ({target_sha}) via {install_method}")
                )
                conn.commit()

            # Ensure database state is re-verified & upgraded against any newly added baseline schema keys
            refreshed_state = self.db.load_state()
            self.db.save_state(refreshed_state)

            return {
                'success': True,
                'installedVersion': target_version,
                'installedCommitSha': target_sha,
                'updatedFilesCount': updated_files_count,
                'exeRestartScheduled': exe_restart_scheduled,
                'dataDir': self.data_dir,
                'dbPath': self.db.db_path,
                'message': f"Successfully installed version {target_version} from GitHub! All database settings & tasks in {self.data_dir} were preserved."
            }
        finally:
            try:
                shutil.rmtree(staging_dir, ignore_errors=True)
            except Exception:
                pass


GITHUB_UPDATER = GitHubUpdateManager(DB_MANAGER, DATA_DIR, EXE_DIR, BASE_DIR, INSTALLED_APP_DIR)


class WebServerSyncManager:
    """
    Manages password-secured synchronization and authority resolution between
    this computer (JypsyJacksShack.exe / local SQLite DB) and the live Cloudflare
    web server across multiple computers.
    """
    DEFAULT_PRIMARY_URL = 'https://gypsyjackprojectsv2.hotdogwatergaming.com'
    DEFAULT_FALLBACK_URL = 'https://jypsyjackprojects.allenewing2013.workers.dev'

    def __init__(self, db_manager):
        self.db = db_manager
        self._lock = threading.Lock()
        self.manual_locked = False

    def _default_config(self):
        try:
            host_label = socket.gethostname() or 'JypsyJacksShack-PC'
        except Exception:
            host_label = 'JypsyJacksShack-PC'
        return {
            'primaryUrl': self.DEFAULT_PRIMARY_URL,
            'fallbackUrl': self.DEFAULT_FALLBACK_URL,
            'loginPassword': '',
            'sharedPassword': '',
            'requireLocalLogin': False,
            'deviceName': host_label,
            'autoConnect': True,
            'lastSyncedAt': 0,
            'lastSyncedServerUrl': '',
            'lastAuthorityUsed': ''
        }

    def get_config(self):
        cfg = self._default_config()
        try:
            with self.db._connect() as conn:
                self.db.ensure_tables_and_columns(conn)
                cur = conn.execute("SELECT setting_value_json FROM settings_and_themes WHERE setting_key = 'web_sync_config';")
                row = cur.fetchone()
                if row and row[0]:
                    saved = json.loads(row[0])
                    if isinstance(saved, dict):
                        for k, v in saved.items():
                            if v is not None:
                                cfg[k] = v
        except Exception:
            pass
        if not cfg.get('primaryUrl'):
            cfg['primaryUrl'] = self.DEFAULT_PRIMARY_URL
        if not cfg.get('fallbackUrl'):
            cfg['fallbackUrl'] = self.DEFAULT_FALLBACK_URL
        cfg['hasLoginPassword'] = bool(str(cfg.get('loginPassword') or '').strip())
        cfg['hasPassword'] = bool(str(cfg.get('sharedPassword') or '').strip())
        return cfg

    def save_config(self, updates):
        if not isinstance(updates, dict):
            return self.get_config()
        with self._lock:
            cfg = self.get_config()
            for key in ('primaryUrl', 'fallbackUrl', 'loginPassword', 'sharedPassword', 'requireLocalLogin', 'deviceName', 'autoConnect', 'lastSyncedAt', 'lastSyncedServerUrl', 'lastAuthorityUsed'):
                if key in updates and updates[key] is not None:
                    if key in ('primaryUrl', 'fallbackUrl', 'loginPassword', 'sharedPassword', 'deviceName'):
                        val = str(updates[key]).strip()
                        if key in ('primaryUrl', 'fallbackUrl'):
                            val = val.rstrip('/')
                        cfg[key] = val
                    elif key in ('autoConnect', 'requireLocalLogin'):
                        cfg[key] = bool(updates[key])
                    else:
                        cfg[key] = updates[key]
            if cfg.get('sharedPassword') and not cfg.get('loginPassword'):
                cfg['loginPassword'] = cfg['sharedPassword']
            elif cfg.get('loginPassword') and not cfg.get('sharedPassword'):
                cfg['sharedPassword'] = cfg['loginPassword']
            if not cfg.get('primaryUrl'):
                cfg['primaryUrl'] = self.DEFAULT_PRIMARY_URL
            if not cfg.get('fallbackUrl'):
                cfg['fallbackUrl'] = self.DEFAULT_FALLBACK_URL
            cfg['hasLoginPassword'] = bool(str(cfg.get('loginPassword') or '').strip())
            cfg['hasPassword'] = bool(str(cfg.get('sharedPassword') or '').strip())

            try:
                with self.db._connect() as conn:
                    self.db.ensure_tables_and_columns(conn)
                    conn.execute('''
                        INSERT OR REPLACE INTO settings_and_themes (setting_key, setting_value_json, updated_at)
                        VALUES ('web_sync_config', ?, ?)
                    ''', (json.dumps(cfg, ensure_ascii=False), int(time.time() * 1000)))
                    conn.commit()
            except Exception:
                pass
            return cfg

    def get_effective_login_password(self):
        cfg = self.get_config()
        return (
            os.environ.get('JYPSY_LOGIN_PASSWORD') or
            cfg.get('loginPassword') or
            os.environ.get('JYPSY_SYNC_PASSWORD') or
            cfg.get('sharedPassword') or
            ''
        ).strip()

    def get_effective_update_password(self):
        cfg = self.get_config()
        return (
            os.environ.get('JYPSY_SYNC_PASSWORD') or
            cfg.get('sharedPassword') or
            cfg.get('loginPassword') or
            ''
        ).strip()

    def compute_auth_token(self, password_str):
        secret = (password_str or '').strip()
        if not secret:
            return ''
        return hmac.new(secret.encode('utf-8'), b'jypsy_jack_private_portal_v5', hashlib.sha256).hexdigest()

    def verify_login_Attempt(self, candidate_password):
        cand = (candidate_password or '').strip()
        if not cand:
            return False
        login_pwd = self.get_effective_login_password()
        update_pwd = self.get_effective_update_password()
        if login_pwd and hmac.compare_digest(cand.encode('utf-8'), login_pwd.encode('utf-8')):
            return True
        if update_pwd and hmac.compare_digest(cand.encode('utf-8'), update_pwd.encode('utf-8')):
            return True
        return False

    def verify_auth_token(self, token):
        tok = (token or '').strip()
        if not tok:
            return False
        login_pwd = self.get_effective_login_password()
        update_pwd = self.get_effective_update_password()
        for pwd in (login_pwd, update_pwd):
            if pwd:
                expected_tok = self.compute_auth_token(pwd)
                if expected_tok and hmac.compare_digest(tok.encode('utf-8'), expected_tok.encode('utf-8')):
                    return True
                if hmac.compare_digest(tok.encode('utf-8'), pwd.encode('utf-8')):
                    return True
        return False

    def _candidate_base_urls(self, override_url=None):
        cfg = self.get_config()
        urls = []
        for u in (override_url, cfg.get('primaryUrl'), cfg.get('fallbackUrl'), self.DEFAULT_PRIMARY_URL, self.DEFAULT_FALLBACK_URL):
            if u:
                clean = str(u).strip().rstrip('/')
                if clean.endswith('/api/fixer-upper/state'):
                    clean = clean[:-len('/api/fixer-upper/state')]
                elif clean.endswith('/api/fixer-upper/save'):
                    clean = clean[:-len('/api/fixer-upper/save')]
                if clean and clean not in urls and not clean.startswith('http://127.0.0.1') and not clean.startswith('http://localhost'):
                    urls.append(clean)
        return urls

    def fetch_remote_state(self, override_url=None):
        cfg = self.get_config()
        candidates = self._candidate_base_urls(override_url)
        errors = []
        login_key = (cfg.get('loginPassword') or cfg.get('sharedPassword') or '').strip()
        admin_key = (cfg.get('sharedPassword') or '').strip()

        for base_url in candidates:
            state_url = f"{base_url}/api/fixer-upper/state?t={int(time.time() * 1000)}"
            try:
                req_headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 JypsyJacksShackv5/5.0',
                    'Accept': 'application/json',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                }
                if login_key:
                    req_headers['x-login-key'] = login_key
                if admin_key:
                    req_headers['x-admin-key'] = admin_key
                req = urllib.request.Request(state_url, headers=req_headers)
                with urllib.request.urlopen(req, timeout=12) as resp:
                    raw = resp.read().decode('utf-8', errors='replace')
                    parsed = json.loads(raw)
                    remote_state = parsed.get('state') if isinstance(parsed, dict) and isinstance(parsed.get('state'), dict) else (parsed if isinstance(parsed, dict) and parsed.get('saveVersion') else None)
                    if isinstance(remote_state, dict):
                        return {
                            'success': True,
                            'connected': True,
                            'serverUrl': base_url,
                            'remoteStorage': parsed.get('storage', 'cloudflare_web') if isinstance(parsed, dict) else 'cloudflare_web',
                            'remoteState': remote_state,
                            'localState': self.db.load_state(),
                            'config': cfg,
                            'checkedAt': int(time.time() * 1000)
                        }
                    else:
                        errors.append(f"{base_url}: Empty or invalid state payload")
            except urllib.error.HTTPError as he:
                errors.append(f"{base_url}: HTTP {he.code}")
            except Exception as e:
                errors.append(f"{base_url}: {str(e)}")

        return {
            'success': False,
            'connected': False,
            'error': ' | '.join(errors) if errors else 'Could not connect to remote web server',
            'localState': self.db.load_state(),
            'config': cfg,
            'checkedAt': int(time.time() * 1000)
        }

    def push_to_remote(self, state_data, password=None, save_label='Client_Authority_Update', override_url=None, authority_mode='client_authority'):
        """
        Strict Server-First -> Client-Second Update Transaction:
        1. Validates shared password is present.
        2. Sends POST /api/fixer-upper/save to the remote Cloudflare web server first.
        3. Only after the remote web server confirms the save succeeded, updates the local client SQLite database.
        """
        cfg = self.get_config()
        pwd = str(password if password is not None else (cfg.get('sharedPassword') or '')).strip()
        if not pwd:
            return {
                'success': False,
                'requiresPassword': True,
                'error': 'Shared sync password is required to establish authority and update the web server.'
            }

        if not isinstance(state_data, dict):
            state_data = self.db.load_state()

        now_ms = int(time.time() * 1000)
        now_iso = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        state_copy = copy.deepcopy(state_data)
        state_copy['savedAt'] = now_ms
        state_copy['savedAtIso'] = now_iso
        state_copy['_saveLabel'] = save_label or 'Client_Authority_Update'
        state_copy['_syncedByDevice'] = cfg.get('deviceName') or 'JypsyJacksShack-PC'
        state_copy['_authorityMode'] = authority_mode

        payload_bytes = json.dumps({
            'adminKey': pwd,
            'authority': authority_mode,
            'deviceName': cfg.get('deviceName') or 'JypsyJacksShack-PC',
            'state': state_copy
        }, ensure_ascii=False).encode('utf-8')

        candidates = self._candidate_base_urls(override_url)
        errors = []
        auth_failed = False

        for base_url in candidates:
            save_url = f"{base_url}/api/fixer-upper/save"
            try:
                req_headers = {
                    'Content-Type': 'application/json',
                    'x-admin-key': pwd,
                    'x-client-app': 'jypsy-jacks-exe',
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 JypsyJacksShackv5/5.0'
                }
                login_pwd = (cfg.get('loginPassword') or pwd).strip()
                if login_pwd:
                    req_headers['x-login-key'] = login_pwd
                req = urllib.request.Request(
                    save_url,
                    data=payload_bytes,
                    method='POST',
                    headers=req_headers
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read().decode('utf-8', errors='replace')
                    res_json = json.loads(raw) if raw else {}
                    if isinstance(res_json, dict) and res_json.get('success') is False:
                        err_msg = str(res_json.get('error') or 'Server rejected save')
                        if 'key' in err_msg.lower() or 'pass' in err_msg.lower() or 'auth' in err_msg.lower() or 'unauth' in err_msg.lower():
                            auth_failed = True
                        errors.append(f"{base_url}: {err_msg}")
                        continue

                    # STEP 1 SUCCEEDED: Web Server accepted and saved the update!
                    # STEP 2: Now update the Local Client SQLite database so Server and Client are 100% matched.
                    self.db.replace_state(state_copy, backup_prefix='pre_client_to_server_sync')
                    updated_cfg = self.save_config({
                        'sharedPassword': pwd,
                        'primaryUrl': override_url.strip().rstrip('/') if override_url else cfg.get('primaryUrl'),
                        'lastSyncedAt': now_ms,
                        'lastSyncedServerUrl': base_url,
                        'lastAuthorityUsed': authority_mode
                    })
                    return {
                        'success': True,
                        'updatedServerFirst': True,
                        'updatedClientSecond': True,
                        'serverUrl': base_url,
                        'savedToKv': res_json.get('savedToKv', True) if isinstance(res_json, dict) else True,
                        'savedToDisk': True,
                        'savedToSqlite': True,
                        'updatedAt': now_ms,
                        'config': updated_cfg,
                        'state': self.db.load_state(),
                        'message': f"Updated Web Server ({base_url}) first, then synchronized Local Client database!"
                    }
            except urllib.error.HTTPError as he:
                err_body = ''
                try:
                    err_body = he.read().decode('utf-8', errors='replace')
                except Exception:
                    pass
                if he.code in (401, 403):
                    auth_failed = True
                    errors.append(f"{base_url}: Invalid shared password (HTTP {he.code})")
                else:
                    errors.append(f"{base_url}: HTTP {he.code} {err_body[:120]}")
            except Exception as e:
                errors.append(f"{base_url}: {str(e)}")

        return {
            'success': False,
            'invalidPassword': auth_failed,
            'error': ' | '.join(errors) if errors else 'Failed to reach remote Cloudflare web server'
        }

    def pull_from_remote(self, remote_state=None, override_url=None):
        """
        Applies Server Authority: pulls the state from the live Cloudflare Web Server
        and updates the local client SQLite database (creating a local backup first).
        """
        used_url = override_url or self.get_config().get('primaryUrl')
        if not isinstance(remote_state, dict) or len(remote_state) == 0:
            fetched = self.fetch_remote_state(override_url=override_url)
            if not fetched.get('success') or not isinstance(fetched.get('remoteState'), dict):
                return {
                    'success': False,
                    'error': fetched.get('error') or 'Could not fetch remote state from web server'
                }
            remote_state = fetched['remoteState']
            used_url = fetched.get('serverUrl') or used_url

        now_ms = int(time.time() * 1000)
        self.db.replace_state(remote_state, backup_prefix='pre_server_to_client_sync')
        updated_cfg = self.save_config({
            'lastSyncedAt': now_ms,
            'lastSyncedServerUrl': used_url,
            'lastAuthorityUsed': 'server_authority'
        })
        new_local_state = self.db.load_state()
        return {
            'success': True,
            'serverUrl': used_url,
            'updatedClientFromServer': True,
            'savedToSqlite': True,
            'updatedAt': now_ms,
            'config': updated_cfg,
            'state': new_local_state,
            'message': f"Updated Local Client from Web Server ({used_url})!"
        }


WEB_SYNC_MANAGER = WebServerSyncManager(DB_MANAGER)


def record_debug_log_entry(entry_dict, client_ip='unknown', user_agent=''):
    try:
        ts = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())
        category = entry_dict.get('category', 'General') if isinstance(entry_dict, dict) else 'General'
        level = entry_dict.get('level', 'INFO') if isinstance(entry_dict, dict) else 'INFO'
        msg = entry_dict.get('message', str(entry_dict)) if isinstance(entry_dict, dict) else str(entry_dict)
        details = entry_dict.get('details', '') if isinstance(entry_dict, dict) else ''
        detail_str = f" | Details: {json.dumps(details, ensure_ascii=False)}" if details else ""
        ua_str = f" [UA: {user_agent[:45]}]" if user_agent else ""
        line = f"[{ts} CT] [{level}] [{category}] [IP: {client_ip}]{ua_str} {msg}{detail_str}\n"

        # 1. Write to DATA_DIR (%LOCALAPPDATA%\JypsyJacksShack_Data\sync_debug_log.txt)
        log_file = os.path.join(DATA_DIR, 'sync_debug_log.txt')
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(line)

        # 2. Write to BASE_DIR for immediate developer visibility
        local_log = os.path.join(BASE_DIR, 'sync_debug_log.txt')
        with open(local_log, 'a', encoding='utf-8') as f:
            f.write(line)
    except Exception:
        pass


class FastDaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            pass
        super().server_bind()


class HouseSimHandler(SimpleHTTPRequestHandler):
    timeout = 30
    PUBLIC_LOGIN_PATHS = (
        '/login',
        '/login.html',
        '/app_icon.ico',
        '/favicon.ico',
        '/jackshousepenicldrawing.jpg',
        '/steampunk109.jpg',
        '/api/auth/login',
        '/api/auth/logout',
        '/api/auth/status',
        '/api/heartbeat',
        '/api/web-sync/config',
        '/api/web-sync/check',
        '/api/fixer-upper/state',
        '/api/debug/log',
        '/api/debug/state-summary'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=get_active_serve_dir(), **kwargs)

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, x-admin-key, x-login-key, x-client-app, Cache-Control, Pragma, Authorization')
        self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def _is_remote_or_tunnel(self):
        host_hdr = (self.headers.get('Host') or '').lower()
        return bool(
            self.headers.get('CF-Connecting-IP') or
            self.headers.get('CF-Ray') or
            self.headers.get('X-Forwarded-For') or
            (host_hdr and not host_hdr.startswith('127.0.0.1') and not host_hdr.startswith('localhost'))
        )

    def _get_cookie_value(self, cookie_name):
        raw_cookie = self.headers.get('Cookie') or ''
        for part in raw_cookie.split(';'):
            part = part.strip()
            if '=' in part:
                k, v = part.split('=', 1)
                if k.strip() == cookie_name:
                    return v.strip()
        return ''

    def _is_login_gate_required(self):
        # Only show the login screen if the user explicitly clicked "Lock Site"; otherwise only require password to Sync & Update
        if WEB_SYNC_MANAGER.manual_locked:
            return True
        return False

    def _normalize_legacy_path(self, raw_path):
        p = raw_path or '/'
        for prefix in ('/fixer-upper/', '/Project Mangement 3/public/', '/Project%20Mangement%203/public/', '/web/live/', '/web/', '/live/'):
            if p.startswith(prefix):
                rest = p[len(prefix):]
                return '/' + (rest if rest else 'index.html')
        if p in ('/fixer-upper', '/web', '/live', '/admin.html'):
            return '/index.html'
        return p

    def _is_authenticated_for_view(self):
        if not self._is_login_gate_required():
            return True
        header_login = (self.headers.get('x-login-key') or '').strip()
        header_admin = (self.headers.get('x-admin-key') or '').strip()
        cookie_tok = self._get_cookie_value('jypsy_auth_token')
        for candidate in (header_login, header_admin, cookie_tok):
            if candidate and (WEB_SYNC_MANAGER.verify_auth_token(candidate) or WEB_SYNC_MANAGER.verify_login_Attempt(candidate)):
                return True
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        norm_path = self._normalize_legacy_path(parsed.path)
        if norm_path != parsed.path:
            self.path = norm_path + (('?' + parsed.query) if parsed.query else '')
        path = norm_path

        if path == '/login':
            self.path = '/login.html'
            return super().do_GET()

        if path == '/api/dms/local-ip':
            import socket as _sock
            lan_ip = '127.0.0.1'
            try:
                s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
                s.connect(('8.8.8.8', 80))
                lan_ip = s.getsockname()[0]
                s.close()
            except Exception:
                pass
            port = self.server.server_port if hasattr(self.server, 'server_port') else 8085
            resp = json.dumps({
                'success': True,
                'ip': lan_ip,
                'port': port,
                'mobileUrl': f'http://{lan_ip}:{port}/mobile-scan.html'
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        if path == '/api/dms/phone-queue':
            q = getattr(self.server, '_dms_phone_queue', None)
            items = list(q) if isinstance(q, list) else []
            if isinstance(q, list):
                q.clear()
            resp = json.dumps({'success': True, 'items': items}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        if path == '/api/auth/status':
            cfg = WEB_SYNC_MANAGER.get_config()
            resp = json.dumps({
                'success': True,
                'authenticated': self._is_authenticated_for_view(),
                'loginRequired': self._is_login_gate_required(),
                'hasLoginPassword': bool(WEB_SYNC_MANAGER.get_effective_login_password()),
                'hasUpdatePassword': bool(WEB_SYNC_MANAGER.get_effective_update_password()),
                'requireLocalLogin': bool(cfg.get('requireLocalLogin')),
                'isRemote': self._is_remote_or_tunnel()
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        # Enforce Private Login Gate on all non-public routes when required
        if path not in self.PUBLIC_LOGIN_PATHS and not self._is_authenticated_for_view():
            if path.startswith('/api/'):
                resp = json.dumps({
                    'success': False,
                    'requiresLogin': True,
                    'error': 'Private portal: Site Login Password required.'
                }).encode('utf-8')
                self.send_response(401)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            else:
                next_target = path if (path and path != '/') else '/index.html'
                self.send_response(302)
                self.send_header('Location', f'/login.html?next={next_target}')
                self.end_headers()
                return

        if path == '/api/fixer-upper/state':
            try:
                data = DB_MANAGER.load_state()
                resp = json.dumps({
                    'success': True,
                    'storage': 'sqlite_persistent_db',
                    'dataDir': DATA_DIR,
                    'dbPath': DB_MANAGER.db_path,
                    'schemaVersion': CURRENT_DB_SCHEMA_VERSION,
                    'state': data
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/fixer-upper/db-info':
            resp = json.dumps(DB_MANAGER.get_diagnostics()).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        elif path == '/api/github-update/check':
            try:
                info = GITHUB_UPDATER.check_for_updates()
                resp = json.dumps(info).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/web-sync/config':
            try:
                cfg = WEB_SYNC_MANAGER.get_config()
                if self._is_remote_or_tunnel():
                    # Never expose raw stored passwords to remote browsers over Cloudflare Tunnel
                    safe_cfg = dict(cfg)
                    safe_cfg['sharedPassword'] = ''
                    safe_cfg['loginPassword'] = ''
                    resp = json.dumps({'success': True, 'config': safe_cfg}).encode('utf-8')
                else:
                    resp = json.dumps({'success': True, 'config': cfg}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/web-sync/check':
            try:
                qs = parse_qs(parsed.query)
                override_url = (qs.get('url') or [''])[0].strip() or None
                result = WEB_SYNC_MANAGER.fetch_remote_state(override_url=override_url)
                resp = json.dumps(result).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/heartbeat':
            resp = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        elif path == '/api/voice-status':
            resp = b'{"active":false}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        elif path == '/api/fixer-upper/backups':
            backups = []
            if os.path.exists(DB_MANAGER.backups_dir):
                for f in sorted(os.listdir(DB_MANAGER.backups_dir), reverse=True):
                    if f.endswith('.json'):
                        backups.append(f)
            resp = json.dumps({
                'backups': backups,
                'dataDir': DATA_DIR,
                'dbPath': DB_MANAGER.db_path
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        elif path == '/api/debug/log':
            try:
                lines = []
                log_file = os.path.join(DATA_DIR, 'sync_debug_log.txt')
                if os.path.exists(log_file):
                    with open(log_file, 'r', encoding='utf-8') as f:
                        lines = [l.strip() for l in f.readlines() if l.strip()][-200:]
                resp = json.dumps({'success': True, 'lines': lines}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/debug/state-summary':
            try:
                data = DB_MANAGER.load_state() or {}
                tasks = data.get('customTasks') or []
                tabs = data.get('customTabs') or []
                tab_overrides = data.get('tabOverrides') or {}
                summary = {
                    'success': True,
                    'saveVersion': data.get('saveVersion'),
                    'savedAt': data.get('savedAt'),
                    'taskCount': len(tasks) if isinstance(tasks, list) else 0,
                    'customTabsCount': len(tabs) if isinstance(tabs, list) else 0,
                    'tabOverrides': tab_overrides,
                    'dbPath': DB_MANAGER.db_path,
                    'isRemote': self._is_remote_or_tunnel(),
                    'serverTime': int(time.time() * 1000)
                }
                resp = json.dumps(summary).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == '/api/dms/phone-upload':
            try:
                import base64 as _b64
                import tempfile as _tf
                from pathlib import Path as _Path
                length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw_body) if raw_body else {}
                filename = str(payload.get('filename') or 'phone_scan.jpg')
                mime_type = str(payload.get('mimeType') or 'image/jpeg')
                data_url = str(payload.get('dataUrl') or '')
                ocr_mode = str(payload.get('mode') or 'auto')
                do_crop = bool(payload.get('autoCrop', True))

                org_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'paperwork_organizer')
                if org_dir not in sys.path:
                    sys.path.insert(0, org_dir)
                import ocr_engine as _ocr_eng

                if do_crop and mime_type.startswith('image/'):
                    crop_res = _ocr_eng.autocrop_document_dataurl(data_url)
                    if crop_res and crop_res.get('dataUrl'):
                        data_url = crop_res['dataUrl']

                b64_part = data_url.split(',', 1)[1] if ',' in data_url else data_url
                file_bytes = _b64.b64decode(b64_part) if b64_part else b''
                ext = _Path(filename).suffix.lower() or '.jpg'
                fd, tmp_file = _tf.mkstemp(suffix=ext, prefix='dms_phone_')
                os.close(fd)
                try:
                    with open(tmp_file, 'wb') as f:
                        f.write(file_bytes)
                    meta = _ocr_eng.analyze_paper_file(_Path(tmp_file), mode=ocr_mode)
                finally:
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass

                queued_item = {
                    'filename': filename,
                    'mimeType': mime_type,
                    'dataUrl': data_url,
                    'company': meta.get('company', ''),
                    'header': meta.get('header', ''),
                    'title': meta.get('title', ''),
                    'date': meta.get('date', ''),
                    'amount': meta.get('amount', ''),
                    'due_date': meta.get('due_date', ''),
                    'ocr_text': meta.get('ocr_text', ''),
                    'mode': ocr_mode,
                }
                if not hasattr(self.server, '_dms_phone_queue'):
                    self.server._dms_phone_queue = []
                self.server._dms_phone_queue.append(queued_item)

                resp = json.dumps({
                    'success': True,
                    'company': queued_item['company'],
                    'header': queued_item['header'],
                    'title': queued_item['title'],
                    'date': queued_item['date'],
                    'amount': queued_item['amount'],
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        if path == '/api/dms/autocrop':
            try:
                length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw_body) if raw_body else {}
                data_url = str(payload.get('dataUrl') or '')
                org_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'paperwork_organizer')
                if org_dir not in sys.path:
                    sys.path.insert(0, org_dir)
                import ocr_engine as _ocr_eng

                res = _ocr_eng.autocrop_document_dataurl(data_url)
                resp = json.dumps(res).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        if path == '/api/dms/make-pdf':
            try:
                length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw_body) if raw_body else {}
                pages = payload.get('pages') if isinstance(payload.get('pages'), list) else []
                org_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'paperwork_organizer')
                if org_dir not in sys.path:
                    sys.path.insert(0, org_dir)
                import ocr_engine as _ocr_eng

                res = _ocr_eng.build_multipage_pdf_dataurl(pages)
                resp = json.dumps(res).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        if path == '/api/dms/proofread':
            try:
                length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw_body) if raw_body else {}
                text_in = str(payload.get('text') or '')
                gemini_api_key = str(payload.get('geminiApiKey') or '').strip()

                org_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'paperwork_organizer')
                if org_dir not in sys.path:
                    sys.path.insert(0, org_dir)
                import ocr_engine as _ocr_eng

                cleaned = _ocr_eng.proofread_ocr_text(text_in, api_key=gemini_api_key)
                resp = json.dumps({'success': True, 'text': cleaned}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        if path == '/api/dms/ocr':
            try:
                import base64 as _b64
                import tempfile as _tf
                from pathlib import Path as _Path
                length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw_body) if raw_body else {}
                filename = str(payload.get('filename') or 'paper.jpg')
                ocr_mode = str(payload.get('mode') or 'auto')
                gemini_api_key = str(payload.get('geminiApiKey') or '').strip()
                data_url = str(payload.get('dataUrl') or '')
                if ',' in data_url:
                    data_url = data_url.split(',', 1)[1]
                file_bytes = _b64.b64decode(data_url) if data_url else b''
                if not file_bytes:
                    raise ValueError('No file data provided')

                org_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'paperwork_organizer')
                if org_dir not in sys.path:
                    sys.path.insert(0, org_dir)
                import ocr_engine as _ocr_eng

                ext = _Path(filename).suffix.lower() or '.jpg'
                fd, tmp_file = _tf.mkstemp(suffix=ext, prefix='dms_web_')
                os.close(fd)
                try:
                    with open(tmp_file, 'wb') as f:
                        f.write(file_bytes)
                    meta = _ocr_eng.analyze_paper_file(_Path(tmp_file), mode=ocr_mode, api_key=gemini_api_key)
                finally:
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass

                resp = json.dumps({
                    'success': True,
                    'company': meta.get('company', ''),
                    'header': meta.get('header', ''),
                    'title': meta.get('title', ''),
                    'date': meta.get('date', ''),
                    'date_source': meta.get('date_source', 'OCR'),
                    'amount': meta.get('amount', ''),
                    'due_date': meta.get('due_date', ''),
                    'ocr_text': meta.get('ocr_text', ''),
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        if path == '/api/auth/login':
            try:
                length = int(self.headers.get('Content-Length', 0))
                payload = json.loads(self.rfile.read(length).decode('utf-8')) if length > 0 else {}
                submitted_pwd = (payload.get('password') or '').strip() if isinstance(payload, dict) else ''
                remember = bool(payload.get('remember', True)) if isinstance(payload, dict) else True

                effective_login_pwd = WEB_SYNC_MANAGER.get_effective_login_password()
                if not effective_login_pwd:
                    if self._is_remote_or_tunnel():
                        resp = json.dumps({
                            'success': False,
                            'error': '🔒 Private Site Locked: Open 🔄 SYNC & COMPARE on the Host PC and save your Site Login Password first.'
                        }).encode('utf-8')
                        self.send_response(403)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(resp)))
                        self.end_headers()
                        self.wfile.write(resp)
                        return
                    # Localhost with no password configured yet; allow entry and unlock
                    WEB_SYNC_MANAGER.manual_locked = False
                    resp = json.dumps({'success': True, 'token': 'open'}).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return

                if not WEB_SYNC_MANAGER.verify_login_Attempt(submitted_pwd):
                    resp = json.dumps({
                        'success': False,
                        'error': '❌ Invalid Site Login Password. Access denied.'
                    }).encode('utf-8')
                    self.send_response(401)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return

                WEB_SYNC_MANAGER.manual_locked = False
                token = WEB_SYNC_MANAGER.compute_auth_token(submitted_pwd)
                max_age = '; Max-Age=2592000' if remember else ''
                resp = json.dumps({
                    'success': True,
                    'token': token
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Set-Cookie', f'jypsy_auth_token={token}; Path=/; HttpOnly; SameSite=Lax{max_age}')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/auth/logout':
            WEB_SYNC_MANAGER.manual_locked = True
            resp = json.dumps({'success': True, 'locked': True}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Set-Cookie', 'jypsy_auth_token=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        elif path in ('/api/fixer-upper/save', '/api/fixer-upper/emergency-backup'):
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length)
                payload = json.loads(body.decode('utf-8'))
                state_data = payload.get('state', payload) if isinstance(payload, dict) else payload

                # Determine if this request arrived through a Cloudflare Tunnel or external domain
                host_hdr = (self.headers.get('Host') or '').lower()
                is_cloudflare_or_remote = bool(
                    self.headers.get('CF-Connecting-IP') or
                    self.headers.get('CF-Ray') or
                    self.headers.get('X-Forwarded-For') or
                    (host_hdr and not host_hdr.startswith('127.0.0.1') and not host_hdr.startswith('localhost'))
                )
                incoming_key = (
                    self.headers.get('x-admin-key') or
                    (payload.get('adminKey') if isinstance(payload, dict) else '') or
                    (payload.get('password') if isinstance(payload, dict) else '') or
                    ''
                ).strip()

                # Server-side shared password stored outside GitHub repo (in %LOCALAPPDATA%\JypsyJacksShack_Data or env var)
                expected_pwd = WEB_SYNC_MANAGER.get_effective_update_password()

                if is_cloudflare_or_remote or incoming_key:
                    if not expected_pwd:
                        resp = json.dumps({
                            'success': False,
                            'error': 'Server sync password not yet configured on host PC. Open Sync & Compare on the host PC and save your Password first.'
                        }).encode('utf-8')
                        self.send_response(403)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(resp)))
                        self.end_headers()
                        self.wfile.write(resp)
                        return
                    cookie_tok = self._get_cookie_value('jypsy_auth_token')
                    is_valid_pwd = (
                        (incoming_key and WEB_SYNC_MANAGER.verify_login_Attempt(incoming_key)) or
                        (cookie_tok and WEB_SYNC_MANAGER.verify_auth_token(cookie_tok))
                    )
                    if not is_valid_pwd:
                        resp = json.dumps({
                            'success': False,
                            'invalidPassword': True,
                            'error': 'Unauthorized: Invalid Sync & Update Password.'
                        }).encode('utf-8')
                        self.send_response(401)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(resp)))
                        self.end_headers()
                        self.wfile.write(resp)
                        return

                authority_mode = payload.get('authority', '') if isinstance(payload, dict) else ''
                if authority_mode == 'client_authority':
                    DB_MANAGER.replace_state(state_data, backup_prefix='pre_remote_client_authority')
                else:
                    DB_MANAGER.save_state(state_data)

                # Record successful server save in server debug log
                ts_saved = int(time.time() * 1000)
                client_ip_addr = self.headers.get('CF-Connecting-IP') or self.headers.get('X-Forwarded-For') or self.client_address[0]
                record_debug_log_entry({
                    'level': 'SYNC',
                    'category': 'ServerDB',
                    'message': f"Server ingested state successfully. Authority: '{authority_mode or 'normal'}'. Tasks: {len(state_data.get('customTasks') or [])}, Tabs: {len(state_data.get('customTabs') or [])}",
                    'details': {'savedAt': state_data.get('savedAt'), 'saveVersion': state_data.get('saveVersion'), 'saveLabel': state_data.get('_saveLabel')}
                }, client_ip=client_ip_addr, user_agent=self.headers.get('User-Agent') or '')

                resp = json.dumps({
                    'success': True,
                    'savedToKv': True,
                    'savedToDisk': True,
                    'savedToSqlite': True,
                    'dataDir': DATA_DIR,
                    'dbPath': DB_MANAGER.db_path,
                    'schemaVersion': CURRENT_DB_SCHEMA_VERSION,
                    'updatedAt': ts_saved
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                client_ip_addr = self.headers.get('CF-Connecting-IP') or self.headers.get('X-Forwarded-For') or self.client_address[0]
                record_debug_log_entry({
                    'level': 'ERROR',
                    'category': 'ServerSaveFail',
                    'message': f"Failed saving state: {str(e)}"
                }, client_ip=client_ip_addr)
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/debug/log':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length) if length > 0 else b'{}'
                payload = json.loads(body.decode('utf-8'))
                client_ip_addr = self.headers.get('CF-Connecting-IP') or self.headers.get('X-Forwarded-For') or self.client_address[0]
                user_agent = self.headers.get('User-Agent') or ''
                entry = payload.get('entry', payload)
                record_debug_log_entry(entry, client_ip=client_ip_addr, user_agent=user_agent)
                resp = json.dumps({'success': True, 'recorded': True}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/fixer-upper/open-data-folder':
            try:
                if hasattr(os, 'startfile'):
                    os.startfile(DATA_DIR)
                elif shutil.which('xdg-open'):
                    subprocess.Popen(['xdg-open', DATA_DIR], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                resp = json.dumps({'success': True, 'dataDir': DATA_DIR}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/github-update/install':
            try:
                length = int(self.headers.get('Content-Length', 0))
                client_state = None
                if length > 0:
                    body = self.rfile.read(length)
                    payload = json.loads(body.decode('utf-8'))
                    if isinstance(payload, dict):
                        client_state = payload.get('state')
                result = GITHUB_UPDATER.install_update(client_state=client_state)
                resp = json.dumps(result).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                if result.get('exeRestartScheduled'):
                    threading.Timer(1.2, lambda: os._exit(0)).start()
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/web-sync/config':
            try:
                if self._is_remote_or_tunnel():
                    resp = json.dumps({
                        'success': False,
                        'error': 'Server password settings can only be changed directly on the local host PC.'
                    }).encode('utf-8')
                    self.send_response(403)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return
                length = int(self.headers.get('Content-Length', 0))
                payload = json.loads(self.rfile.read(length).decode('utf-8')) if length > 0 else {}
                cfg = WEB_SYNC_MANAGER.save_config(payload if isinstance(payload, dict) else {})
                eff_pwd = WEB_SYNC_MANAGER.get_effective_login_password()
                resp = json.dumps({'success': True, 'config': cfg}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                if eff_pwd:
                    token = WEB_SYNC_MANAGER.compute_auth_token(eff_pwd)
                    self.send_header('Set-Cookie', f'jypsy_auth_token={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/web-sync/push':
            try:
                length = int(self.headers.get('Content-Length', 0))
                payload = json.loads(self.rfile.read(length).decode('utf-8')) if length > 0 else {}
                state_data = payload.get('state') if isinstance(payload, dict) else None
                password = payload.get('password') or payload.get('adminKey') if isinstance(payload, dict) else None
                save_label = payload.get('saveLabel', 'Client_Authority_Update') if isinstance(payload, dict) else 'Client_Authority_Update'
                override_url = payload.get('serverUrl') if isinstance(payload, dict) else None
                authority_mode = payload.get('authority', 'client_authority') if isinstance(payload, dict) else 'client_authority'

                result = WEB_SYNC_MANAGER.push_to_remote(
                    state_data=state_data,
                    password=password,
                    save_label=save_label,
                    override_url=override_url,
                    authority_mode=authority_mode
                )
                resp = json.dumps(result).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path == '/api/web-sync/pull':
            try:
                length = int(self.headers.get('Content-Length', 0))
                payload = json.loads(self.rfile.read(length).decode('utf-8')) if length > 0 else {}
                remote_state = payload.get('remoteState') or payload.get('state') if isinstance(payload, dict) else None
                override_url = payload.get('serverUrl') if isinstance(payload, dict) else None

                result = WEB_SYNC_MANAGER.pull_from_remote(
                    remote_state=remote_state,
                    override_url=override_url
                )
                resp = json.dumps(result).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            except Exception as e:
                resp = json.dumps({'success': False, 'error': str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

        elif path in ('/api/report-error', '/api/voice-status'):
            resp = b'{"success":true}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        self.send_response(404)
        self.end_headers()


def is_port_in_use(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            return s.connect_ex(('127.0.0.1', port)) == 0
    except Exception:
        return False


def get_available_port(preferred_port=8085):
    for port in (preferred_port, 8086, 8087, 8088, 0):
        if port != 0 and is_port_in_use(port):
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', port))
                return s.getsockname()[1]
        except OSError:
            continue
    return 8085


def main():
    args = [a.lower() for a in sys.argv[1:]]
    server_only = ('--server' in args or '--headless' in args)
    requested_port = None
    for i, a in enumerate(args):
        if a in ('--port', '-p') and i + 1 < len(args):
            try:
                requested_port = int(args[i + 1])
            except ValueError:
                pass

    if server_only:
        listen_port = requested_port or 3000
        server = FastDaemonHTTPServer(('0.0.0.0', listen_port), HouseSimHandler)
        print("============================================================")
        print("  JYPSY JACK'S SHACK v8 // HOUSE SIMULATOR LIVE WEB SERVER")
        print("============================================================")
        print(f"  Serving Directory : {get_active_serve_dir()}")
        print(f"  SQLite Database   : {DB_MANAGER.db_path}")
        print(f"  Local URL         : http://localhost:{listen_port}/index.html")
        print(f"  Private Login URL : http://localhost:{listen_port}/login.html")
        print("  Cloudflare Domain : https://gypsyjackprojectsv2.hotdogwatergaming.com")
        print("============================================================")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            try:
                server.server_close()
            except Exception:
                pass
        return

    port = get_available_port(requested_port or 8085)
    server = FastDaemonHTTPServer(('127.0.0.1', port), HouseSimHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    # Also listen on port 3000 for Cloudflare Tunnel (pm3-tunnel) only if port 3000 is not already in use
    tunnel_server = None
    if port != 3000 and not is_port_in_use(3000):
        try:
            tunnel_server = FastDaemonHTTPServer(('0.0.0.0', 3000), HouseSimHandler)
            threading.Thread(target=tunnel_server.serve_forever, daemon=True).start()
        except OSError:
            pass

    url = f"http://127.0.0.1:{port}/index.html"

    try:
        import webview
        # Store WebView2 profile in the external persistent DATA_DIR so updates never clear localStorage/IndexedDB
        storage_dir = os.path.join(DATA_DIR, 'webview_storage')
        old_exe_storage = os.path.join(EXE_DIR, 'webview_storage')
        if not os.path.exists(storage_dir) and os.path.exists(old_exe_storage):
            try:
                shutil.copytree(old_exe_storage, storage_dir)
            except Exception:
                pass
        os.makedirs(storage_dir, exist_ok=True)

        win_geom = DB_MANAGER.load_window_geometry()

        win = webview.create_window(
            title="Jypsy Jack's Shack v8 - House Simulator",
            url=url,
            width=win_geom['width'],
            height=win_geom['height'],
            x=win_geom['x'],
            y=win_geom['y'],
            min_size=(1024, 680),
            resizable=True
        )

        def on_moved(x, y):
            try:
                ix, iy = int(x), int(y)
                if ix > -10000 and iy > -10000:
                    win_geom['x'] = ix
                    win_geom['y'] = iy
                    DB_MANAGER.save_window_geometry(win_geom)
            except Exception:
                pass

        def on_resized(width, height):
            try:
                iw, ih = int(width), int(height)
                if iw >= 640 and ih >= 480:
                    win_geom['width'] = iw
                    win_geom['height'] = ih
                    DB_MANAGER.save_window_geometry(win_geom)
            except Exception:
                pass

        try:
            win.events.moved += on_moved
            win.events.resized += on_resized
        except Exception:
            pass

        icon_path = os.path.join(BASE_DIR, 'app_icon.ico')
        start_kwargs = {
            'private_mode': False,
            'storage_path': storage_dir
        }
        if os.path.exists(icon_path):
            start_kwargs['icon'] = icon_path
        webview.start(**start_kwargs)
    except Exception:
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        os._exit(0)


if __name__ == '__main__':
    main()
