import csv
import hmac
import io
import os
import secrets
from datetime import datetime
from functools import wraps
from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, session, Response, jsonify, abort
)
from werkzeug.security import check_password_hash, generate_password_hash
from config import Config
from db import get_connection, init_db, IntegrityConflictError

app = Flask(__name__)
app.config.from_object(Config)

_db_initialized = False

KATEGORI_KEGIATAN = ("Rapat", "Lomba", "Sosial", "Upacara", "Pelatihan", "Lainnya")
KATEGORI_PENGUMUMAN = ("Info", "Penting", "Agenda")
STATUS_KEHADIRAN = ("Hadir", "Izin", "Sakit")
BULAN_ID = (
    "", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
    "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
)


def get_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


def _parse_datetime(value):
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def format_dt_id(value):
    dt = _parse_datetime(value)
    if not dt:
        return str(value) if value else "-"
    return f"{dt.day:02d} {BULAN_ID[dt.month]} {dt.year}, {dt.strftime('%H:%M')}"


def format_date_id(value):
    dt = _parse_datetime(value)
    if not dt:
        return str(value) if value else "-"
    return f"{dt.day:02d} {BULAN_ID[dt.month]} {dt.year}"


def format_dt_input(value):
    dt = _parse_datetime(value)
    if not dt:
        return ""
    return dt.strftime("%Y-%m-%dT%H:%M")


def name_initials(name):
    parts = [p for p in str(name or "").strip().split() if p]
    if not parts:
        return "OS"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


app.jinja_env.globals["csrf_token"] = get_csrf_token
app.jinja_env.globals["KATEGORI_KEGIATAN"] = KATEGORI_KEGIATAN
app.jinja_env.globals["KATEGORI_PENGUMUMAN"] = KATEGORI_PENGUMUMAN
app.jinja_env.filters["dt_id"] = format_dt_id
app.jinja_env.filters["date_id"] = format_date_id
app.jinja_env.filters["dt_input"] = format_dt_input
app.jinja_env.filters["initials"] = name_initials


def _sanitize_csv_cell(value):
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _build_kegiatan_filter_sql(q, status, kategori):
    clauses = []
    params = []
    if q:
        like = f"%{q}%"
        clauses.append("(k.judul LIKE %s OR k.lokasi LIKE %s OR k.deskripsi LIKE %s)")
        params.extend([like, like, like])
    if status in ("buka", "tutup"):
        clauses.append("k.status_presensi = %s")
        params.append(status)
    if kategori in KATEGORI_KEGIATAN:
        clauses.append("k.kategori = %s")
        params.append(kategori)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


@app.before_request
def before_request_checks():
    global _db_initialized
    if request.endpoint == "health" or request.endpoint == "static":
        return

    if not _db_initialized:
        init_db()
        _db_initialized = True

    if request.method == "POST":
        expected = session.get("csrf_token", "")
        submitted = request.form.get("csrf_token", "")
        if not expected or not submitted or not hmac.compare_digest(expected, submitted):
            abort(400, description="Permintaan tidak valid (CSRF token tidak cocok).")


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "admin_id" not in session:
            flash("Silakan login sebagai pengurus OSIS terlebih dahulu.", "warning")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "semua").strip().lower()
    kategori = request.args.get("kategori", "semua").strip()

    where_sql, params = _build_kegiatan_filter_sql(q, status, kategori)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT k.*,
                       (SELECT COUNT(*) FROM presensi p WHERE p.kegiatan_id = k.id) AS total_hadir
                FROM kegiatan k
                {where_sql}
                ORDER BY k.tanggal_mulai DESC
                """,
                tuple(params),
            )
            kegiatan_list = cur.fetchall()

            cur.execute("""
                SELECT k.*,
                       (SELECT COUNT(*) FROM presensi p WHERE p.kegiatan_id = k.id) AS total_hadir
                FROM kegiatan k
                WHERE k.status_presensi = 'buka'
                ORDER BY k.tanggal_mulai DESC
                LIMIT 1
            """)
            kegiatan_unggulan = cur.fetchone()

            cur.execute("""
                SELECT id, judul, isi, kategori, disematkan, penulis_nama, created_at
                FROM pengumuman
                WHERE status_publikasi = 'terbit'
                ORDER BY disematkan DESC, created_at DESC
                LIMIT 3
            """)
            pengumuman_list = cur.fetchall()

            cur.execute("SELECT COUNT(*) AS total FROM kegiatan")
            total_semua_kegiatan = cur.fetchone()["total"]
    finally:
        conn.close()

    return render_template(
        "index.html",
        kegiatan_list=kegiatan_list,
        kegiatan_unggulan=kegiatan_unggulan,
        pengumuman_list=pengumuman_list,
        total_semua_kegiatan=total_semua_kegiatan,
        q=q,
        status_filter=status,
        kategori_filter=kategori,
    )


@app.route("/kegiatan/<int:kegiatan_id>")
def kegiatan_detail(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("index"))

            cur.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_kehadiran = 'Hadir' THEN 1 ELSE 0 END) AS hadir,
                    SUM(CASE WHEN status_kehadiran = 'Izin' THEN 1 ELSE 0 END) AS izin,
                    SUM(CASE WHEN status_kehadiran = 'Sakit' THEN 1 ELSE 0 END) AS sakit
                FROM presensi
                WHERE kegiatan_id = %s
                """,
                (kegiatan_id,),
            )
            row = cur.fetchone() or {}
            stats = {
                "total": int(row.get("total") or 0),
                "hadir": int(row.get("hadir") or 0),
                "izin": int(row.get("izin") or 0),
                "sakit": int(row.get("sakit") or 0),
            }
    finally:
        conn.close()
    return render_template(
        "kegiatan_detail.html",
        kegiatan=kegiatan,
        total_presensi=stats["total"],
        stats=stats,
    )


