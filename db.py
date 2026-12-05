from datetime import datetime
import sqlite3
from werkzeug.security import generate_password_hash
from config import Config

try:
    import pymysql
    from pymysql.cursors import DictCursor
except ImportError:
    pymysql = None
    DictCursor = None


def resolve_backend():
    """Choose mysql in production/Docker or sqlite for local dev when PyMySQL is absent."""
    if Config.DB_BACKEND in ("mysql", "sqlite"):
        return Config.DB_BACKEND
    if pymysql is not None:
        return "mysql"
    return "sqlite"


class IntegrityConflictError(Exception):
    """Unified uniqueness/foreign-key violation across MySQL and SQLite."""


class _SQLiteCursorWrapper:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._cursor.close()

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    def execute(self, query, params=None):
        sqlite_query = query.replace("%s", "?")
        try:
            if params is None:
                return self._cursor.execute(sqlite_query)
            return self._cursor.execute(sqlite_query, params)
        except sqlite3.IntegrityError as exc:
            raise IntegrityConflictError(str(exc)) from exc

    def fetchone(self):
        row = self._cursor.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self._cursor.fetchall()]


class _SQLiteConnectionWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return _SQLiteCursorWrapper(self._conn.cursor())

    def close(self):
        self._conn.close()


class _MySQLCursorWrapper:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._cursor.close()

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    def execute(self, query, params=None):
        try:
            if params is None:
                return self._cursor.execute(query)
            return self._cursor.execute(query, params)
        except pymysql.err.IntegrityError as exc:
            raise IntegrityConflictError(str(exc)) from exc

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()


class _MySQLConnectionWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return _MySQLCursorWrapper(self._conn.cursor())

    def close(self):
        self._conn.close()


def get_connection():
    backend = resolve_backend()
    if backend == "sqlite":
        conn = sqlite3.connect(Config.SQLITE_PATH, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return _SQLiteConnectionWrapper(conn)

    if pymysql is None:
        raise RuntimeError("PyMySQL belum terpasang untuk backend MySQL.")

    conn = pymysql.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
    )
    return _MySQLConnectionWrapper(conn)


def _ensure_mysql_column(cur, table_name, column_name, ddl_definition):
    cur.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (Config.MYSQL_DATABASE, table_name, column_name),
    )
    if cur.fetchone()["cnt"] == 0:
        cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {ddl_definition}")


def _ensure_sqlite_column(cur, table_name, column_name, ddl_definition):
    cur.execute(f"PRAGMA table_info({table_name})")
    existing = {row["name"] for row in cur.fetchall()}
    if column_name not in existing:
        cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {ddl_definition}")


def _seed_defaults(cur, backend):
    cur.execute("SELECT id FROM pengurus WHERE username = %s", (Config.ADMIN_USERNAME,))
    if not cur.fetchone():
        insert_sql = (
            "INSERT OR IGNORE INTO pengurus "
            "(username, password_hash, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            if backend == "sqlite"
            else "INSERT IGNORE INTO pengurus "
            "(username, password_hash, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        )
        cur.execute(
            insert_sql,
            (
                Config.ADMIN_USERNAME,
                generate_password_hash(Config.ADMIN_PASSWORD),
                "Administrator OSIS",
                "Pengelola Portal",
                "Pengurus Inti",
                "",
                "Akun pengelola utama sistem informasi OSIS.",
                0,
                0,
            ),
        )

    cur.execute("SELECT COUNT(*) AS total FROM kegiatan")
    if cur.fetchone()["total"] == 0:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            """
            INSERT INTO kegiatan (judul, deskripsi, kategori, lokasi, tanggal_mulai, kode_presensi, status_presensi)
            VALUES (%s, %s, %s, %s, %s, %s, 'buka')
            """,
            (
                "Rapat Koordinasi Persiapan Classmeeting",
                "Pembahasan jadwal lomba, panitia lapangan, dan perlengkapan antar kelas.",
                "Rapat",
                "Ruang OSIS / Aula SMK",
                now_str,
                "OSIS26",
            ),
        )


