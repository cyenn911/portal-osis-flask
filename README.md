# Portal Informasi & Presensi OSIS

Aplikasi Flask + MySQL untuk daftar kegiatan OSIS, presensi berbasis NIS dan kode kegiatan, riwayat presensi, panel pengurus, rekap, dan ekspor CSV.

## Struktur

- `app.py`: routes dan logika aplikasi
- `config.py`: konfigurasi environment
- `db.py`: koneksi dan inisialisasi tabel MySQL
- `templates/`: halaman HTML
- `Dockerfile`: image untuk Dokploy

## Environment variables

Atur `SECRET_KEY`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`, `ADMIN_USERNAME`, dan `ADMIN_PASSWORD` di Dokploy. `MYSQL_HOST` harus memakai internal host MySQL yang diberikan Dokploy, bukan localhost.

Aplikasi membuat tabel `pengurus`, `kegiatan`, dan `presensi` saat pertama kali diakses. Pastikan database `db_osis` dan user MySQL memiliki hak akses ke database tersebut.

Health check: `/health`
Port container: `5000`