@app.route("/kegiatan/<int:kegiatan_id>/presensi", methods=["POST"])
def submit_presensi(kegiatan_id):
    nis = request.form.get("nis", "").strip()
    nama = request.form.get("nama_lengkap", "").strip()
    kelas = request.form.get("kelas", "").strip()
    status = request.form.get("status_kehadiran", "Hadir").strip()
    kode = request.form.get("kode_presensi", "").strip()
    catatan = request.form.get("catatan", "").strip()

    if not nis or not nama or not kelas or not kode:
        flash("NIS, Nama, Kelas, dan Kode Presensi wajib diisi.", "danger")
        return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))

    if len(nis) > 30 or len(nama) > 100 or len(kelas) > 30 or len(catatan) > 255:
        flash("Panjang input melebihi batas maksimal (NIS 30, Nama 100, Kelas 30, Catatan 255 karakter).", "danger")
        return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))

    if status not in STATUS_KEHADIRAN:
        status = "Hadir"

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("index"))

            if kegiatan["status_presensi"] != "buka":
                flash("Presensi untuk kegiatan ini sudah ditutup.", "warning")
                return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))

            if kode.upper() != kegiatan["kode_presensi"].upper():
                flash("Kode presensi salah. Minta kode yang benar ke pengurus.", "danger")
                return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))

            cur.execute(
                "SELECT id FROM presensi WHERE kegiatan_id = %s AND nis = %s",
                (kegiatan_id, nis),
            )
            if cur.fetchone():
                flash(f"NIS {nis} sudah melakukan presensi pada kegiatan ini.", "warning")
                return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))

            try:
                cur.execute(
                    """
                    INSERT INTO presensi (kegiatan_id, nis, nama_lengkap, kelas, status_kehadiran, catatan)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (kegiatan_id, nis, nama, kelas, status, catatan),
                )
            except IntegrityConflictError:
                flash(f"NIS {nis} sudah melakukan presensi pada kegiatan ini.", "warning")
                return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))
            flash(f"Presensi berhasil dicatat. Terima kasih, {nama}.", "success")
    finally:
        conn.close()

    return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))


@app.route("/riwayat")
def riwayat():
    nis = request.args.get("nis", "").strip()
    hasil = []
    summary = {"total": 0, "hadir": 0, "izin": 0, "sakit": 0}
    if nis:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.*, k.judul, k.lokasi, k.tanggal_mulai, k.kategori
                    FROM presensi p
                    JOIN kegiatan k ON p.kegiatan_id = k.id
                    WHERE p.nis = %s
                    ORDER BY p.waktu_presensi DESC
                    """,
                    (nis,),
                )
                hasil = cur.fetchall()
        finally:
            conn.close()

        summary["total"] = len(hasil)
        for row in hasil:
            if row["status_kehadiran"] == "Hadir":
                summary["hadir"] += 1
            elif row["status_kehadiran"] == "Izin":
                summary["izin"] += 1
            elif row["status_kehadiran"] == "Sakit":
                summary["sakit"] += 1

    return render_template("riwayat.html", nis=nis, hasil=hasil, summary=summary)


