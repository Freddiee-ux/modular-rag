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

M0 dan M1 memiliki [laporan awal](docs/milestones/M0.md) dan [hasil inventaris](docs/milestones/M1.md). Anotasi asli masih terbuka dan perlu diikat ke versi raw setelah M2. Uji format satu per satu melalui pipeline yang sama.

| Tahap | Pekerjaan dan keluaran | Uji penerimaan |
|---|---|---|
| M0 · Acuan evaluasi | Ambil 40 contoh awal berupa 29 tiket dari empat folder, 4 indeks dan 7 manual. Sertakan tiket pendek, riwayat panjang, angka dan bukti visual. Catat fakta wajib, alternatif, kutipan dan lokasi sumber. | Uji evaluator sintetis FR-07. Fakta A di peringkat 2 dan 3, B di 7 menghasilkan Recall@5 0,50, Recall@10 1,00 dan RR@10 0,50. Hilangkan B saat parsing dan pastikan laporan menunjukkan penyebabnya. |
| M1 · FR-01 | Satukan inventaris dan validasi untuk semua sumber lokal. Pisahkan daftar file dari hasil validasi. | Uji dua dataset dengan nama berbeda, pemindaian berulang, rekursi, .gitkeep, file kosong, format ditolak dan akses gagal. Tidak ada pemilihan kode berdasarkan ID. |
| M2 · FR-02 | Verifikasi migrasi PostgreSQL 16 terisolasi. Buat ingest_file dan sync_folder dengan SHA-256 streaming, salinan berversi, registrasi dan CLI. Satu penulis per dataset. | Impor satu file tidak menghapus file lain. Uji ulang, revisi, penghapusan, aktivasi kembali, kegagalan salin, hash, commit dan pemulihan. Tolak relasi eksekusi, dokumen dan versi yang tidak cocok. |
| M3 · FR-03–04 | Setelah alat disepakati, gunakan satu fungsi `parse_document()` dan satu alat untuk setiap format. Simpan teks asli, teks bersih, urutan blok, lokasi sumber dan status PASS/REVIEW/FAILED. | E01 memeriksa keempat format dengan alat yang sama. Cocokkan kutipan, angka, tabel dan bukti visual. Laporkan kegagalan dan bagian yang hilang tanpa mengganti alat otomatis. |
| M4 · FR-05 | Buat fixed-token dan recursive dari teks bersih yang sama. Simpan ID versi, rentang asal, urutan, tokenizer dan parameter. | Ganti strategi tanpa parsing ulang. Tolak overlap tidak valid. Pulihkan bukti lintas chunk tanpa menghitung fakta dua kali. Ukur E02 setelah pencarian tersedia. |
| M5 · FR-06 | Tambahkan pgvector dan chunks.embedding. Verifikasi manifest sebelum publikasi. Uji BM25 dan dense secara mandiri pada satu dataset terpilih per pencarian. | BM25 berjalan tanpa encoder. Tolak model yang tidak cocok. E03 memakai ID chunk identik. Bedakan hasil kosong, indeks gagal dan cakupan tertinggal. Singkirkan versi nonaktif dan sumber tanpa izin. |
| M6 · FR-07–09 | Lengkapi evaluate dan compare. Simpan snapshot, versi anotasi, konfigurasi, kode, perangkat, hasil per query dan biaya. Uji koleksi generic berizin dengan bukti yang diketahui lalu ulangi JOSS. | Hasil lama bisa dibandingkan tanpa model. Tandai run tidak setara, laporkan regresi dan pastikan tidak ada kebocoran antarkoleksi. |

### Lingkup penyesuaian M1 dan implementasi M2

