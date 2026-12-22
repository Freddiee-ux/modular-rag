# Rincian kebutuhan fungsional Modular RAG
**Lampiran PRD v0.1 · R1 Retrieval MVP · Draf untuk review**

Sembilan kebutuhan utama mengikuti bagian 4 PRD. Rincian, aturan penanganan kesalahan, dan contoh uji di bawah merupakan usulan untuk ditinjau. Seluruh contoh bersifat ilustratif. Belum ada hasil benchmark.

**Cara membaca.** FR-01 hingga FR-05 menyiapkan bukti. FR-06 mencarinya. FR-07 dan FR-08 mengukur dan menjelaskan hasil. FR-09 memeriksa apakah koleksi lain dapat menggunakan alur yang sama. Evaluator FR-07 perlu disiapkan sejak awal dengan data uji buatan.

## FR-01 — Memuat dataset melalui konfigurasi dan adapter

Operator memilih koleksi, lokasi, adapter, dan format. Sistem menghasilkan daftar input untuk satu proses ingestion.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-01.1 | Validasi konfigurasi | Periksa ID koleksi, direktori, dan adapter sebelum membaca dokumen. | Lokasi tidak dapat diakses menghentikan proses dengan alasan yang jelas. Indeks aktif tetap tersedia. |
| FR-01.2 | Inventarisasi | Daftar semua file dalam cakupan dan catat format serta lokasi relatif. | PDF digital dan TXT terdaftar. File lain dalam cakupan dilaporkan sebagai tidak didukung. |
| FR-01.3 | Pemetaan metadata | Adapter generik mengisi atribut umum. Adapter JOSS dapat menambahkan DOI atau nama jurnal. | Dokumen tanpa atribut akademik tetap dapat diproses. |
| FR-01.4 | Isolasi koleksi | Gunakan ID dataset bersama identitas sumber dalam setiap hasil. | Dua koleksi dengan nama file identik tetap memiliki sumber terpisah. |

## FR-02 — Mengelola identitas dan versi dokumen

Operator menjalankan ingestion ulang. Sistem membandingkan daftar input dengan versi terakhir dan mencatat dokumen baru, tetap, berubah, atau dihapus.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-02.1 | Identitas stabil | Gunakan ID sumber jika tersedia. Jika tidak, usulannya memakai lokasi relatif dalam dataset. Hash isi menandai perubahan. | Dua file berbeda dengan isi sama tetap dapat ditelusuri. Keduanya ditandai sebagai calon duplikat. |
| FR-02.2 | Input tetap | Gunakan kembali hasil yang versi input dan konfigurasinya cocok. | Dua eksekusi identik menghasilkan jumlah dokumen dan chunk aktif yang sama. |
| FR-02.3 | Revisi | Pertahankan ID logis saat isi di lokasi yang sama berubah. Beri versi baru dan bangun ulang hasil turunannya. | Setelah aktivasi, pencarian hanya menemukan versi baru. Laporan lama masih merujuk versi sebelumnya. |
| FR-02.4 | Penghapusan dan kegagalan | Tentukan penghapusan hanya dari inventaris lengkap. Aktifkan indeks baru setelah pemeriksaan selesai. | File yang dihapus hilang dari indeks baru. Jika pembacaan direktori gagal, sistem tidak menganggap semua file sudah dihapus. |

## FR-03 — Membandingkan parser