@app.route("/pengumuman")
def pengumuman_list():
    q = request.args.get("q", "").strip()
    kategori = request.args.get("kategori", "semua").strip()

    clauses = ["status_publikasi = 'terbit'"]
    params = []
    if q:
        like = f"%{q}%"
        clauses.append("(judul LIKE %s OR isi LIKE %s)")
        params.extend([like, like])
    if kategori in KATEGORI_PENGUMUMAN:
        clauses.append("kategori = %s")
        params.append(kategori)

    where_sql = f"WHERE {' AND '.join(clauses)}"

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, judul, isi, kategori, disematkan, penulis_nama, created_at, updated_at
                FROM pengumuman
                {where_sql}
                ORDER BY disematkan DESC, created_at DESC
                """,
                tuple(params),
            )
            daftar_pengumuman = cur.fetchall()

            cur.execute("SELECT COUNT(*) AS total FROM pengumuman WHERE status_publikasi = 'terbit'")
            total_terbit = cur.fetchone()["total"]
    finally:
        conn.close()

    return render_template(
        "pengumuman.html",
        daftar_pengumuman=daftar_pengumuman,
        total_terbit=total_terbit,
        q=q,
        kategori_filter=kategori,
    )


@app.route("/pengumuman/<int:pengumuman_id>")
def pengumuman_detail(pengumuman_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pengumuman WHERE id = %s", (pengumuman_id,))
            item = cur.fetchone()
    finally:
        conn.close()

    if not item or (item["status_publikasi"] != "terbit" and "admin_id" not in session):
        flash("Pengumuman tidak ditemukan.", "danger")
        return redirect(url_for("pengumuman_list"))

    return render_template("pengumuman_detail.html", pengumuman=item)


@app.route("/pengurus")
def profil_pengurus():
    divisi_filter = request.args.get("divisi", "semua").strip()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT divisi
                FROM pengurus
                WHERE tampil_publik = 1 AND divisi <> ''
                ORDER BY divisi ASC
                """
            )
            divisi_options = [row["divisi"] for row in cur.fetchall()]

            if divisi_filter != "semua" and divisi_filter:
                cur.execute(
                    """
                    SELECT id, nama_lengkap, jabatan, divisi, kelas, bio, urutan
                    FROM pengurus
                    WHERE tampil_publik = 1 AND divisi = %s
                    ORDER BY urutan ASC, id ASC
                    """,
                    (divisi_filter,),
                )
            else:
                cur.execute(
                    """
                    SELECT id, nama_lengkap, jabatan, divisi, kelas, bio, urutan
                    FROM pengurus
                    WHERE tampil_publik = 1
                    ORDER BY urutan ASC, id ASC
                    """
                )
            daftar_pengurus = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "pengurus.html",
        daftar_pengurus=daftar_pengurus,
        divisi_options=divisi_options,
        divisi_filter=divisi_filter,
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if "admin_id" in session:
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM pengurus WHERE username = %s", (username,))
                user = cur.fetchone()
        finally:
            conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["admin_id"] = user["id"]
            session["admin_nama"] = user["nama_lengkap"]
            session["admin_jabatan"] = user["jabatan"]
            session["admin_username"] = user["username"]
            flash("Selamat datang di Panel Pengurus OSIS.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Username atau password salah.", "danger")
    return render_template("admin_login.html")


@app.route("/admin/logout", methods=["GET", "POST"])
def admin_logout():
    session.clear()
    flash("Anda telah keluar dari panel pengurus.", "info")
    return redirect(url_for("index"))


