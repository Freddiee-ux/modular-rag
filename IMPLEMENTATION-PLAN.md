# Rencana implementasi Modular RAG

Acuan pengembangan adalah [PRD v0.3](PRD.md) dan [kriteria penerimaan R1](Functional-Requirements.md). Satu deployment melayani satu aplikasi, dengan satu atau beberapa dataset. Aplikasi lain menggunakan kode yang sama dengan database dan direktori data sendiri. PostgreSQL menyimpan data dan pgvector menyimpan vektor pada M5.

## Data uji dan batas pengujian

| Temuan | Usulan dan dampak |
|---|---|
| Inventaris uji JOSS berisi 467 tiket Markdown, 4 indeks Markdown, 7 manual DOCX dan 7 file INI. | Uji jalur impor umum dengan format Markdown dan DOCX. Jumlah tersebut hanya menggambarkan salinan uji ini. Gunakan data uji PDF dan TXT terpisah. |
| Struktur folder ekspor dan kode tiket dapat berubah. | Gunakan pasangan (dataset_id, source_id) dengan path relatif sebagai source_id lokal. Analisis tiket hanya untuk evaluasi. Jangan menyimpulkan jenis, produk atau identitas dari nama folder. |
| Dokumen uji dapat memuat duplikasi dan bukti visual. | Periksa duplikasi dan anotasi visual pada sampel. Periksa apakah informasi pada gambar ikut terbaca pada M3. Jangan menyembunyikan dokumen berdasarkan nama file. |
| Pilihan alat parsing masih terbuka. Sampel JOSS tidak mencakup semua format. | Lengkapi E01 dengan sampel berizin dari luar JOSS. Uji PDF, DOCX, Markdown dan TXT melalui satu alat yang sama. Catat format yang belum diuji. |
| Tiket dapat memuat data pribadi dan manual dibedakan per peran. | Proses lokal untuk pilot terbatas. Gunakan fixture sintetis di Git, hindari isi tiket di log, batasi akses artefak. Sepakati izin per sumber dan retensi sebelum penggunaan bersama. Jangan kirim konten ke penyedia eksternal tanpa izin. |

## Urutan pengerjaan R1

M0 dan M1 memiliki [laporan awal](docs/milestones/M0.md) dan [hasil inventaris](docs/milestones/M1.md). Anotasi asli dan pengujian ulang jalur umum masih terbuka. Setelah M2, ikat anotasi ke versi raw. Uji format satu per satu melalui pipeline yang sama.

| Tahap | Pekerjaan dan keluaran | Uji penerimaan |
|---|---|---|
| M0 · Acuan evaluasi | Ambil 40 contoh awal berupa 29 tiket dari empat folder, 4 indeks dan 7 manual. Sertakan tiket pendek, riwayat panjang, angka dan bukti visual. Catat fakta wajib, alternatif, kutipan dan lokasi sumber. | Uji evaluator sintetis FR-07. Fakta A di peringkat 2 dan 3, B di 7 menghasilkan Recall@5 0,50, Recall@10 1,00 dan RR@10 0,50. Hilangkan B saat parsing dan pastikan laporan menunjukkan penyebabnya. |
| M1 · FR-01 | Satukan inventaris dan validasi untuk semua sumber lokal. Pisahkan daftar file dari hasil validasi. | Uji dua dataset dengan nama berbeda, pemindaian berulang, rekursi, .gitkeep, file kosong, format ditolak dan akses gagal. Tidak ada pemilihan kode berdasarkan ID. |
| M2 · FR-02 | Verifikasi migrasi PostgreSQL 16 terisolasi. Buat ingest_file dan sync_folder dengan SHA-256 streaming, salinan berversi, registrasi dan CLI. Satu penulis per dataset. | Impor satu file tidak menghapus file lain. Uji ulang, revisi, penghapusan, aktivasi kembali, kegagalan salin, hash, commit dan pemulihan. Tolak relasi eksekusi, dokumen dan versi yang tidak cocok. |
| M3 · FR-03–04 | Setelah alat disepakati, gunakan satu fungsi `parse_document()` dan satu alat untuk setiap format. Simpan teks asli, teks bersih, urutan blok, lokasi sumber dan status PASS/REVIEW/FAILED. | E01 memeriksa keempat format dengan alat yang sama. Cocokkan kutipan, angka, tabel dan bukti visual. Laporkan kegagalan dan bagian yang hilang tanpa mengganti alat otomatis. |
| M4 · FR-05 | Buat fixed-token dan recursive dari teks bersih yang sama. Simpan ID versi, rentang asal, urutan, tokenizer dan parameter. | Ganti strategi tanpa parsing ulang. Tolak overlap tidak valid. Pulihkan bukti lintas chunk tanpa menghitung fakta dua kali. Ukur E02 setelah pencarian tersedia. |
| M5 · FR-06 | Tambahkan pgvector dan chunks.embedding. Verifikasi manifest sebelum publikasi. Uji BM25 dan dense secara mandiri pada satu dataset terpilih per pencarian. | BM25 berjalan tanpa encoder. Tolak model yang tidak cocok. E03 memakai ID chunk identik. Bedakan hasil kosong, indeks gagal dan cakupan tertinggal. Singkirkan versi nonaktif dan sumber tanpa izin. |
| M6 · FR-07–09 | Lengkapi evaluate dan compare. Simpan snapshot, versi anotasi, konfigurasi, kode, perangkat, hasil per query dan biaya. Uji koleksi generic berizin dengan bukti yang diketahui lalu ulangi JOSS. | Hasil lama bisa dibandingkan tanpa model. Tandai run tidak setara, laporkan regresi dan pastikan tidak ada kebocoran antarkoleksi. |

