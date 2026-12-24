# Rincian kebutuhan fungsional Modular RAG

**[PRD v0.3](PRD.md) · R1 Retrieval MVP · Kriteria penerimaan**

Satu deployment melayani satu aplikasi. Setiap dataset mengelompokkan dokumen dalam aplikasi itu. Satu pipeline membaca semua dataset dengan aturan yang sama. JOSS hanya digunakan sebagai data uji. Bagian ini menetapkan target produk. Status implementasi tercatat di [README](README.md).

**Cara membaca.** FR-01 hingga FR-05 menyiapkan bukti. FR-06 mencarinya. FR-07 dan FR-08 mengukur dan menjelaskan hasil. FR-09 memeriksa apakah koleksi lain dapat menggunakan alur yang sama. Evaluator FR-07 perlu disiapkan sejak awal dengan data uji buatan.

## FR-01 — Mendata file dalam dataset

Operator memilih dataset dan satu file atau folder sumber. Untuk format yang didukung, menambah dataset cukup dengan konfigurasi.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-01.1 | Validasi konfigurasi | Periksa ID dataset, format, dan lokasi. Saat pemindaian, cek akses dan cegah folder raw masuk ke sumber dataset mana pun. | Konfigurasi tanpa pilihan adapter diterima. Folder yang tidak dapat dipindai membatalkan sinkronisasi. Indeks aktif tetap tersedia. |
| FR-01.2 | Inventaris | Daftar file secara terurut dan catat lokasi relatifnya. Format awal meliputi PDF, DOCX, Markdown dan TXT. | File kosong dan format yang ditolak tetap terdaftar dengan alasan penolakan. Pemindaian ulang memberi urutan sama. |
| FR-01.3 | Metadata umum | Catat dataset_id, source_id, nama, lokasi, ekstensi dan ukuran. Metadata tambahan bersifat opsional. | Salinan file yang sama di dua dataset menghasilkan atribut file yang sama. Mengganti nama dataset tidak mengubah pembaca, jenis dokumen, atau aturan validasi. |
| FR-01.4 | Isolasi koleksi | Gunakan ID dataset bersama identitas sumber dalam setiap hasil. | Dua koleksi dengan nama file identik tetap memiliki sumber terpisah. |

## FR-02 — Mengelola identitas dan versi dokumen

Operator menjalankan ingestion ulang. Sistem membandingkan daftar input dengan versi terakhir dan mencatat dokumen baru, tetap, berubah, atau dihapus.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-02.1 | Identitas stabil | Gunakan ID sumber jika tersedia. Jika tidak, usulannya memakai lokasi relatif dalam dataset. Hash isi menandai perubahan. | Dua file berbeda dengan isi sama tetap dapat ditelusuri. Keduanya ditandai sebagai calon duplikat. |
| FR-02.2 | Input tetap | Gunakan kembali hasil yang versi input dan konfigurasinya cocok. | Dua eksekusi identik menghasilkan jumlah dokumen dan chunk aktif yang sama. |
| FR-02.3 | Revisi | Pertahankan ID logis saat isi di lokasi yang sama berubah. Beri versi baru dan bangun ulang hasil turunannya. | Setelah aktivasi, pencarian hanya menemukan versi baru. Laporan lama masih merujuk versi sebelumnya. |
| FR-02.4 | Sinkronisasi folder | Tandai dokumen hilang hanya setelah inventaris lengkap untuk dataset dan cakupan yang sama. Pertahankan versi lama hingga penggantinya siap. | Pemindaian terputus atau file gagal validasi tidak memicu penghapusan keliru. |
| FR-02.5 | Impor satu file | Gunakan proses validasi, hashing dan penyimpanan yang sama untuk file tunggal dan setiap file dalam folder. | Impor satu file tidak menonaktifkan file lain. Catatan eksekusi, dokumen dan versi harus sesuai satu sama lain. |

## FR-03 — Membaca semua format dengan satu alat

PDF, DOCX, Markdown dan TXT melewati fungsi `parse_document()` yang sama. Alat pembaca belum dipilih. Ukur hasilnya terhadap dokumen asli dan catat keterbatasan per format.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-03.1 | Satu alat pembaca | Proses satu sampel berizin dari setiap format dengan alat dan versi yang sama. | Catatan pengujian menunjukkan alat yang sama pada keempat format. Format yang belum tersedia atau gagal dibaca dilaporkan dan belum dinyatakan lulus. |
| FR-03.2 | Struktur hasil | Pertahankan teks asli hasil ekstraksi, halaman, posisi atau urutan blok, dan jenis elemen yang tersedia. | Pada PDF dua kolom, evaluator dapat memeriksa apakah paragraf dibaca berurutan. |
| FR-03.3 | Kelengkapan bukti | Cocokkan kutipan acuan dengan hasil ekstraksi. Tandai kecocokan meragukan untuk tinjauan manual. | Jika angka pada tabel hilang tetapi parser selesai, status eksekusi sukses tetap disertai catatan bukti hilang. |
| FR-03.4 | Kegagalan | Catat waktu per file, bagian kosong dan alasan gagal. Jangan beralih ke alat lain secara otomatis. | Jika sebuah file tidak dapat dibaca, laporkan kegagalan dan lanjutkan ke file berikutnya. |
| FR-03.5 | Informasi visual | Periksa apakah informasi acuan pada gambar atau tangkapan layar muncul dalam hasil pembacaan. | Jika informasi tidak terbaca, catat lokasi dan keterbatasannya. Jangan membuat jawaban dari bukti yang hilang. |