@app.route("/admin")
@login_required
def admin_dashboard():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "semua").strip().lower()
    kategori = request.args.get("kategori", "semua").strip()

    where_sql, params = _build_kegiatan_filter_sql(q, status, kategori)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT k.*,
                       (SELECT COUNT(*) FROM presensi p WHERE p.kegiatan_id = k.id) AS total_hadir
                FROM kegiatan k
                {where_sql}
                ORDER BY k.tanggal_mulai DESC
                """,
                tuple(params),
            )
            kegiatan_list = cur.fetchall()

            cur.execute("SELECT COUNT(*) AS total FROM kegiatan")
            total_kegiatan = cur.fetchone()["total"]

            cur.execute("SELECT COUNT(*) AS total FROM kegiatan WHERE status_presensi = 'buka'")
            kegiatan_buka = cur.fetchone()["total"]

            cur.execute("SELECT COUNT(*) AS total FROM presensi")
            total_presensi = cur.fetchone()["total"]

            cur.execute("SELECT COUNT(*) AS total FROM pengumuman WHERE status_publikasi = 'terbit'")
            pengumuman_terbit = cur.fetchone()["total"]

            cur.execute("SELECT COUNT(*) AS total FROM pengurus")
            total_pengurus = cur.fetchone()["total"]
    finally:
        conn.close()

    ringkasan = {
        "total_kegiatan": total_kegiatan,
        "kegiatan_buka": kegiatan_buka,
        "total_presensi": total_presensi,
        "pengumuman_terbit": pengumuman_terbit,
        "total_pengurus": total_pengurus,
    }
    return render_template(
        "admin_dashboard.html",
        kegiatan_list=kegiatan_list,
        ringkasan=ringkasan,
        q=q,
        status_filter=status,
        kategori_filter=kategori,
    )


@app.route("/admin/kegiatan/tambah", methods=["POST"])
@login_required
def admin_tambah_kegiatan():
    judul = request.form.get("judul", "").strip()
    kategori = request.form.get("kategori", "Rapat").strip()
    lokasi = request.form.get("lokasi", "").strip()
    tanggal_mulai = request.form.get("tanggal_mulai", "").strip()
    kode_presensi = request.form.get("kode_presensi", "").strip().upper()
    deskripsi = request.form.get("deskripsi", "").strip()

    if kategori not in KATEGORI_KEGIATAN:
        kategori = "Rapat"

    if not judul or not lokasi or not tanggal_mulai or not kode_presensi:
        flash("Judul, Lokasi, Tanggal, dan Kode Presensi wajib diisi.", "danger")
        return redirect(url_for("admin_dashboard"))

    if len(judul) > 150 or len(lokasi) > 150 or len(kode_presensi) > 20:
        flash("Panjang input melebihi batas maksimal (Judul 150, Lokasi 150, Kode 20 karakter).", "danger")
        return redirect(url_for("admin_dashboard"))

    parsed_dt = _parse_datetime(tanggal_mulai)
    if not parsed_dt:
        flash("Format tanggal dan waktu tidak valid.", "danger")
        return redirect(url_for("admin_dashboard"))

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO kegiatan (judul, deskripsi, kategori, lokasi, tanggal_mulai, kode_presensi, status_presensi)
                VALUES (%s, %s, %s, %s, %s, %s, 'buka')
                """,
                (judul, deskripsi, kategori, lokasi, parsed_dt.strftime("%Y-%m-%d %H:%M:%S"), kode_presensi),
            )
            flash("Kegiatan baru berhasil ditambahkan.", "success")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/kegiatan/<int:kegiatan_id>/edit", methods=["GET", "POST"])
@login_required
def admin_edit_kegiatan(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("admin_dashboard"))

            if request.method == "POST":
                judul = request.form.get("judul", "").strip()
                kategori = request.form.get("kategori", "Rapat").strip()
                lokasi = request.form.get("lokasi", "").strip()
                tanggal_mulai = request.form.get("tanggal_mulai", "").strip()
                kode_presensi = request.form.get("kode_presensi", "").strip().upper()
                status_presensi = request.form.get("status_presensi", "buka").strip().lower()
                deskripsi = request.form.get("deskripsi", "").strip()

                if kategori not in KATEGORI_KEGIATAN:
                    kategori = "Rapat"
                if status_presensi not in ("buka", "tutup"):
                    status_presensi = "buka"

                if not judul or not lokasi or not tanggal_mulai or not kode_presensi:
                    flash("Judul, Lokasi, Tanggal, dan Kode Presensi wajib diisi.", "danger")
                    return render_template("admin_kegiatan_edit.html", kegiatan=kegiatan)

                if len(judul) > 150 or len(lokasi) > 150 or len(kode_presensi) > 20:
                    flash("Panjang input melebihi batas maksimal (Judul 150, Lokasi 150, Kode 20 karakter).", "danger")
                    return render_template("admin_kegiatan_edit.html", kegiatan=kegiatan)

                parsed_dt = _parse_datetime(tanggal_mulai)
                if not parsed_dt:
                    flash("Format tanggal dan waktu tidak valid.", "danger")
                    return render_template("admin_kegiatan_edit.html", kegiatan=kegiatan)

                cur.execute(
                    """
                    UPDATE kegiatan
                    SET judul = %s,
                        deskripsi = %s,
                        kategori = %s,
                        lokasi = %s,
                        tanggal_mulai = %s,
                        kode_presensi = %s,
                        status_presensi = %s
                    WHERE id = %s
                    """,
                    (
                        judul,
                        deskripsi,
                        kategori,
                        lokasi,
                        parsed_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        kode_presensi,
                        status_presensi,
                        kegiatan_id,
                    ),
                )
                flash("Data kegiatan berhasil diperbarui.", "success")
                return redirect(url_for("admin_dashboard"))
    finally:
        conn.close()

    return render_template("admin_kegiatan_edit.html", kegiatan=kegiatan)