### Penyesuaian M1 dan langkah M2 yang belum dilaksanakan

1. **Konfigurasi.** Hilangkan kewajiban dataset.adapter dari YAML, validasi, CLI dan model datasets. Migrasikan skema yang sudah terpasang tanpa membuang riwayat. Pertahankan kemampuan membaca snapshot lama. Periksa konflik direktori antar-dataset.
2. **Inventaris.** Gunakan discover_local_files dan SourceDocument untuk setiap dataset. Pensiunkan pemilihan GenericAdapter/JOSSAdapter dan registrasinya setelah tes pengganti tersedia. Ganti tes klasifikasi produk dengan uji dua nama dataset, folder bebas dan file identik. Simpan analisis khusus korpus di analysis/ atau evaluation/. Kegagalan membaca satu file mempertahankan identitasnya. Pemindaian terputus membatalkan penentuan dokumen hilang.
3. **Registry dan raw.** Uji upgrade, downgrade, upgrade pada database sekali pakai. Tambahkan pembacaan identitas aktif per dataset untuk rekonsiliasi. Catat run sebelum transaksi per item. Salin ke file sementara, verifikasi hash, terbitkan tanpa menimpa versi lama. Rekam kegagalan sesudah rollback. Periksa file tanpa referensi sebelum retry.
4. **Pipeline dan CLI.** Hubungkan komponen setelah tes per bagian lulus. Uji perubahan pada salinan sementara. Pastikan file gagal validasi tidak dianggap hilang, scan terputus tidak menonaktifkan dokumen dan laporan memisahkan deleted dari discovered. Ganti tes placeholder CLI saat ingest benar-benar berfungsi.

Setiap perubahan menjalankan `uv run pytest -m "not integration"`, `uv run ruff check .` dan `uv run ruff format --check .`. Mulai M2, jalankan juga `uv run pytest -m integration` dengan RAG_TEST_DATABASE_URL khusus pengujian dan periksa jumlah tes yang benar-benar dieksekusi.

## Keputusan rilis

- **R1.** Usulan 100 pertanyaan terverifikasi, 60 pengembangan termasuk 30 awal dan 40 uji akhir terkunci. Kelompokkan pertanyaan dengan bukti sama sebelum membagi data. Bekukan konfigurasi dan ambang sebelum membuka uji akhir. Target sementara berupa pelestarian bukti ≥95%, Recall@10 ≥0,85 dan MRR@10 ≥0,70. Laporkan juga Recall@5, Complete evidence@10, penyebut, kegagalan, p50/p95, memori, ukuran dan waktu pembangunan indeks. Pisahkan skor menyeluruh dari subset dengan bukti lengkap di indeks. Pemilik produk menilai fungsi, kualitas dan biaya secara terpisah.
- **R2 · M7–M8, FR-10–16.** Setelah keputusan lanjut R1, pilih snapshot dan metode, susun konteks sesuai anggaran token, uji bukti kurang atau konflik, lalu tambahkan generator dan verifikasi klaim. Bandingkan konteks acuan dengan retrieval nyata. Uji keenam status PRD, kegagalan layanan dan sitasi fiktif. Blokir rilis jika sumber bocor atau sitasi dibuat-buat.
- **R3 · M9.** Gunakan anotasi independen domain kedua. Ukur konfigurasi tetap, biaya adaptasi, hasil sesudah adaptasi dan regresi JOSS.
- **R4.** Rancang API dan UI setelah aturan akses, isolasi koleksi dan cara membuka sumber disepakati. Uji otorisasi pencarian, jawaban dan akses dokumen asli.

Pemilik data menetapkan hak akses, identitas lintas ekspor dan koleksi kedua. Evaluator menetapkan bahasa, pedoman anotasi dan reviewer. Engineering mencatat perangkat dan menguji alat pembaca yang disepakati serta model. Pemilik produk menetapkan batas biaya dan latensi sebelum pengujian akhir.