Evaluator memilih sampel PDF dan bukti acuan di dokumen asli. Sistem menghasilkan dua hasil ekstraksi yang dapat diperiksa berdampingan.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-03.1 | Kontrol sampel | Jalankan PyMuPDF dan Docling pada daftar versi file yang identik. | Setiap dokumen mempunyai status untuk kedua parser, termasuk saat salah satunya gagal. |
| FR-03.2 | Struktur hasil | Pertahankan teks asli hasil ekstraksi, halaman, posisi atau urutan blok, dan jenis elemen yang tersedia. | Pada PDF dua kolom, evaluator dapat memeriksa apakah paragraf dibaca berurutan. |
| FR-03.3 | Kelengkapan bukti | Cocokkan kutipan acuan dengan hasil masing-masing parser. Tandai kecocokan meragukan untuk tinjauan manual. | Jika angka pada tabel hilang tetapi parser selesai, status eksekusi sukses tetap disertai catatan bukti hilang. |
| FR-03.4 | Perbandingan biaya dan kegagalan | Catat waktu per file, halaman kosong, dan alasan gagal. Jangan mengganti parser diam-diam. | PDF hasil pindai tanpa lapisan teks ditandai untuk ditinjau. Dokumen lain tetap diproses. |

## FR-04 — Menormalisasi dan memvalidasi

Data engineer memeriksa perubahan dari hasil ekstraksi ke teks bersih dan menentukan kelayakan dokumen untuk diindeks.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-04.1 | Normalisasi terkendali | Seragamkan spasi dan pemenggalan baris sambil mempertahankan teks mentah, versi aturan, dan pemetaan sumber. | Nilai 0,05, satuan m³/s, tanda minus, dan kode AB-12 tidak rusak pada sampel uji. |
| FR-04.2 | Pemeriksaan kualitas | Periksa teks kosong, pengulangan, karakter rusak, dan lokasi sumber yang hilang. Kalibrasikan ambang pada sampel. | Setiap peringatan menyebut pemeriksaan yang memicunya dan lokasi jika tersedia. |
| FR-04.3 | Keputusan dokumen | Berikan tepat satu status akhir per input pada jalur ingestion yang dipilih. PASS masuk indeks, REVIEW menunggu pemeriksaan, FAILED memerlukan perbaikan. | Dari 10 input dengan 7 PASS, 2 REVIEW, dan 1 FAILED, hanya 7 dokumen yang dapat menyumbang chunk. |
| FR-04.4 | Pemrosesan ulang | Simpan hasil pemeriksaan dan alasan koreksi. Jalankan kembali validasi setelah koreksi. | Dokumen REVIEW hanya masuk indeks setelah lolos validasi ulang. Riwayat sebelumnya tetap terbaca. |

## FR-05 — Mengganti strategi chunking

Peneliti memilih dokumen tervalidasi, strategi, batas token, overlap, dan tokenizer. Sistem menghasilkan kumpulan chunk berversi.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-05.1 | Pertukaran strategi | Jalankan fixed-token dan recursive pada versi teks bersih yang sama. | Pergantian strategi menghasilkan kumpulan chunk terpisah tanpa menjalankan parser ulang. |
| FR-05.2 | Batas input | Periksa ukuran positif, overlap lebih kecil dari ukuran chunk, dan batas encoder termasuk prefix serta token khusus. | Overlap sebesar ukuran chunk ditolak. Input terlalu panjang ditandai atau dipecah ulang sebelum encoding. |
| FR-05.3 | Pelacakan sumber | Catat ID versi dokumen, rentang teks asal, urutan, halaman jika tersedia, dan jumlah token. | Chunk yang melintasi halaman dapat dirunut ke kedua bagian sumber. |
| FR-05.4 | Cakupan bukti | Periksa teks yang terlewat dan bukti yang terpecah. Bedakan bukti lengkap dalam satu chunk dan bukti yang membutuhkan beberapa chunk. | Kutipan di batas dua chunk tidak dianggap hilang jika seluruh rentangnya masih dapat dipulihkan. |

## FR-06 — Menjalankan BM25 dan dense retrieval

