# Rencana implementasi Modular RAG

Dasar tinjauan 22 Desember 2026 adalah [PRD v0.2](PRD.md) dan [FR-01–09](Functional-Requirements.md). Rencana ini mengusulkan penyesuaian untuk pilot. Persyaratan yang berubah tetap perlu disepakati sebelum dinyatakan lulus.

## Keputusan sebelum memulai pilot

| Temuan | Usulan dan dampak |
|---|---|
| PRD §1 dan konfigurasi JOSS memakai PDF/TXT. Dari 478 file lokal, 467 adalah tiket Markdown, 4 indeks Markdown dan 7 manual DOCX. | Sesuaikan nama koleksi menjadi Dokumentasi dan Tiket JOSS, gunakan MD/DOCX untuk JOSS, pertahankan PDF/TXT untuk generic. Pisahkan validasi struktur YAML dari pemeriksaan kecocokan inventaris. |
| FR-01.3 menyebut DOI. Semua 467 tiket memiliki kode berbeda pada salinan ini. Keunikannya lintas ekspor belum diketahui. | Gunakan path relatif dengan pemisah / sebagai source_id awal. Simpan kode tiket, produk dan jenis dokumen sebagai metadata adapter. Uji ekspor berikutnya sebelum memakai kode sebagai identitas permanen. Jika path berubah, catat hilang dan baru. |
| Indeks produk bisa mengulang isi tiket. Ketujuh DOCX berisi total 451 entri media. | Registrasikan ketiga jenis dokumen. Periksa duplikasi indeks terhadap tiket sebelum memilih sumber pencarian. Usulkan indeks sebagai navigasi saja bila isinya duplikat. Tandai bukti yang hanya tersedia secara visual dan laporkan keterbatasannya. Jumlah media tidak menunjukkan jumlah fakta yang hilang. |
| FR-03.1 dan E01 mensyaratkan PyMuPDF dan Docling pada PDF identik. Pilot tidak punya PDF. | Gunakan sampel PDF digital berizin pada koleksi generic untuk E01. Uji MD/DOCX secara terpisah dengan kutipan asli. Bila sampel belum tersedia, FR-03.1 tetap terbuka kecuali pemilik produk menyetujui revisi tertulis. |
| Tiket dapat memuat data pribadi dan manual dibedakan per peran. | Proses lokal untuk pilot terbatas. Gunakan fixture sintetis di Git, hindari isi tiket di log, batasi akses artefak. Sepakati izin per sumber dan retensi sebelum penggunaan bersama. Jangan kirim konten ke penyedia eksternal tanpa izin. |

## Urutan pengerjaan R1

M0 dapat berjalan bersama M1. Setelah M2, ikat anotasi ke versi raw yang sudah tersimpan. Bangun satu jalur pencarian Markdown sampai hasilnya bisa diperiksa sebelum memperluas pengujian ke semua format. Jalur awal ini hanya demonstrasi antara.

| Tahap | Pekerjaan dan keluaran | Uji penerimaan |
|---|---|---|
| M0 · Acuan evaluasi | Ambil 40 contoh awal berupa 29 tiket dari empat folder, 4 indeks dan 7 manual. Sertakan tiket pendek, riwayat panjang, angka dan bukti visual. Catat fakta wajib, alternatif, kutipan dan lokasi sumber. | Uji evaluator sintetis dari lampiran A. Fakta A di peringkat 2 dan 3, B di 7 menghasilkan Recall@5 0,50, Recall@10 1,00 dan RR@10 0,50. Hilangkan B saat parsing dan pastikan laporan menunjukkan penyebabnya. |
| M1 · FR-01 | Selaraskan YAML, README dan tes konfigurasi. Implementasikan discovery, validasi serta adapter generic dan JOSS. Pisahkan inventaris seluruh path dari hasil validasi. | Dua pemindaian identik menghasilkan urutan sama. Uji rekursi, .gitkeep, file kosong, ekstensi salah dan akses gagal. Pada salinan saat ini 478 kandidat cocok ekstensi. Hitungan ini hanya untuk pemeriksaan lokal. |
| M2 · FR-02 | Verifikasi migrasi pada PostgreSQL 16 terisolasi. Implementasikan SHA-256 streaming, raw per versi, repository, pipeline dan CLI ingest. Batasi satu penulis per dataset. | Ulang tanpa versi baru, ubah isi, hapus, aktifkan kembali dengan isi sama dan berbeda. Pastikan versi lama bisa dibuka. Uji kegagalan salin, hash, commit dan pemulihan setelah proses terputus. |
| M3 · FR-03–04 | Implementasikan prepare dari raw. Pertahankan baris dan bagian Markdown, urutan paragraf serta tabel DOCX, halaman dan blok PDF, rentang TXT. Simpan teks ekstraksi, teks bersih, pemetaan balik dan status PASS/REVIEW/FAILED. | Jalankan E01 pada PDF yang sama. Periksa angka, kode, urutan balasan, tabel dan kutipan setelah normalisasi. Laporkan bukti hilang per tahap. Jangan mengarang nomor halaman DOCX. |
| M4 · FR-05 | Buat fixed-token dan recursive dari teks bersih yang sama. Simpan ID versi, rentang asal, urutan, tokenizer dan parameter. | Ganti strategi tanpa parsing ulang. Tolak overlap tidak valid. Pulihkan bukti lintas chunk tanpa menghitung fakta dua kali. Ukur E02 setelah pencarian tersedia. |
| M5 · FR-06 | Implementasikan index dan search BM25 mandiri, lalu dense mandiri dengan migrasi pgvector. Verifikasi manifest sebelum memublikasikan snapshot. | BM25 berjalan tanpa encoder. Tolak model query yang tidak cocok. E03 memerlukan himpunan ID chunk identik. Bedakan nol hasil, indeks gagal dan cakupan tertinggal. Saring versi nonaktif dan sumber tanpa izin. |
| M6 · FR-07–09 | Lengkapi evaluate dan compare. Simpan snapshot, versi anotasi, konfigurasi, kode, perangkat, hasil per query dan biaya. Uji koleksi generic berizin dengan bukti yang diketahui lalu ulangi JOSS. | Hasil lama bisa dibandingkan tanpa model. Tandai run tidak setara, laporkan regresi dan pastikan tidak ada kebocoran antarkoleksi. |

