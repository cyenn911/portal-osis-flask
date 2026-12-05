import csv
import hmac
import io
import os
import secrets
from datetime import datetime
from functools import wraps
import pymysql
from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, session, Response, jsonify, abort
)
from werkzeug.security import check_password_hash
from config import Config
from db import get_connection, init_db

app = Flask(__name__)
app.config.from_object(Config)

_db_initialized = False


def get_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = get_csrf_token


def _parse_datetime(value):
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _sanitize_csv_cell(value):
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


@app.before_request
def before_request_checks():
    global _db_initialized
    if request.endpoint == "health":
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
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT k.*,
                       (SELECT COUNT(*) FROM presensi p WHERE p.kegiatan_id = k.id) AS total_hadir
                FROM kegiatan k
                ORDER BY k.tanggal_mulai DESC
            """)
            kegiatan_list = cur.fetchall()
    finally:
        conn.close()
    return render_template("index.html", kegiatan_list=kegiatan_list)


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
                "SELECT COUNT(*) AS total FROM presensi WHERE kegiatan_id = %s",
                (kegiatan_id,),
            )
            total_presensi = cur.fetchone()["total"]
    finally:
        conn.close()
    return render_template(
        "kegiatan_detail.html",
        kegiatan=kegiatan,
        total_presensi=total_presensi,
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

    if status not in ("Hadir", "Izin", "Sakit"):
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
                flash("Kode presensi salah! Minta kode yang benar ke pengurus.", "danger")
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
            except pymysql.err.IntegrityError:
                flash(f"NIS {nis} sudah melakukan presensi pada kegiatan ini.", "warning")
                return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))
            flash(f"Presensi berhasil dicatat! Terima kasih, {nama}.", "success")
    finally:
        conn.close()

    return redirect(url_for("kegiatan_detail", kegiatan_id=kegiatan_id))


@app.route("/riwayat")
def riwayat():
    nis = request.args.get("nis", "").strip()
    hasil = []
    if nis:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.*, k.judul, k.lokasi, k.tanggal_mulai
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
    return render_template("riwayat.html", nis=nis, hasil=hasil)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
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
            flash("Selamat datang di Panel Pengurus OSIS!", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Username atau password salah.", "danger")
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    flash("Anda telah keluar.", "info")
    return redirect(url_for("index"))


@app.route("/admin")
@login_required
def admin_dashboard():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT k.*,
                       (SELECT COUNT(*) FROM presensi p WHERE p.kegiatan_id = k.id) AS total_hadir
                FROM kegiatan k
                ORDER BY k.tanggal_mulai DESC
            """)
            kegiatan_list = cur.fetchall()
    finally:
        conn.close()
    return render_template("admin_dashboard.html", kegiatan_list=kegiatan_list)


@app.route("/admin/kegiatan/tambah", methods=["POST"])
@login_required
def admin_tambah_kegiatan():
    judul = request.form.get("judul", "").strip()
    lokasi = request.form.get("lokasi", "").strip()
    tanggal_mulai = request.form.get("tanggal_mulai", "").strip()
    kode_presensi = request.form.get("kode_presensi", "").strip().upper()
    deskripsi = request.form.get("deskripsi", "").strip()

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
                INSERT INTO kegiatan (judul, deskripsi, lokasi, tanggal_mulai, kode_presensi, status_presensi)
                VALUES (%s, %s, %s, %s, %s, 'buka')
                """,
                (judul, deskripsi, lokasi, parsed_dt.strftime("%Y-%m-%d %H:%M:%S"), kode_presensi),
            )
            flash("Kegiatan baru berhasil ditambahkan!", "success")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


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


@app.route("/admin/kegiatan/<int:kegiatan_id>/rekap")
@login_required
def admin_rekap(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("admin_dashboard"))

            cur.execute(
                "SELECT * FROM presensi WHERE kegiatan_id = %s ORDER BY waktu_presensi ASC",
                (kegiatan_id,),
            )
            daftar_hadir = cur.fetchall()
    finally:
        conn.close()
    return render_template("admin_rekap.html", kegiatan=kegiatan, daftar_hadir=daftar_hadir)


@app.route("/admin/kegiatan/<int:kegiatan_id>/export")
@login_required
def admin_export_csv(kegiatan_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM kegiatan WHERE id = %s", (kegiatan_id,))
            kegiatan = cur.fetchone()
            if not kegiatan:
                flash("Kegiatan tidak ditemukan.", "danger")
                return redirect(url_for("admin_dashboard"))
            cur.execute(
                "SELECT nis, nama_lengkap, kelas, status_kehadiran, catatan, waktu_presensi "
                "FROM presensi WHERE kegiatan_id = %s ORDER BY waktu_presensi ASC",
                (kegiatan_id,),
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


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=5000, debug=debug_mode)