@app.route("/admin/kegiatan/<int:kegiatan_id>/toggle", methods=["POST"])
@login_required
def admin_toggle_kegiatan(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status_presensi FROM kegiatan WHERE id = %s", (kegiatan_id,))
            row = cur.fetchone()
            if row:
                new_status = "tutup" if row["status_presensi"] == "buka" else "buka"
                cur.execute(
                    "UPDATE kegiatan SET status_presensi = %s WHERE id = %s",
                    (new_status, kegiatan_id),
                )
                flash(f"Status presensi diubah menjadi {new_status.upper()}.", "info")
            else:
                flash("Kegiatan tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/kegiatan/<int:kegiatan_id>/hapus", methods=["POST"])
@login_required
def admin_hapus_kegiatan(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM kegiatan WHERE id = %s", (kegiatan_id,))
            if cur.rowcount:
                flash("Kegiatan berhasil dihapus.", "info")
            else:
                flash("Kegiatan tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


def _build_rekap_filter_sql(kegiatan_id, q, status_filter, kelas_filter):
    clauses = ["kegiatan_id = %s"]
    params = [kegiatan_id]
    if q:
        like = f"%{q}%"
        clauses.append("(nis LIKE %s OR nama_lengkap LIKE %s)")
        params.extend([like, like])
    if status_filter in STATUS_KEHADIRAN:
        clauses.append("status_kehadiran = %s")
        params.append(status_filter)
    if kelas_filter and kelas_filter != "semua":
        clauses.append("kelas = %s")
        params.append(kelas_filter)
    return " AND ".join(clauses), params


@app.route("/admin/kegiatan/<int:kegiatan_id>/rekap")
@login_required
def admin_rekap(kegiatan_id):
    q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "semua").strip()
    kelas_filter = request.args.get("kelas", "semua").strip()

    where_sql, params = _build_rekap_filter_sql(kegiatan_id, q, status_filter, kelas_filter)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("admin_dashboard"))

            cur.execute(
                f"SELECT * FROM presensi WHERE {where_sql} ORDER BY waktu_presensi ASC",
                tuple(params),
            )
            daftar_hadir = cur.fetchall()

            cur.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_kehadiran = 'Hadir' THEN 1 ELSE 0 END) AS hadir,
                    SUM(CASE WHEN status_kehadiran = 'Izin' THEN 1 ELSE 0 END) AS izin,
                    SUM(CASE WHEN status_kehadiran = 'Sakit' THEN 1 ELSE 0 END) AS sakit
                FROM presensi
                WHERE kegiatan_id = %s
                """,
                (kegiatan_id,),
            )
            agg = cur.fetchone() or {}
            total = int(agg.get("total") or 0)
            hadir = int(agg.get("hadir") or 0)
            izin = int(agg.get("izin") or 0)
            sakit = int(agg.get("sakit") or 0)
            stats = {
                "total": total,
                "hadir": hadir,
                "izin": izin,
                "sakit": sakit,
                "hadir_pct": round((hadir / total) * 100) if total else 0,
                "izin_pct": round((izin / total) * 100) if total else 0,
                "sakit_pct": round((sakit / total) * 100) if total else 0,
            }

            cur.execute(
                """
                SELECT
                    kelas,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_kehadiran = 'Hadir' THEN 1 ELSE 0 END) AS hadir,
                    SUM(CASE WHEN status_kehadiran = 'Izin' THEN 1 ELSE 0 END) AS izin,
                    SUM(CASE WHEN status_kehadiran = 'Sakit' THEN 1 ELSE 0 END) AS sakit
                FROM presensi
                WHERE kegiatan_id = %s
                GROUP BY kelas
                ORDER BY total DESC, kelas ASC
                """,
                (kegiatan_id,),
            )
            kelas_breakdown = cur.fetchall()
            kelas_options = sorted([row["kelas"] for row in kelas_breakdown])
    finally:
        conn.close()

    return render_template(
        "admin_rekap.html",
        kegiatan=kegiatan,
        daftar_hadir=daftar_hadir,
        stats=stats,
        kelas_breakdown=kelas_breakdown,
        kelas_options=kelas_options,
        q=q,
        status_filter=status_filter,
        kelas_filter=kelas_filter,
    )


@app.route("/admin/kegiatan/<int:kegiatan_id>/presensi/<int:presensi_id>/hapus", methods=["POST"])
@login_required
def admin_hapus_presensi(kegiatan_id, presensi_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM presensi WHERE id = %s AND kegiatan_id = %s",
                (presensi_id, kegiatan_id),
            )
            if cur.rowcount:
                flash("Catatan presensi berhasil dihapus.", "info")
            else:
                flash("Catatan presensi tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_rekap", kegiatan_id=kegiatan_id))


@app.route("/admin/kegiatan/<int:kegiatan_id>/export")
@login_required
def admin_export_csv(kegiatan_id):
    q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "semua").strip()
    kelas_filter = request.args.get("kelas", "semua").strip()

    where_sql, params = _build_rekap_filter_sql(kegiatan_id, q, status_filter, kelas_filter)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("admin_dashboard"))
            cur.execute(
                f"SELECT nis, nama_lengkap, kelas, status_kehadiran, catatan, waktu_presensi "
                f"FROM presensi WHERE {where_sql} ORDER BY waktu_presensi ASC",
                tuple(params),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["NIS", "Nama Lengkap", "Kelas", "Status", "Catatan", "Waktu Presensi"])
    for r in rows:
        writer.writerow([
            _sanitize_csv_cell(r["nis"]),
            _sanitize_csv_cell(r["nama_lengkap"]),
            _sanitize_csv_cell(r["kelas"]),
            _sanitize_csv_cell(r["status_kehadiran"]),
            _sanitize_csv_cell(r["catatan"]),
            _sanitize_csv_cell(r["waktu_presensi"]),
        ])

    filename = f"rekap-presensi-kegiatan-{kegiatan_id}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/admin/pengumuman")
@login_required
def admin_pengumuman():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM pengumuman
                ORDER BY disematkan DESC, created_at DESC
                """
            )
            daftar_pengumuman = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_pengumuman.html",
        daftar_pengumuman=daftar_pengumuman,
        edit_item=None,
    )