### Pembagian perubahan pertama

1. **Konfigurasi dan fixture.** Perbarui contoh JOSS, tes konfigurasi dan dokumentasi setelah cakupan disepakati. Buat tiket, indeks dan dokumen generik sintetis. Tes harus berjalan tanpa folder pilot, kredensial atau PostgreSQL.
2. **Inventaris dan adapter.** Mulai dari tes discovery dan validation, lalu isi kedua adapter. Ganti tes yang saat ini mengharapkan NotImplementedError. Pastikan kegagalan membaca satu file tetap menyimpan identitas path dalam inventaris. Kegagalan enumerasi direktori membatalkan rekonsiliasi penghapusan.
3. **Registry dan raw.** Uji upgrade, downgrade, upgrade pada database sekali pakai. Tambahkan pembacaan identitas aktif per dataset untuk rekonsiliasi. Catat run sebelum transaksi per item. Salin ke file sementara, verifikasi hash, terbitkan tanpa menimpa versi lama. Rekam kegagalan sesudah rollback. Periksa file tanpa referensi sebelum retry.
4. **Pipeline dan CLI.** Hubungkan komponen setelah tes per bagian lulus. Uji perubahan pada salinan sementara. Pastikan file gagal validasi tidak dianggap hilang, scan terputus tidak menonaktifkan dokumen dan laporan memisahkan deleted dari discovered. Ganti tes placeholder CLI saat ingest benar-benar berfungsi.

Setiap perubahan menjalankan `uv run pytest -m "not integration"`, `uv run ruff check .` dan `uv run ruff format --check .`. Mulai M2, jalankan juga `uv run pytest -m integration` dengan RAG_TEST_DATABASE_URL khusus pengujian dan periksa jumlah tes yang benar-benar dieksekusi.

## Keputusan rilis

- **R1.** Usulan 100 pertanyaan terverifikasi, 60 pengembangan termasuk 30 awal dan 40 uji akhir terkunci. Kelompokkan pertanyaan dengan bukti sama sebelum membagi data. Bekukan konfigurasi dan ambang sebelum membuka uji akhir. Target sementara berupa pelestarian bukti ≥95%, Recall@10 ≥0,85 dan MRR@10 ≥0,70. Laporkan juga Recall@5, Complete evidence@10, penyebut, kegagalan, p50/p95, memori, ukuran dan waktu pembangunan indeks. Pisahkan skor menyeluruh dari subset dengan bukti lengkap di indeks. Pemilik produk menilai fungsi, kualitas dan biaya secara terpisah.
- **R2 · M7–M8, FR-10–16.** Setelah keputusan lanjut R1, pilih snapshot dan metode, susun konteks sesuai anggaran token, uji bukti kurang atau konflik, lalu tambahkan generator dan verifikasi klaim. Bandingkan konteks acuan dengan retrieval nyata. Uji keenam status PRD, kegagalan layanan dan sitasi fiktif. Blokir rilis jika sumber bocor atau sitasi dibuat-buat.
- **R3 · M9.** Gunakan anotasi independen domain kedua. Ukur konfigurasi tetap, biaya adaptasi, hasil sesudah adaptasi dan regresi JOSS.
- **R4.** Rancang API dan UI setelah aturan akses, isolasi koleksi dan cara membuka sumber disepakati. Uji otorisasi pencarian, jawaban dan akses dokumen asli.

Pemilik data menetapkan hak akses, identitas lintas ekspor dan koleksi kedua. Evaluator menetapkan bahasa, pedoman anotasi dan reviewer. Engineering mencatat perangkat dan menguji kandidat parser serta model. Pemilik produk menetapkan batas biaya dan latensi sebelum pengujian akhir.