Evaluator menjalankan pertanyaan tunggal atau sekumpulan pertanyaan pada indeks tertentu dan menerima hasil berperingkat.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-06.1 | Kesetaraan masukan | Bangun kedua indeks dari daftar ID chunk yang sama dan periksa pemetaan ke teks asal. | Jika satu embedding gagal dibuat, perbandingan ditandai tidak lengkap dan ID yang hilang dilaporkan. |
| FR-06.2 | Pencarian independen | Izinkan BM25 tanpa model embedding dan dense tanpa indeks BM25. Cocokkan model query dengan versi model indeks. | BM25 tetap berfungsi ketika model dense tidak tersedia. Indeks dense yang tidak kompatibel ditolak dengan alasan. |
| FR-06.3 | Penyajian hasil | Tampilkan ID pertanyaan, metode, peringkat, skor asli, teks, sumber, versi, dan durasi. Tetapkan urutan stabil untuk skor seri. | Jika K lebih besar dari jumlah kandidat, kembalikan kandidat yang tersedia tanpa menggandakan hasil. |
| FR-06.4 | Kondisi kosong | Bedakan input tidak valid, indeks tidak tersedia, dan pencarian sah tanpa kandidat. | Query kosong ditolak. Hasil kosong yang sah tercatat sebagai nol kandidat. Skor mentah antar-metode tidak dibandingkan langsung. |

## FR-07 — Mengukur hasil terhadap bukti acuan

Anotator menyiapkan acuan pada sumber asli. Evaluator memetakan hasil pencarian ke bukti dan memperoleh laporan per pertanyaan, kategori, dan keseluruhan.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-07.1 | Validasi anotasi | Periksa ID pertanyaan, versi sumber, kategori, status dapat dijawab, dan kelompok fakta wajib beserta alternatifnya. | Pertanyaan berlabel dapat dijawab tanpa bukti acuan ditandai tidak valid dan dilaporkan sebelum penilaian. |
| FR-07.2 | Pencocokan bukti | Hitung tiap fakta wajib sekali. Gabungkan rentang dari top-K jika secara bersama mencakup bukti lengkap. Catat kasus ambigu untuk pemeriksaan. | Dua chunk overlap yang mendukung fakta A tidak menggantikan fakta B. Kutipan alternatif yang valid boleh menggantikan bukti A. |
| FR-07.3 | Metrik | Hitung Recall@5, Recall@10, MRR@10, cakupan seluruh bukti pada 10 hasil, serta pelestarian bukti setelah ekstraksi dan normalisasi. | Uji contoh hitungan di bawah. Laporkan jumlah pertanyaan yang masuk setiap penyebut. |
| FR-07.4 | Diagnosis | Pisahkan skor seluruh pertanyaan yang dapat dijawab dan subset yang semua bukti wajibnya tersedia di indeks. Catat bukti yang hilang pada tiap tahap. | Bukti yang hilang saat parsing tetap menurunkan skor keseluruhan. Pertanyaan tanpa jawaban dilaporkan terpisah dari metrik ranking. |

## FR-08 — Membandingkan eksperimen

Peneliti memilih dua ID eksperimen. Sistem membaca hasil tersimpan dan menunjukkan perbedaan konfigurasi, kualitas, biaya, serta pertanyaan yang berubah.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-08.1 | Identitas eksperimen | Simpan snapshot corpus, versi anotasi, parameter, model, versi kode, perangkat, status, dan hasil per query. | Eksperimen lama masih dapat dibuka setelah konfigurasi default berubah. |
| FR-08.2 | Kelayakan perbandingan | Periksa kesamaan corpus, query, anotasi, dan definisi metrik. Tampilkan variabel yang sengaja diubah. | Dua parser dengan input sama dapat dibandingkan. Jika corpus berubah, laporan memberi peringatan dan tidak mengaitkan selisih hanya pada parser. |
| FR-08.3 | Analisis perubahan | Tampilkan nilai awal, nilai baru, selisih, dan daftar pertanyaan yang membaik, tetap, atau memburuk untuk metrik terpilih. | Evaluator dapat membuka peringkat dan kutipan dua run tanpa memuat model. Pertanyaan yang hilang ditandai terpisah. |
| FR-08.4 | Biaya dan kelengkapan | Laporkan latency p50/p95, waktu indexing, ukuran indeks, penggunaan memori dan jumlah gagal bila tersedia. | Run terputus tidak diberi label lengkap. Pengukuran yang tidak tersedia ditulis sebagai tidak diukur. |

