# PRD — Modular RAG

**Versi 0.1 · 21 Desember 2026 · Draf untuk ditinjau sebelum pengembangan**

| Keputusan | Status |
|---|---|
| Arsitektur Modular RAG dengan JOSS sebagai dataset pilot | Dipilih |
| Rilis pertama berupa mesin pencarian bukti yang dapat dievaluasi melalui CLI | Usulan |
| Format awal, dataset pembanding, target kualitas, dan anggaran komputasi | Perlu ditinjau |

## 1. Masalah dan tujuan

Pada proyek sebelumnya, tim kesulitan memastikan kelengkapan hasil parsing, menjelaskan kegagalan retrieval, dan menilai manfaat setiap tempat penyimpanan data. Karena dataset tujuan berbeda dari JOSS, optimasi khusus untuk struktur paper berisiko mempersulit penggunaan ulang.

**Tujuan produk** adalah memungkinkan tim memasukkan koleksi dokumen baru, mencari bukti yang relevan, dan mengukur kualitasnya dengan prosedur yang sama. Setiap hasil harus dapat ditelusuri hingga ke bagian dokumen asli.

**Pertanyaan utama saat meninjau MVP** adalah apakah tim bisa menjelaskan di tahap mana bukti hilang dan mengulang pengujian setelah memperbaiki tahap tersebut.

## 2. Pengguna dan alur utama

| Pengguna | Kebutuhan | Hasil yang dapat diperiksa |
|---|---|---|
| Data engineer | Memproses koleksi baru dan mengulang proses saat file berubah | Daftar dokumen, status, versi, dan alasan kegagalan |
| Peneliti atau evaluator | Membandingkan metode pada pertanyaan dan sumber yang sama | Metrik per kategori, hasil per pertanyaan, dan perubahan peringkat |
| Pengembang aplikasi | Menggunakan hasil retrieval untuk menyusun jawaban pada rilis berikutnya | Potongan teks, peringkat, identitas dokumen, dan lokasi sumber |

### Skenario demo rilis pertama

1. Operator memilih koleksi dan menjalankan ingestion. Laporan menunjukkan dokumen yang lolos, perlu diperiksa, atau gagal.
2. Evaluator mengajukan pertanyaan dan melihat hasil BM25 serta dense retrieval berdampingan dalam laporan.
3. Evaluator membuka sumber dari hasil pencarian dan mencocokkannya dengan bukti acuan.
4. Jika bukti tidak muncul, evaluator memeriksa hasil ekstraksi, normalisasi, chunk, keanggotaan indeks, dan peringkat kandidat.
5. Operator mengganti satu parameter lalu mengulang eksperimen. Laporan menunjukkan pertanyaan yang membaik, memburuk, atau tetap.

## 3. Batas rilis

| Rilis | Cakupan | Keputusan yang ingin diambil |
|---|---|---|
| R1 — Retrieval MVP | Profiling, anotasi, parsing, validasi, chunking, BM25, dense retrieval, pelacakan dan laporan | Apakah pencarian bukti dapat diukur, diulang, dan didiagnosis? |
| R2 — Optimasi dan generation | Eksperimen terarah, penyusunan konteks, LLM, sitasi, respons saat bukti kurang | Apakah jawaban benar dan didukung sumber? |
| R3 — Validasi lintas dataset | Uji dengan konfigurasi tetap, uji adaptasi, regresi JOSS, validasi dataset asli saat tersedia | Seberapa besar perubahan kode, kualitas, dan biaya ketika domain berganti? |
| R4 — Aplikasi | API, antarmuka pencarian dan percakapan, tampilan sumber | Apakah pengguna dapat memeriksa jawaban dan sumber secara mandiri? |

**Batas R1.** Usulan awal mencakup PDF digital yang memiliki lapisan teks dan masukan teks biasa untuk pengujian. Sprint 0 memverifikasi format JOSS yang tersedia. PDF hasil pindai, interpretasi gambar, dan rekonstruksi tabel kompleks dicatat sebagai keterbatasan jika belum didukung. R1 tidak mencakup chatbot, layanan basis data terpisah, agent, GraphRAG, atau fine-tuning.

## 4. Kebutuhan fungsional R1

Semua kebutuhan berikut wajib lulus untuk menyatakan fitur R1 selesai.

