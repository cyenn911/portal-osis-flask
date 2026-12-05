import pymysql
from pymysql.cursors import DictCursor
from werkzeug.security import generate_password_hash
from config import Config


def get_connection():
    return pymysql.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
    )


def init_db():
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
                    jabatan VARCHAR(100) DEFAULT 'Pengurus OSIS'
                )
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS kegiatan (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    judul VARCHAR(150) NOT NULL,
                    deskripsi TEXT,
                    lokasi VARCHAR(150) NOT NULL,
                    tanggal_mulai DATETIME NOT NULL,
                    kode_presensi VARCHAR(20) NOT NULL,
                    status_presensi ENUM('buka', 'tutup') DEFAULT 'buka',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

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

            # Buat akun admin default jika belum ada
            cur.execute("SELECT id FROM pengurus WHERE username = %s", (Config.ADMIN_USERNAME,))
            if not cur.fetchone():
                cur.execute(
                    "INSERT IGNORE INTO pengurus (username, password_hash, nama_lengkap, jabatan) VALUES (%s, %s, %s, %s)",
                    (
                        Config.ADMIN_USERNAME,
                        generate_password_hash(Config.ADMIN_PASSWORD),
                        "Administrator OSIS",
                        "Ketua / Sekretaris OSIS",
                    ),
                )

            # Buat 1 contoh kegiatan jika tabel kegiatan masih kosong
            cur.execute("SELECT COUNT(*) AS total FROM kegiatan")
            if cur.fetchone()["total"] == 0:
                cur.execute(
                    """
                    INSERT INTO kegiatan (judul, deskripsi, lokasi, tanggal_mulai, kode_presensi, status_presensi)
                    VALUES (%s, %s, %s, NOW(), %s, 'buka')
                    """,
                    (
                        "Rapat Koordinasi Persiapan Classmeeting",
                        "Pembahasan jadwal lomba, panitia lapangan, dan perlengkapan antar kelas.",
                        "Ruang OSIS / Aula SMK",
                        "OSIS26",
                    ),
                )
    finally:
        if lock_acquired:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT RELEASE_LOCK('portal_osis_init_db')")
            except Exception:
                pass
        conn.close()