@app.route("/admin/pengumuman/tambah", methods=["POST"])
@login_required
def admin_tambah_pengumuman():
    judul = request.form.get("judul", "").strip()
    isi = request.form.get("isi", "").strip()
    kategori = request.form.get("kategori", "Info").strip()
    status_publikasi = request.form.get("status_publikasi", "terbit").strip()
    disematkan = 1 if request.form.get("disematkan") == "1" else 0
    penulis_nama = session.get("admin_nama", "Pengurus OSIS")

    if kategori not in KATEGORI_PENGUMUMAN:
        kategori = "Info"
    if status_publikasi not in ("terbit", "draf"):
        status_publikasi = "terbit"

    if not judul or not isi:
        flash("Judul dan isi pengumuman wajib diisi.", "danger")
        return redirect(url_for("admin_pengumuman"))

    if len(judul) > 160:
        flash("Judul pengumuman maksimal 160 karakter.", "danger")
        return redirect(url_for("admin_pengumuman"))

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pengumuman (judul, isi, kategori, disematkan, status_publikasi, penulis_nama)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (judul, isi, kategori, disematkan, status_publikasi, penulis_nama),
            )
            flash("Pengumuman baru berhasil disimpan.", "success")
    finally:
        conn.close()
    return redirect(url_for("admin_pengumuman"))