1. **Konfigurasi.** Hilangkan kewajiban dataset.adapter dari YAML, validasi, CLI dan model datasets. Migrasikan skema yang sudah terpasang tanpa membuang riwayat. Pertahankan kemampuan membaca snapshot lama. Periksa konflik direktori antar-dataset.
2. **Inventaris.** Gunakan `discover_local_files` dan `SourceDocument` untuk setiap dataset tanpa pemilihan adapter. Uji folder bebas dan validasi lintas dataset. Simpan analisis khusus korpus di analysis/ atau evaluation/. Kegagalan membaca satu file mempertahankan identitasnya. Pemindaian terputus membatalkan penentuan dokumen hilang.
3. **Registry dan raw.** Uji upgrade, downgrade, upgrade pada database sekali pakai. Tambahkan pembacaan identitas aktif per dataset untuk rekonsiliasi. Catat run sebelum transaksi per item. Salin ke file sementara, verifikasi hash, terbitkan tanpa menimpa versi lama. Rekam kegagalan sesudah rollback. Periksa file tanpa referensi sebelum retry.
4. **Pipeline dan CLI.** Hubungkan komponen setelah tes per bagian lulus. Uji perubahan pada salinan sementara. Pastikan file gagal validasi tidak dianggap hilang, scan terputus tidak menonaktifkan dokumen dan laporan memisahkan deleted dari discovered. Ganti tes placeholder CLI saat ingest benar-benar berfungsi.

Setiap perubahan menjalankan `uv run pytest -m "not integration"`, `uv run ruff check .` dan `uv run ruff format --check .`. Mulai M2, jalankan juga `uv run pytest -m integration` dengan RAG_TEST_DATABASE_URL khusus pengujian dan periksa jumlah tes yang benar-benar dieksekusi.

### Pembagian tugas subagent untuk FR-01 dan M2

| Urutan | Pemilik dan file | Hasil yang harus diserahkan |
|---|---|---|
| 1A · Konfigurasi dan inventaris | Subagent A · `core/config.py`, `configs/datasets/`, discovery, adapter, ekspor ingestion, CLI lama, skeleton pipeline dan tes terkait | YAML kedua dataset tanpa `adapter`. Satu jalur membuat `SourceDocument` dari file lokal, dengan identitas relatif yang sama untuk inventaris folder dan impor tunggal. Pertahankan urutan, filter rekursi dan penanganan akses. Sediakan validasi overlap sumber dan raw antar-konfigurasi. |
| 1B · Hash dan raw | Subagent B · `ingestion/hashing.py`, `ingestion/storage.py` dan tes komponennya | SHA-256 streaming, salinan sementara dalam penyimpanan raw, verifikasi hash sebelum publikasi, perlindungan terhadap path di luar raw, dan kegagalan yang tidak menimpa versi lama. Uji kegagalan penyalinan dan hash berbeda. |
| 2 · Migrasi dan registry | Subagent C · `models/dataset.py`, revisi Alembic baru, `ingestion/repository.py` dan tes PostgreSQL terkait | Hapus kolom adapter lewat migrasi baru. Pertahankan snapshot dan riwayat lama, uji upgrade dari skema berisi data, downgrade dan upgrade ulang. Sediakan pencatatan run/item, versi, pencarian identitas aktif, dan penolakan relasi lintas dataset atau versi yang salah. |
| 3 · Pipeline dan CLI | Subagent D · `ingestion/pipeline.py`, `rag/cli.py` dan tes pipeline dan CLI setelah serah terima A | Hubungkan impor satu file dan sinkronisasi folder melalui proses per file yang sama. Terapkan satu penulis per dataset, periksa konflik direktori sebelum menulis, catat kegagalan setelah rollback, dan terbitkan laporan yang membedakan file ditemukan dari dokumen dinonaktifkan. |

A dan B berjalan paralel. C mulai setelah kontrak konfigurasi dan perubahan A terintegrasi. D mulai setelah A, B dan C terintegrasi. Lead menyepakati kontrak berikut sebelum pembagian tugas, meninjau setiap diff dan memegang pembaruan dokumentasi. Tiap agen mengembalikan daftar file, hasil tes aktual dan kendala. Pengujian integrasi yang berjalan bersamaan memakai database uji terpisah.

