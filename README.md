# Portal Informasi & Presensi OSIS SMK

Aplikasi web Flask untuk mengelola jadwal kegiatan OSIS, pengumuman resmi, profil pengurus, presensi siswa berbasis NIS dan kode sesi, riwayat presensi, statistik rekap, dan ekspor CSV.

## Fitur Utama

- Beranda portal dengan akses cepat sesi presensi aktif, pengumuman terbaru, serta pencarian dan filter kegiatan.
- Halaman detail kegiatan dengan formulir presensi berbasis NIS, nama lengkap, kelas, status kehadiran, dan kode sesi.
- Cek riwayat presensi siswa berdasarkan NIS beserta ringkasan Hadir, Izin, dan Sakit.
- Halaman pengumuman OSIS dan halaman profil pengurus publik.
- Panel pengurus terlindungi login dan CSRF untuk:
  - Tambah, edit, buka/tutup sesi, dan hapus kegiatan.
  - Rekap presensi dengan statistik, rekap per kelas, filter NIS/nama/status/kelas, hapus entri salah, dan ekspor CSV.
  - Kelola pengumuman (terbit, draf, sematkan, edit, hapus).
  - Kelola akun dan profil publik pengurus OSIS.

## Struktur

- `app.py`: rute portal, panel pengurus, validasi, filter, dan ekspor CSV
- `config.py`: konfigurasi environment dan pemilihan backend database
- `db.py`: koneksi MySQL atau SQLite lokal serta inisialisasi dan migrasi tabel
- `static/css/style.css` & `static/js/app.js`: desain Glassmorphism dan Neobrutalisme serta kontrol interaktif
- `templates/`: seluruh halaman HTML publik dan admin
- `tests/test_portal.py`: pengujian otomatis rute dan alur aplikasi
- `Dockerfile`: image produksi untuk Dokploy pada port `5000`

## Environment Variables

Atur `SECRET_KEY`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`, `ADMIN_USERNAME`, dan `ADMIN_PASSWORD` di Dokploy. `MYSQL_HOST` harus memakai internal host MySQL yang diberikan Dokploy, bukan localhost.

Untuk menjalankan pengujian atau pratinjau lokal tanpa server MySQL, setel `DB_BACKEND=sqlite` (atau jalankan langsung saat `PyMySQL` tidak terpasang).

Health check: `/health`
Port container: `5000`