@app.route("/admin/pengumuman/<int:pengumuman_id>/edit", methods=["GET", "POST"])
@login_required
def admin_edit_pengumuman(pengumuman_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pengumuman WHERE id = %s", (pengumuman_id,))
            edit_item = cur.fetchone()
            if not edit_item:
                flash("Pengumuman tidak ditemukan.", "danger")
                return redirect(url_for("admin_pengumuman"))

            if request.method == "POST":
                judul = request.form.get("judul", "").strip()
                isi = request.form.get("isi", "").strip()
                kategori = request.form.get("kategori", "Info").strip()
                status_publikasi = request.form.get("status_publikasi", "terbit").strip()
                disematkan = 1 if request.form.get("disematkan") == "1" else 0

                if kategori not in KATEGORI_PENGUMUMAN:
                    kategori = "Info"
                if status_publikasi not in ("terbit", "draf"):
                    status_publikasi = "terbit"

                if not judul or not isi:
                    flash("Judul dan isi pengumuman wajib diisi.", "danger")
                elif len(judul) > 160:
                    flash("Judul pengumuman maksimal 160 karakter.", "danger")
                else:
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    cur.execute(
                        """
                        UPDATE pengumuman
                        SET judul = %s,
                            isi = %s,
                            kategori = %s,
                            disematkan = %s,
                            status_publikasi = %s,
                            updated_at = %s
                        WHERE id = %s
                        """,
                        (judul, isi, kategori, disematkan, status_publikasi, now_str, pengumuman_id),
                    )
                    flash("Pengumuman berhasil diperbarui.", "success")
                    return redirect(url_for("admin_pengumuman"))

            cur.execute("SELECT * FROM pengumuman ORDER BY disematkan DESC, created_at DESC")
            daftar_pengumuman = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_pengumuman.html",
        daftar_pengumuman=daftar_pengumuman,
        edit_item=edit_item,
    )


@app.route("/admin/pengumuman/<int:pengumuman_id>/toggle-pin", methods=["POST"])
@login_required
def admin_toggle_pin_pengumuman(pengumuman_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT disematkan FROM pengumuman WHERE id = %s", (pengumuman_id,))
            row = cur.fetchone()
            if row:
                new_val = 0 if row["disematkan"] else 1
                cur.execute(
                    "UPDATE pengumuman SET disematkan = %s WHERE id = %s",
                    (new_val, pengumuman_id),
                )
                flash("Status sematan pengumuman diperbarui.", "info")
            else:
                flash("Pengumuman tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_pengumuman"))


@app.route("/admin/pengumuman/<int:pengumuman_id>/hapus", methods=["POST"])
@login_required
def admin_hapus_pengumuman(pengumuman_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pengumuman WHERE id = %s", (pengumuman_id,))
            if cur.rowcount:
                flash("Pengumuman berhasil dihapus.", "info")
            else:
                flash("Pengumuman tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_pengumuman"))