| ID | Kebutuhan | Uji penerimaan |
|---|---|---|
| FR-01 | Memuat dataset lewat konfigurasi dan adapter | Koleksi tanpa DOI, nama jurnal, atau struktur direktori JOSS dapat diproses dengan adapter generik. |
| FR-02 | Mengelola identitas dan versi dokumen | Menjalankan ulang input yang sama tidak menggandakan hasil. Setelah indeks dibangun ulang, dokumen yang dihapus atau diganti tidak muncul sebagai versi aktif. |
| FR-03 | Membandingkan parser | Dua parser dijalankan pada sampel PDF yang sama. Teks, urutan blok, lokasi sumber, dan kegagalan dapat diperiksa. |
| FR-04 | Menormalisasi dan memvalidasi | Hasil ekstraksi asli tetap tersedia. Jumlah dokumen lolos, perlu ditinjau, dan gagal sama dengan jumlah input. Hanya dokumen yang lolos masuk indeks aktif. |
| FR-05 | Mengganti strategi chunking | Fixed-token dan recursive dapat diuji tanpa parsing ulang. Setiap chunk menunjuk ke versi dokumen dan lokasi asal. Input yang terlalu panjang terdeteksi sebelum encoding. |
| FR-06 | Menjalankan dua baseline | BM25 dan dense retrieval dapat dijalankan terpisah pada kumpulan chunk yang sama. Setiap hasil menampilkan peringkat, skor, teks, dan sumber. |
| FR-07 | Mengevaluasi hasil | Evaluator menghitung metrik dari bukti acuan dan menampilkan hasil per pertanyaan. Penghitungan diuji dengan contoh yang dihitung manual. |
| FR-08 | Membandingkan eksperimen | Dua run dapat dibandingkan tanpa menjalankan ulang model. Laporan menandai perbedaan corpus, versi anotasi, atau konfigurasi yang memengaruhi perbandingan. |
| FR-09 | Menguji penggunaan ulang sejak awal | Koleksi kecil di luar JOSS dengan format yang didukung dapat melewati ingestion hingga retrieval tanpa perubahan kode inti. |

### Kontrak data minimum

| Objek | Informasi yang dipertahankan |
|---|---|
| Dokumen | Dataset, ID stabil, versi, hash isi, lokasi asli, format, metadata opsional |
| Blok teks | ID blok, urutan, teks, halaman atau penanda lokasi yang sesuai |
| Chunk | ID, versi dokumen, rentang sumber, teks, jumlah token, konfigurasi chunking |
| Hasil retrieval | ID pertanyaan, ID chunk, metode, peringkat, skor, durasi |
| Eksperimen | ID run, versi corpus dan anotasi, konfigurasi, versi kode dan model, lingkungan, metrik, kegagalan |

Aturan khusus JOSS berada di adapter. Saat dataset berganti, tim boleh mengubah mapping metadata, konfigurasi, dan anotasi. Setiap perubahan pada logika inti harus dicatat beserta alasannya.

## 5. Desain evaluasi

### Bukti acuan

- Ambil sampel awal 30–50 dokumen JOSS yang mewakili variasi panjang, struktur, dan kualitas ekstraksi. Catat juga ukuran corpus pencarian agar hasil pada sampel tidak dianggap mewakili seluruh koleksi.
- Usulkan 100 pertanyaan terverifikasi. Gunakan 60 untuk pengembangan, termasuk 30 untuk uji awal, dan simpan 40 untuk pengujian akhir. Pisahkan kelompok pertanyaan yang berasal dari bukti yang sama agar tidak bocor antarkelompok.
- Sertakan pertanyaan faktual, parafrasa, istilah teknis, angka, lintas bagian, lintas dokumen, dan pertanyaan yang tidak terjawab dari corpus.
- Anotator menandai kutipan atau rentang pada dokumen asli, versi, lokasi, dan bukti alternatif yang setara. ID chunk dapat berubah setiap eksperimen.
- Untuk pertanyaan yang memerlukan beberapa fakta, tandai setiap fakta wajib sebagai kelompok bukti tersendiri. Beberapa chunk yang mengulang fakta yang sama hanya dihitung sekali.

### Metrik dan aturan keputusan

| Ukuran | Cara membaca hasil |
|---|---|
| Kelengkapan ekstraksi | Proporsi bukti acuan yang masih dapat ditemukan setelah parsing dan normalisasi |
| Recall@5 dan Recall@10 | Rata-rata proporsi kelompok bukti wajib yang ditemukan pada K hasil pertama per pertanyaan |
| MRR@10 | Rata-rata kebalikan peringkat bukti relevan pertama. Beri nilai nol jika tidak ditemukan dalam 10 hasil. |
| Cakupan seluruh bukti | Proporsi pertanyaan dengan semua bukti wajib tersedia pada 10 hasil pertama |
| Biaya operasi | Latency p50 dan p95, waktu membangun indeks, ukuran indeks, dan memori pada perangkat yang dicatat |

Hitung metrik ranking hanya untuk pertanyaan yang memiliki jawaban. Pertanyaan dengan bukti yang hilang saat parsing tetap masuk dalam evaluasi menyeluruh dan mendapat nilai nol jika tidak ada bukti yang ditemukan. Laporkan juga skor untuk subset yang buktinya tersedia di indeks agar sumber kegagalan terlihat.

Untuk pertanyaan tanpa jawaban, simpan kandidat yang berpotensi menyesatkan. Uji kemampuan menolak menjawab pada R2. Hasil pencarian kosong saja belum cukup untuk menilai kemampuan tersebut.

**Usulan ambang untuk melanjutkan ke generation** adalah pelestarian bukti minimal 95%, Recall@10 minimal 0,85 dan MRR@10 minimal 0,70. Angka ini belum divalidasi. Tinjau menggunakan data pengembangan dan tetapkan sebelum membuka data uji. Jika target gagal, prioritaskan kategori kegagalan terbesar dan dokumentasikan hasilnya.