## FR-09 — Menguji penggunaan ulang di luar JOSS

Operator memakai adapter generik untuk koleksi kecil kedua yang formatnya sudah didukung. Evaluator memeriksa jalur lengkap dan mengulang uji JOSS.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-09.1 | Pilih koleksi pembanding | Gunakan dokumen nonakademik tanpa DOI atau metadata jurnal. Siapkan pertanyaan dengan kutipan yang diketahui. | Satu panduan dengan kode unik dapat digunakan untuk memeriksa pelacakan sumber. |
| FR-09.2 | Bekukan komponen | Ganti hanya identitas dataset, lokasi, mapping masukan, dan acuan. Catat setiap perubahan lain. | Koleksi kedua dapat diproses hingga pencarian dengan versi kode inti yang sama. |
| FR-09.3 | Periksa hasil dan isolasi | Jalankan kedua metode pada koleksi kedua. Periksa sumber dan posisi bukti acuan. | Query koleksi B tidak menampilkan dokumen JOSS. Kegagalan menemukan bukti dicatat terpisah dari kegagalan menjalankan pipeline. |
| FR-09.4 | Regresi | Jalankan kembali kasus JOSS dengan snapshot dan konfigurasi semula. | Tidak ada sumber B pada hasil JOSS. Selisih hasil dijelaskan sebelum uji kompatibilitas ditutup. |

## Contoh uji lintas modul

Misalkan pertanyaan tentang prosedur pengajuan membutuhkan dua fakta dari panduan, yaitu dokumen wajib (A) dan batas waktu (B). Hasil peringkat 1 tidak relevan. Peringkat 2 dan 3 masing-masing memuat A secara lengkap. Peringkat 7 memuat B. Hasil lain tidak relevan.

| Ukuran | Nilai yang diharapkan | Alasan |
|---|---:|---|
| Recall@5 | 0,50 | Hanya A ditemukan dari dua fakta wajib |
| Recall@10 | 1,00 | A dan B ditemukan |
| Reciprocal rank@10 | 0,50 | Bukti lengkap pertama muncul pada peringkat 2 |
| Semua bukti tersedia pada 10 hasil | Ya | Kedua fakta terwakili |

MRR@10 adalah rata-rata reciprocal rank seluruh pertanyaan yang dapat dijawab. Jika satu fakta baru lengkap setelah beberapa chunk digabungkan, usulannya memakai peringkat saat fakta pertama kali lengkap dan mendokumentasikan konvensi tersebut dalam laporan.

**Uji kegagalan.** Jika B hilang saat parsing, Recall@10 pertanyaan ini menjadi 0,50 meskipun retriever menemukan A. Simpan jejak pertama hilangnya B. Jika B ada dalam indeks pada peringkat 17, nilai Recall@10 tetap 0,50, tetapi tindakan perbaikannya berbeda. Simpan minimal 20 kandidat ketika menganalisis peringkat 11–20.

## Keputusan sebelum implementasi

1. **Identitas sumber.** Jika tidak ada ID stabil dan nama file berubah, usulan awal memperlakukannya sebagai penghapusan dan penambahan. Tinjau apakah riwayat lintas nama file diperlukan.
2. **Bukti terpecah.** Sepakati aturan penggabungan rentang dan pemeriksaan manual untuk tabel, parafrasa, atau hasil ekstraksi yang ambigu.
3. **Dataset kedua.** Pilih format dan bahasa yang relevan dengan penggunaan akhir. Uji R1 hanya memeriksa kompatibilitas teknis. Penilaian kualitas lintas domain tetap di R3.
4. **Kelulusan.** Laporkan terpisah kelulusan fungsi, pencapaian ambang kualitas, serta batas validasi. Ambang awal dalam PRD masih perlu dikalibrasi pada data pengembangan.