- **Identitas dan cakupan.** Gunakan pasangan `(dataset_id, source_id)` dan path relatif dengan pemisah `/`. Untuk impor tunggal, validasi path berada di sumber dataset. Untuk sinkronisasi, hanya rekonsiliasi dokumen dalam cakupan inventaris yang berhasil dipindai. Catat file yang ditemukan sebelum validasi. Cakupan pembanding mencakup akar sumber dan pengaturan rekursi agar perubahan konfigurasi tidak memicu penonaktifan yang keliru.
- **Transaksi dan penyimpanan.** Pipeline mengendalikan batas transaksi, repository menjalankan operasi database. Catat run sebelum transaksi per item. Salin dan verifikasi raw sebelum versi dicatat siap. Jika hasil commit tidak pasti, periksa referensi database sebelum membersihkan file final. Retry harus dapat melanjutkan tanpa menimpa versi lama atau menambah versi duplikat.
- **Penerimaan.** Lead menguji FR-01 dengan dua konfigurasi tanpa adapter, direktori sumber dan raw yang tumpang tindih, serta hasil inventaris dan validasi yang setara. Untuk FR-02, uji impor awal, pengulangan, revisi, penonaktifan, aktivasi kembali, dua identitas dengan isi sama, serta kegagalan scan, salin, hash dan transaksi. Jalankan tes integrasi pada PostgreSQL 16 terisolasi dan cek bahwa tes benar-benar berjalan. Parsing dan pengujian hasil pencarian mengikuti milestone masing-masing.

**Hasil verifikasi M2.** 146 tes non-integrasi dan 23 tes integrasi PostgreSQL 16 lulus. Uji CLI dengan dua dataset sintetis memverifikasi impor, pengulangan, revisi, penonaktifan, aktivasi kembali dan isolasi dataset. Uji integrasi juga mencakup upgrade dari skema lama, kegagalan pemindaian, kegagalan transaksi dan penolakan penulis kedua untuk dataset yang sama.

**Hasil verifikasi M3.** `docling-slim` (dengan RapidOCR lokal, `enable_remote_services=False`) dipilih melalui E01 sebagai satu alat pembaca untuk PDF, DOCX, Markdown, dan TXT via `parse_document()`. Implementasi mencakup normalisasi NFC dengan `span_map`, quality gate `PASS`/`REVIEW`/`FAILED`, migrasi Alembic `0003_parsing_norm_schema`, `ParsingRepository`, `PreparationPipeline`, serta CLI `rag prepare` dan `rag revalidate` (lihat [laporan M3](docs/milestones/M3.md)). 311 tes non-integrasi, `ruff check .`, dan `ruff format --check .` lulus; 29 tes integrasi PostgreSQL 16 belum dijalankan pada sesi ini karena Docker/PostgreSQL sedang offline.

## Keputusan rilis

- **R1.** Usulan 100 pertanyaan terverifikasi, 60 pengembangan termasuk 30 awal dan 40 uji akhir terkunci. Kelompokkan pertanyaan dengan bukti sama sebelum membagi data. Bekukan konfigurasi dan ambang sebelum membuka uji akhir. Target sementara berupa pelestarian bukti ≥95%, Recall@10 ≥0,85 dan MRR@10 ≥0,70. Laporkan juga Recall@5, Complete evidence@10, penyebut, kegagalan, p50/p95, memori, ukuran dan waktu pembangunan indeks. Pisahkan skor menyeluruh dari subset dengan bukti lengkap di indeks. Pemilik produk menilai fungsi, kualitas dan biaya secara terpisah.
- **R2 · M7–M8, FR-10–16.** Setelah keputusan lanjut R1, pilih snapshot dan metode, susun konteks sesuai anggaran token, uji bukti kurang atau konflik, lalu tambahkan generator dan verifikasi klaim. Bandingkan konteks acuan dengan retrieval nyata. Uji keenam status PRD, kegagalan layanan dan sitasi fiktif. Blokir rilis jika sumber bocor atau sitasi dibuat-buat.
- **R3 · M9.** Gunakan anotasi independen domain kedua. Ukur konfigurasi tetap, biaya adaptasi, hasil sesudah adaptasi dan regresi JOSS.
- **R4.** Rancang API dan UI setelah aturan akses, isolasi koleksi dan cara membuka sumber disepakati. Uji otorisasi pencarian, jawaban dan akses dokumen asli.

Pemilik data menetapkan hak akses, identitas lintas ekspor dan koleksi kedua. Evaluator menetapkan bahasa, pedoman anotasi dan reviewer. Engineering mencatat perangkat dan menguji alat pembaca yang disepakati serta model. Pemilik produk menetapkan batas biaya dan latensi sebelum pengujian akhir.