## FR-04 — Menormalisasi dan memvalidasi

Data engineer memeriksa perubahan dari hasil ekstraksi ke teks bersih dan menentukan kelayakan dokumen untuk diindeks.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-04.1 | Normalisasi terkendali | Seragamkan spasi dan pemenggalan baris sambil mempertahankan teks mentah, versi aturan, dan pemetaan sumber. | Nilai 0,05, satuan m³/s, tanda minus, dan kode AB-12 tidak rusak pada sampel uji. |
| FR-04.2 | Pemeriksaan kualitas | Periksa teks kosong, pengulangan, karakter rusak, dan lokasi sumber yang hilang. Kalibrasikan ambang pada sampel. | Setiap peringatan menyebut pemeriksaan yang memicunya dan lokasi jika tersedia. |
| FR-04.3 | Keputusan dokumen | Berikan tepat satu status akhir per input pada jalur ingestion yang dipilih. PASS masuk indeks, REVIEW menunggu pemeriksaan, FAILED memerlukan perbaikan. | Dari 10 input dengan 7 PASS, 2 REVIEW, dan 1 FAILED, hanya 7 dokumen yang dapat menyumbang chunk. |
| FR-04.4 | Pemrosesan ulang | Simpan hasil pemeriksaan dan alasan koreksi. Jalankan kembali validasi setelah koreksi. | Dokumen REVIEW hanya masuk indeks setelah lolos validasi ulang. Riwayat sebelumnya tetap terbaca. |

## FR-05 — Membagi teks dan melacak rentang sumber

Peneliti memilih dokumen tervalidasi, batas token, overlap, dan tokenizer. Sistem menjalankan recursive dan menghasilkan kumpulan chunk berversi.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-05.1 | Konfigurasi chunking | Jalankan recursive pada versi teks bersih yang tersimpan. | Konfigurasi identik memakai kembali ID chunk. Perubahan parameter menghasilkan kumpulan terpisah tanpa parsing ulang. |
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
| FR-06.5 | Cakupan pencarian | R1 menerima satu dataset per pencarian. Terapkan cakupan yang sama pada BM25, pgvector, hasil dan sitasi. | Jika teks dan nama file identik di A dan B, pencarian A hanya mengembalikan sumber A. ID tidak dikenal ditolak tanpa memperluas pencarian. |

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
| FR-08.2 | Kelayakan perbandingan | Periksa kesamaan corpus, query, anotasi, dan definisi metrik. Tampilkan variabel yang sengaja diubah. | Dua strategi chunking dapat dibandingkan pada teks hasil ekstraksi yang sama. Jika corpus berubah, laporan memperingatkan bahwa hasil tidak setara. |
| FR-08.3 | Analisis perubahan | Tampilkan nilai awal, nilai baru, selisih, dan daftar pertanyaan yang membaik, tetap, atau memburuk untuk metrik terpilih. | Evaluator dapat membuka peringkat dan kutipan dua run tanpa memuat model. Pertanyaan yang hilang ditandai terpisah. |
| FR-08.4 | Biaya dan kelengkapan | Laporkan latency p50/p95, waktu indexing, ukuran indeks, penggunaan memori dan jumlah gagal bila tersedia. | Run terputus tidak diberi label lengkap. Pengukuran yang tidak tersedia ditulis sebagai tidak diukur. |

## FR-09 — Menguji pipeline yang sama pada dua dataset

Evaluator menyiapkan dataset A dan B yang berbeda struktur foldernya. Salah satunya dapat berupa data uji JOSS.

| ID | Aspek | Perilaku yang diusulkan | Contoh uji penerimaan |
|---|---|---|---|
| FR-09.1 | Dataset pembanding | Siapkan file dengan format yang didukung dan pertanyaan dengan kutipan acuan. | Satu panduan dengan kode unik dapat digunakan untuk memeriksa pelacakan sumber. |
| FR-09.2 | Uji tanpa perubahan kode | Ubah hanya konfigurasi sumber, identitas dataset dan data acuan. Ulangi dengan ID dataset lain. | Kedua dataset melewati fungsi yang sama tanpa modul khusus atau ketergantungan pada nama dataset. |
| FR-09.3 | Isolasi | Jalankan kedua metode pada B. Periksa sumber dan posisi bukti acuan. | Hasil B tidak memuat sumber A. Bedakan hasil kosong dari kegagalan pencarian. |
| FR-09.4 | Regresi | Ulangi A dengan konfigurasi dan snapshot semula setelah B diproses. | Tidak ada sumber B pada hasil A. Selisih hasil dijelaskan sebelum uji ditutup. |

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