### Diagnosis dan pemilihan eksperimen

| Temuan | Tindakan pertama |
|---|---|
| Bukti ada di sumber tetapi hilang di teks hasil ekstraksi | Periksa parser dan urutan baca |
| Teks hasil ekstraksi lengkap tetapi bukti hilang setelah pembersihan | Periksa perubahan pada tahap normalisasi |
| Bukti terpecah atau terpotong saat encoding | Periksa batas chunk, overlap, dan kapasitas model |
| Bukti ada di indeks tetapi tidak masuk 20 besar | Bandingkan kegagalan BM25 dan dense retrieval. Uji hybrid bila kedua metode saling melengkapi. |
| Bukti sering muncul di peringkat 6–20 | Uji reranking dengan kandidat yang sama dan ukur tambahan latency |

Pilih konfigurasi paling sederhana yang memenuhi target kualitas dan anggaran komputasi. Catat hasil per kategori beserta jumlah pertanyaan agar rata-rata tidak menyembunyikan kegagalan tertentu.

## 6. Validasi penggunaan ulang

R1 menguji kompatibilitas teknis dengan koleksi kecil kedua. R3 menguji kualitas pada domain baru dengan anotasi independen.

1. Bekukan konfigurasi terpilih dari JOSS. Gunakan dataset B dengan dokumen mentah dari domain lain, misalnya panduan operasional berbahasa Indonesia.
2. Jalankan konfigurasi yang sama dengan mengganti sumber dan mapping input. Laporkan hasil per kategori, perubahan skor, waktu, dan kebutuhan memori.
3. Jika diperlukan, sesuaikan konfigurasi pada bagian pengembangan dataset B. Bandingkan kedua konfigurasi pada bagian uji yang sama tanpa menggunakannya untuk tuning.
4. Ulangi pengujian JOSS untuk mendeteksi regresi. Catat perubahan konfigurasi, penambahan adapter, dan perubahan kode inti secara terpisah.
5. Ulangi protokol pada dataset asli ketika tersedia. Hasil dataset B hanya berlaku untuk domain yang diuji.

## 7. Rencana pengerjaan R1

| Sprint | Pekerjaan | Hasil yang ditinjau | Estimasi |
|---|---|---|---|
| 0 | Inventarisasi sumber, profil sampel, kebutuhan pertanyaan dan perangkat | Profil dataset, batas format dan risiko | 2–3 hari |
| 1 | Kontrak data, 30 pertanyaan awal, evaluator dan format laporan | Contoh perhitungan manual cocok dengan evaluator | 4–5 hari |
| 2 | Loader, perbandingan parser, normalisasi dan validasi | Laporan pelestarian bukti dan contoh kegagalan | 5–7 hari |
| 3 | Chunking, embedding dan indeks | Dua indeks dapat dimuat ulang dan dilacak ke sumber | 4–5 hari |
| 4 | Benchmark, diagnosis, uji koleksi kedua dan regresi | Laporan perbandingan dan keputusan lanjut atau perbaiki | 4–5 hari |

**Estimasi awal R1 sekitar 19–25 hari kerja untuk satu developer.** Penyelesaian dan pemeriksaan anotasi berjalan paralel sejak Sprint 1. Ketersediaan peninjau dan kualitas dokumen dapat memperpanjang jadwal.

### Usulan implementasi minimal

Gunakan satu aplikasi Python dengan konfigurasi YAML dan validasi Pydantic. Bandingkan PyMuPDF dengan Docling untuk PDF. Simpan hasil antara dalam JSONL. Uji BM25S dan FAISS dengan satu model multilingual E5 sebagai baseline dense. Gunakan laporan CSV atau Markdown dan pengujian otomatis sebelum menambah layanan baru.

Perubahan parameter retrieval tidak memicu parsing ulang. Perubahan parser membatalkan hasil turunannya. Setiap run menyimpan versi input dan konfigurasi agar indeks lama tidak dipakai secara keliru. Data mentah dan log yang memuat kutipan tetap lokal secara default dan dikecualikan dari version control.

## 8. Keputusan untuk review

- [ ] Apakah CLI dan laporan per pertanyaan cukup untuk demo R1?
- [ ] Apakah PDF digital dan teks biasa mewakili kebutuhan awal, atau ada format lain yang wajib didukung sejak awal?
- [ ] Koleksi apa yang mewakili domain kedua dan siapa yang memverifikasi anotasinya?
- [ ] Apakah pencarian lintas bahasa, misalnya pertanyaan Indonesia terhadap dokumen Inggris, wajib masuk uji R1?
- [ ] Perangkat apa yang menjadi acuan pengukuran latency dan memori?
- [ ] Apakah target kualitas pada bagian 5 sesuai dengan risiko kehilangan bukti dalam penggunaan nyata?

**Keputusan akhir R1** dicatat dalam satu laporan yang memisahkan kelulusan fitur, pencapaian kualitas, dan batas generalisasi. Jika fitur lengkap tetapi retrieval belum memenuhi sasaran, iterasi berikutnya difokuskan pada kegagalan yang terukur sebelum integrasi LLM.