def _init_sqlite():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pengurus (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    nama_lengkap TEXT NOT NULL,
                    jabatan TEXT DEFAULT 'Pengurus OSIS',
                    divisi TEXT DEFAULT 'Pengurus Inti',
                    kelas TEXT DEFAULT '',
                    bio TEXT DEFAULT '',
                    tampil_publik INTEGER NOT NULL DEFAULT 0,
                    urutan INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            _ensure_sqlite_column(cur, "pengurus", "divisi", "TEXT DEFAULT 'Pengurus Inti'")
            _ensure_sqlite_column(cur, "pengurus", "kelas", "TEXT DEFAULT ''")
            _ensure_sqlite_column(cur, "pengurus", "bio", "TEXT DEFAULT ''")
            _ensure_sqlite_column(cur, "pengurus", "tampil_publik", "INTEGER NOT NULL DEFAULT 0")
            _ensure_sqlite_column(cur, "pengurus", "urutan", "INTEGER NOT NULL DEFAULT 0")
            _ensure_sqlite_column(cur, "pengurus", "created_at", "TEXT DEFAULT CURRENT_TIMESTAMP")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS kegiatan (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    judul TEXT NOT NULL,
                    deskripsi TEXT DEFAULT '',
                    kategori TEXT NOT NULL DEFAULT 'Rapat',
                    lokasi TEXT NOT NULL,
                    tanggal_mulai TEXT NOT NULL,
                    kode_presensi TEXT NOT NULL,
                    status_presensi TEXT NOT NULL DEFAULT 'buka',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            _ensure_sqlite_column(cur, "kegiatan", "kategori", "TEXT NOT NULL DEFAULT 'Rapat'")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS presensi (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kegiatan_id INTEGER NOT NULL,
                    nis TEXT NOT NULL,
                    nama_lengkap TEXT NOT NULL,
                    kelas TEXT NOT NULL,
                    status_kehadiran TEXT NOT NULL DEFAULT 'Hadir',
                    catatan TEXT DEFAULT '',
                    waktu_presensi TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (kegiatan_id, nis),
                    FOREIGN KEY (kegiatan_id) REFERENCES kegiatan(id) ON DELETE CASCADE
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS pengumuman (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    judul TEXT NOT NULL,
                    isi TEXT NOT NULL,
                    kategori TEXT NOT NULL DEFAULT 'Info',
                    disematkan INTEGER NOT NULL DEFAULT 0,
                    status_publikasi TEXT NOT NULL DEFAULT 'terbit',
                    penulis_nama TEXT NOT NULL DEFAULT 'Pengurus OSIS',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

            _seed_defaults(cur, "sqlite")
    finally:
        conn.close()


def _init_mysql():
    conn = get_connection()
    lock_acquired = False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT GET_LOCK('portal_osis_init_db', 10) AS acquired")
            lock_row = cur.fetchone()
            lock_acquired = bool(lock_row and lock_row["acquired"] == 1)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS pengurus (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    username VARCHAR(50) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    nama_lengkap VARCHAR(100) NOT NULL,
                    jabatan VARCHAR(100) DEFAULT 'Pengurus OSIS',
                    divisi VARCHAR(80) DEFAULT 'Pengurus Inti',
                    kelas VARCHAR(30) DEFAULT '',
                    bio TEXT,
                    tampil_publik TINYINT(1) NOT NULL DEFAULT 0,
                    urutan INT NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            _ensure_mysql_column(cur, "pengurus", "divisi", "VARCHAR(80) DEFAULT 'Pengurus Inti'")
            _ensure_mysql_column(cur, "pengurus", "kelas", "VARCHAR(30) DEFAULT ''")
            _ensure_mysql_column(cur, "pengurus", "bio", "TEXT")
            _ensure_mysql_column(cur, "pengurus", "tampil_publik", "TINYINT(1) NOT NULL DEFAULT 0")
            _ensure_mysql_column(cur, "pengurus", "urutan", "INT NOT NULL DEFAULT 0")
            _ensure_mysql_column(cur, "pengurus", "created_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS kegiatan (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    judul VARCHAR(150) NOT NULL,
                    deskripsi TEXT,
                    kategori VARCHAR(50) NOT NULL DEFAULT 'Rapat',
                    lokasi VARCHAR(150) NOT NULL,
                    tanggal_mulai DATETIME NOT NULL,
                    kode_presensi VARCHAR(20) NOT NULL,
                    status_presensi ENUM('buka', 'tutup') DEFAULT 'buka',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            _ensure_mysql_column(cur, "kegiatan", "kategori", "VARCHAR(50) NOT NULL DEFAULT 'Rapat'")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS presensi (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    kegiatan_id INT NOT NULL,
                    nis VARCHAR(30) NOT NULL,
                    nama_lengkap VARCHAR(100) NOT NULL,
                    kelas VARCHAR(30) NOT NULL,
                    status_kehadiran ENUM('Hadir', 'Izin', 'Sakit') DEFAULT 'Hadir',
                    catatan VARCHAR(255) DEFAULT '',
                    waktu_presensi TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY unik_presensi (kegiatan_id, nis),
                    CONSTRAINT fk_kegiatan FOREIGN KEY (kegiatan_id)
                        REFERENCES kegiatan(id) ON DELETE CASCADE
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS pengumuman (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    judul VARCHAR(160) NOT NULL,
                    isi TEXT NOT NULL,
                    kategori ENUM('Info', 'Penting', 'Agenda') DEFAULT 'Info',
                    disematkan TINYINT(1) NOT NULL DEFAULT 0,
                    status_publikasi ENUM('terbit', 'draf') DEFAULT 'terbit',
                    penulis_nama VARCHAR(100) NOT NULL DEFAULT 'Pengurus OSIS',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                )
            """)

            _seed_defaults(cur, "mysql")
    finally:
        if lock_acquired:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT RELEASE_LOCK('portal_osis_init_db')")
            except Exception:
                pass
        conn.close()


def init_db():
    if resolve_backend() == "sqlite":
        _init_sqlite()
    else:
        _init_mysql()