@app.route("/admin/pengurus")
@login_required
def admin_pengurus():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan, created_at
                FROM pengurus
                ORDER BY urutan ASC, id ASC
                """
            )
            daftar_pengurus = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_pengurus.html",
        daftar_pengurus=daftar_pengurus,
        edit_item=None,
    )


@app.route("/admin/pengurus/tambah", methods=["POST"])
@login_required
def admin_tambah_pengurus():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    nama_lengkap = request.form.get("nama_lengkap", "").strip()
    jabatan = request.form.get("jabatan", "Pengurus OSIS").strip()
    divisi = request.form.get("divisi", "Pengurus Inti").strip()
    kelas = request.form.get("kelas", "").strip()
    bio = request.form.get("bio", "").strip()
    tampil_publik = 1 if request.form.get("tampil_publik") == "1" else 0
    try:
        urutan = int(request.form.get("urutan") or 0)
    except ValueError:
        urutan = 0

    if not username or not password or not nama_lengkap or not jabatan:
        flash("Username, Password, Nama Lengkap, dan Jabatan wajib diisi.", "danger")
        return redirect(url_for("admin_pengurus"))

    if len(password) < 6:
        flash("Password minimal 6 karakter.", "danger")
        return redirect(url_for("admin_pengurus"))

    if len(username) > 50 or len(nama_lengkap) > 100 or len(jabatan) > 100 or len(divisi) > 80 or len(kelas) > 30:
        flash("Panjang input melebihi batas maksimal.", "danger")
        return redirect(url_for("admin_pengurus"))

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO pengurus (username, password_hash, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        username,
                        generate_password_hash(password),
                        nama_lengkap,
                        jabatan,
                        divisi or "Pengurus Inti",
                        kelas,
                        bio,
                        tampil_publik,
                        urutan,
                    ),
                )
                flash(f"Akun pengurus {nama_lengkap} berhasil ditambahkan.", "success")
            except IntegrityConflictError:
                flash(f"Username {username} sudah dipakai.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_pengurus"))


@app.route("/admin/pengurus/<int:pengurus_id>/edit", methods=["GET", "POST"])
@login_required
def admin_edit_pengurus(pengurus_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan
                FROM pengurus WHERE id = %s
                """,
                (pengurus_id,),
            )
            edit_item = cur.fetchone()
            if not edit_item:
                flash("Data pengurus tidak ditemukan.", "danger")
                return redirect(url_for("admin_pengurus"))

            if request.method == "POST":
                nama_lengkap = request.form.get("nama_lengkap", "").strip()
                jabatan = request.form.get("jabatan", "").strip()
                divisi = request.form.get("divisi", "Pengurus Inti").strip()
                kelas = request.form.get("kelas", "").strip()
                bio = request.form.get("bio", "").strip()
                new_password = request.form.get("password", "")
                tampil_publik = 1 if request.form.get("tampil_publik") == "1" else 0
                try:
                    urutan = int(request.form.get("urutan") or 0)
                except ValueError:
                    urutan = 0

                if not nama_lengkap or not jabatan:
                    flash("Nama Lengkap dan Jabatan wajib diisi.", "danger")
                elif new_password and len(new_password) < 6:
                    flash("Password baru minimal 6 karakter.", "danger")
                else:
                    if new_password:
                        cur.execute(
                            """
                            UPDATE pengurus
                            SET nama_lengkap = %s, jabatan = %s, divisi = %s, kelas = %s,
                                bio = %s, tampil_publik = %s, urutan = %s, password_hash = %s
                            WHERE id = %s
                            """,
                            (
                                nama_lengkap,
                                jabatan,
                                divisi or "Pengurus Inti",
                                kelas,
                                bio,
                                tampil_publik,
                                urutan,
                                generate_password_hash(new_password),
                                pengurus_id,
                            ),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE pengurus
                            SET nama_lengkap = %s, jabatan = %s, divisi = %s, kelas = %s,
                                bio = %s, tampil_publik = %s, urutan = %s
                            WHERE id = %s
                            """,
                            (
                                nama_lengkap,
                                jabatan,
                                divisi or "Pengurus Inti",
                                kelas,
                                bio,
                                tampil_publik,
                                urutan,
                                pengurus_id,
                            ),
                        )
                    if session.get("admin_id") == pengurus_id:
                        session["admin_nama"] = nama_lengkap
                        session["admin_jabatan"] = jabatan
                    flash("Data pengurus berhasil diperbarui.", "success")
                    return redirect(url_for("admin_pengurus"))

            cur.execute(
                """
                SELECT id, username, nama_lengkap, jabatan, divisi, kelas, bio, tampil_publik, urutan, created_at
                FROM pengurus
                ORDER BY urutan ASC, id ASC
                """
            )
            daftar_pengurus = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_pengurus.html",
        daftar_pengurus=daftar_pengurus,
        edit_item=edit_item,
    )


@app.route("/admin/pengurus/<int:pengurus_id>/hapus", methods=["POST"])
@login_required
def admin_hapus_pengurus(pengurus_id):
    if session.get("admin_id") == pengurus_id:
        flash("Akun yang sedang dipakai login tidak dapat dihapus.", "warning")
        return redirect(url_for("admin_pengurus"))

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pengurus WHERE id = %s", (pengurus_id,))
            if cur.rowcount:
                flash("Akun pengurus berhasil dihapus.", "info")
            else:
                flash("Akun pengurus tidak ditemukan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_pengurus"))


@app.errorhandler(400)
def handle_bad_request(err):
    return render_template(
        "error.html",
        code=400,
        title="Permintaan Tidak Valid",
        message=getattr(err, "description", "Data formulir atau token keamanan tidak valid. Muat ulang halaman lalu coba lagi."),
    ), 400


@app.errorhandler(404)
def handle_not_found(_err):
    return render_template(
        "error.html",
        code=404,
        title="Halaman Tidak Ditemukan",
        message="Halaman yang Anda buka tidak tersedia atau sudah dipindahkan.",
    ), 404


@app.errorhandler(500)
def handle_server_error(_err):
    return render_template(
        "error.html",
        code=500,
        title="Terjadi Gangguan Sistem",
        message="Server mengalami gangguan saat memproses permintaan. Silakan coba beberapa saat lagi.",
    ), 500


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=5000, debug=debug_mode)
