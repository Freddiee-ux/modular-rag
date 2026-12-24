# Modular RAG

Satu instalasi melayani satu aplikasi. Aplikasi dapat memiliki beberapa dataset, misalnya panduan dan FAQ. Aplikasi lain menggunakan kode yang sama dengan konfigurasi, folder data dan database sendiri.

## 1. Cara kerja yang dituju

Pilih dataset lalu impor satu file atau sinkronkan satu folder. Sistem menyimpan file lokal per versi dan mencatat identitasnya di PostgreSQL. Semua format melewati `parse_document()` dengan satu alat pembaca yang sama. Alatnya belum dipilih. Setelah teks dibagi menjadi potongan, pgvector menyimpan vektor di `chunks.embedding`. R1 mencari bukti di satu dataset yang dipilih per pertanyaan.

## 2. Menambahkan dataset

Berikan ID, nama, lokasi sumber, lokasi penyimpanan dan format yang diizinkan. Tidak perlu modul Python per dataset. JOSS hanya digunakan untuk pengujian. Lihat [PRD](PRD.md), [kriteria penerimaan](Functional-Requirements.md), [rencana implementasi](IMPLEMENTATION-PLAN.md), [M0](docs/milestones/M0.md) dan [M1](docs/milestones/M1.md).

---

## 3. Cakupan Implementasi Saat Ini

CLI `ingest` menerima satu file atau menyinkronkan folder sumber. Pipeline memvalidasi file, menyimpan salinan raw berversi, dan mencatat hasilnya di PostgreSQL. Parsing, embedding, pencarian dan jawaban mengikuti milestone berikutnya.

**Pembaruan dari versi lama.** Hapus `dataset.adapter` dari YAML lalu jalankan `uv run alembic upgrade head`. Migrasi menghapus kolom adapter tanpa mengubah riwayat dokumen atau snapshot ingestion. Semua dataset lokal, termasuk JOSS, memakai fungsi inventaris dan validasi yang sama.

---

## 4. Arsitektur Tingkat Tinggi

Alur target untuk setiap dataset.

```mermaid
flowchart TD
    A[Impor satu file] --> C[Validasi dan hash]
    B[Sinkronisasi folder] --> D[Inventaris file]
    D --> C
    C --> E[Salinan lokal berversi]
    C --> F[Catatan PostgreSQL]
    E --> G[Ekstraksi dan pemotongan teks]
    G --> H[BM25 dan pgvector]
```

### Tanggung Jawab Penyimpanan

- **Local Filesystem**:
  - Menyimpan file sumber asli (`data/sources/<dataset>/`).
  - Menyimpan salinan dokumen mentah terkelola per versi yang bersifat *immutable* (`data/raw/<dataset>/<document_id>/v<version_number>/<file_name>`).
- **PostgreSQL 16**:
  - Metadata dataset, identitas dokumen persisten, versi dokumen, content hash, referensi lokasi storage, riwayat eksekusi ingestion, dan hasil pemrosesan per dokumen.
  - Dukungan `pgvector` akan ditambahkan pada fase pengembangan berikutnya (belum dipasang pada tahap ini).

---

## 5. Stack Teknologi

| Komponen | Teknologi |
|---|---|
| Bahasa | Python 3.12 |
| Manajemen Dependensi | `uv` (`pyproject.toml` + `uv.lock`) |
| Konfigurasi Aplikasi | YAML (`PyYAML`) |
| Validasi Konfigurasi & Kontrak Data | Pydantic v2 |
| Environment Variables | `pydantic-settings` |
| Database | PostgreSQL 16 |
| Database Driver | Psycopg 3 (sinkron) |
| ORM | SQLAlchemy 2.x (typed declarative) |
| Database Migration | Alembic |
| CLI | Typer |
| Logging | Python standard `logging` |
| Penanganan File & Hashing | `pathlib`, `hashlib` |
| Pengujian | `pytest` |
| Linting & Formatting | `Ruff` |
| Infrastruktur Lokal | Docker Compose |

---

## 6. Struktur Direktori

```text
.
├── configs/
│   └── datasets/
│       ├── generic.yaml
│       └── joss.yaml
├── data/
│   ├── sources/
│   │   ├── generic/.gitkeep
│   │   └── joss/.gitkeep
│   └── raw/
│       ├── generic/.gitkeep
│       └── joss/.gitkeep
├── migrations/
│   ├── versions/
│   │   ├── 20261222_0001_initial_ingestion_schema.py
│   │   └── 20261222_0002_remove_dataset_adapter.py
│   ├── env.py
│   └── script.py.mako
├── src/
│   └── rag/
│       ├── __init__.py
│       ├── cli.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── database.py
│       │   └── logging.py
│       ├── ingestion/
│       │   ├── __init__.py
│       │   ├── schemas.py
│       │   ├── discovery.py
│       │   ├── validation.py
│       │   ├── hashing.py
│       │   ├── storage.py
│       │   ├── repository.py
│       │   └── pipeline.py
│       └── models/
│           ├── __init__.py
│           ├── base.py
│           ├── dataset.py
│           ├── document.py
│           ├── document_version.py
│           ├── ingestion_run.py
│           └── ingestion_item.py
├── tests/
│   ├── fixtures/.gitkeep
│   ├── conftest.py
│   ├── test_cli.py
│   ├── test_config.py
│   ├── test_database.py
│   ├── test_discovery.py
│   ├── test_evaluation_fixtures.py
│   ├── test_hashing.py
│   ├── test_ingestion_pipeline.py
│   ├── test_ingestion_repository.py
│   ├── test_schemas.py
│   ├── test_sources.py
│   ├── test_storage.py
│   └── test_validation.py
├── .env.example
├── .gitignore
├── .python-version
├── alembic.ini
├── docker-compose.yml
├── pyproject.toml
├── uv.lock
└── README.md
```

---

## 7. Tanggung Jawab Modul

| Modul | Tanggung Jawab |
|---|---|
| `rag.core.config` | Memuat `Settings` dari environment/file `.env` secara aman dan memvalidasi YAML konfigurasi dataset (`DatasetPipelineConfig`) secara independen dari database. |
| `rag.core.logging` | Mengonfigurasi `logging` standar Python dengan format seragam tanpa duplikasi handler. |
| `rag.core.database` | Inisialisasi `Engine` SQLAlchemy 2.x + Psycopg 3, `sessionmaker`, context manager transaksi `session_scope`, serta health check `SELECT 1`. |
| `rag.models.*` | Definisi 5 tabel ORM (`Dataset`, `Document`, `DocumentVersion`, `IngestionRun`, `IngestionItem`) dengan constraint, relasi, dan indeks tanpa cascade delete destruktif. |
| `rag.ingestion.schemas` | Kontrak data Pydantic v2 (`SourceDocument`, `IngestionResult`, `IngestionReport`) dan enum (`ChangeType`, `IngestionRunStatus`, `IngestionItemStatus`). |
| `rag.ingestion.discovery` | `discover_local_files` memindai direktori secara deterministik sesuai `recursive` dan melewati `.gitkeep`. `source_document` membentuk identitas dan metadata file. |
| `rag.ingestion.validation` | `validate_document` memeriksa ekstensi, akses baca, ukuran, dan metadata file. |
| `rag.ingestion.hashing` | Menghitung SHA-256 file secara streaming. |
| `rag.ingestion.storage` | Menyimpan salinan raw terverifikasi per versi tanpa menimpa file yang sudah ada. |
| `rag.ingestion.repository` | Mengelola dataset, dokumen, versi, dan riwayat ingestion di PostgreSQL. |
| `rag.ingestion.pipeline` | Menjalankan impor satu file dan sinkronisasi folder. |
| `rag.cli` | Antarmuka baris perintah Typer (`validate-config`, `db-check`, `ingest`). |

---

## 8. Prasyarat

- **Python 3.12** (dikelola otomatis oleh `uv` sesuai `.python-version`).
- **[uv](https://docs.astral.sh/uv/)** untuk manajemen virtual environment dan dependensi.
- **Docker** dan **Docker Compose** (diperlukan untuk menjalankan PostgreSQL 16 lokal, migrasi Alembic, `db-check`, dan integration test).

---

## 9. Instalasi Menggunakan `uv`

Sinkronkan seluruh dependensi runtime dan pengembangan sekaligus membuat virtual environment `.venv`:

```bash
uv sync
```

Verifikasi bahwa paket `rag` dapat diimpor langsung tanpa mengatur `PYTHONPATH`:

```bash
uv run python -c "import rag"
```

---

## 10. Konfigurasi Environment Variables

Salin template `.env.example` menjadi `.env`, lalu sesuaikan nilainya (jangan pernah melakukan commit terhadap `.env` atau kredensial asli).

**Linux / macOS (Bash/Zsh):**

```bash
cp .env.example .env
```

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

Daftar variabel utama pada `.env.example`:

| Variabel | Contoh Nilai | Deskripsi |
|---|---|---|
| `POSTGRES_DB` | `modular_rag` | Nama database PostgreSQL |
| `POSTGRES_USER` | `rag_user` | Username PostgreSQL |
| `POSTGRES_PASSWORD` | `change_me` | Password PostgreSQL (tidak ditampilkan di log) |
| `POSTGRES_HOST` | `localhost` | Host PostgreSQL |
| `POSTGRES_PORT` | `5432` | Port host yang dipetakan ke port `5432` kontainer |
| `LOG_LEVEL` | `INFO` | Level logging (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `VLM_API_KEY` | Wajib untuk VLM non-loopback | API key untuk ekstraksi gambar dalam mode default `vlm` (alias `OPENROUTER_API_KEY`, `GEMINI_API_KEY`) |

---

## 11. Setup PostgreSQL dengan Docker Compose

Jalankan kontainer PostgreSQL 16 di latar belakang (port hanya di-bind ke `127.0.0.1`):

```bash
docker compose up -d
```

Periksa status health check kontainer:

```bash
docker compose ps
```

Untuk menghentikan layanan (data tetap tersimpan pada named volume `postgres_data`):

```bash
docker compose down
```

---

## 12. Migrasi Database

Skema database dikelola sepenuhnya oleh Alembic (tidak menggunakan `Base.metadata.create_all()`).

Jalankan migrasi hingga versi terbaru:

```bash
uv run alembic upgrade head
```

Untuk memeriksa status revisi saat ini:

```bash
uv run alembic current
```

> **Peringatan:** Jangan pernah menjalankan `alembic downgrade base` terhadap database yang berisi data penting. Pengujian downgrade/upgrade hanya dilakukan pada database uji terisolasi.

---

## 13. Konfigurasi Dataset

Konfigurasi setiap dataset didefinisikan dalam file YAML terpisah di `configs/datasets/`:

- `configs/datasets/generic.yaml` — contoh konfigurasi koleksi PDF dan TXT.
- `configs/datasets/joss.yaml` — konfigurasi pilot JOSS untuk Markdown dan DOCX.

Gunakan `discover_local_files()` dan `source_document()` untuk memperoleh inventaris lengkap, termasuk file kosong dan format yang tidak didukung. Identitas sumber adalah pasangan `dataset_id` dan `source_id` (path relatif dengan pemisah `/`). Panggil `validate_document(document, config.ingestion.allowed_extensions)` untuk setiap kandidat. Kegagalan pemindaian direktori berarti inventaris belum lengkap. Jangan menyimpulkan bahwa file yang belum terlihat telah dihapus.

Validasi konfigurasi hanya memeriksa struktur dan aturan konfigurasi. Pemeriksaan file ini belum mencakup parsing atau penyimpanan.

Contoh struktur (`configs/datasets/generic.yaml`):

```yaml
dataset:
  id: generic
  name: General Documents

source:
  type: local
  path: data/sources/generic
  recursive: true

ingestion:
  allowed_extensions:
    - .pdf
    - .txt

  hash_algorithm: sha256
  detect_changes: true
  detect_deletions: true

storage:
  raw_path: data/raw/generic
```

Aturan validasi utama:
- Field asing (*unknown fields*) ditolak secara ketat (`extra="forbid"`).
- `dataset.id` wajib berupa identifier huruf kecil valid (`^[a-z0-9][a-z0-9_-]{0,63}$`).
- Ekstensi file otomatis dinormalisasi ke huruf kecil dengan awalan titik (misalnya `PDF` menjadi `.pdf`).
- Path relatif diselesaikan secara konsisten terhadap root repositori.
- Direktori `source.path` dan `storage.raw_path` tidak boleh identik maupun saling bersarang (*overlapping*).
- Gunakan satu konfigurasi untuk setiap kumpulan dokumen yang dikelola terpisah.
- Ingestion mewajibkan `detect_changes: true` untuk menjaga riwayat versi. Gunakan `detect_deletions: false` untuk sinkronisasi yang hanya menambah atau memperbarui dokumen.

---

## 14. Perintah CLI yang Tersedia

### Bantuan CLI

```bash
uv run python -m rag.cli --help
```

### Validasi Konfigurasi Dataset (Tanpa PostgreSQL)

```bash
uv run python -m rag.cli validate-config --config configs/datasets/generic.yaml
uv run python -m rag.cli validate-config --config configs/datasets/joss.yaml
```

### Cek Koneksi PostgreSQL

```bash
uv run python -m rag.cli db-check
```

### Impor Dokumen dan Sinkronisasi Folder

```bash
uv run python -m rag.cli ingest --config configs/datasets/generic.yaml
uv run python -m rag.cli ingest --config configs/datasets/generic.yaml --file data/sources/generic/example.txt
```

Jalankan migrasi database sebelum ingestion. Ganti `example.txt` dengan file yang ada di direktori sumber dataset. Tanpa `--file`, perintah memindai folder sesuai pengaturan `recursive` dan, bila `detect_deletions` aktif, menonaktifkan dokumen yang absen setelah inventaris selesai. Dengan `--file`, dokumen lain tetap aktif. Hasil per file dan versi dapat ditelusuri melalui ID run.

Pipeline menolak direktori yang tumpang tindih dengan dataset terdaftar. Gunakan ID dataset baru untuk lokasi sumber atau raw yang berbeda agar identitas dan riwayat lama tetap dapat ditelusuri.

CLI menampilkan laporan run dalam JSON. Kode keluar 0 menandakan `COMPLETED`; ada file gagal atau run gagal menghasilkan kode 1. File dengan hash sama tetap memiliki identitas sendiri. ID sumber lain dengan hash sama saat sebuah versi dicatat disimpan sebagai calon duplikat dalam metadata versi itu.

Jika proses berhenti saat menulis versi dan hasil transaksi belum diketahui, salinan raw dipertahankan. Periksa `document_versions.storage_path` sebelum menghapus salinan yang diduga tidak memiliki referensi.

### Preview Parsing Satu File (Tanpa PostgreSQL)

```bash
uv run rag parse path/to/document.docx --out data/parsed/preview --allow-remote
uv run rag parse path/to/document.docx --out data/parsed/preview --image-mode ocr
```

Perintah `parse` menjalankan Docling, normalisasi, dan quality gate tanpa database, lalu menulis `hasil.md` dan `hasil.json` ke direktori `--out`. VLM adalah mode default untuk gambar tertanam, dengan model `google/gemma-4-31b-it` via OpenRouter dan cache per gambar di `<out>/cache`. Endpoint non-loopback memerlukan `--allow-remote` dan `VLM_API_KEY`. Gunakan `--vlm-url` dan `--vlm-model` untuk VLM lokal, atau pilih `--image-mode ocr` (RapidOCR lokal) atau `--image-mode none` secara eksplisit. Tidak ada fallback otomatis ke OCR.

### Persiapan Dataset dan Revalidasi (M3)

```bash
uv run rag prepare --config configs/datasets/generic.yaml --allow-remote
uv run rag prepare --config configs/datasets/joss.yaml --allow-remote
uv run rag revalidate --config configs/datasets/generic.yaml --allow-remote --version-id <UUID> --reason "manual review" --approve-review
```

Semua dataset, termasuk JOSS, mewarisi default VLM yang sama. `prepare` dan `revalidate` menolak konfigurasi VLM non-loopback tanpa izin eksplisit dan API key, bahkan untuk dokumen tanpa gambar. Untuk memakai hasil persiapan yang sama pada tahap berikutnya, simpan konfigurasi efektif di bagian `parsing` YAML yang digunakan bersama (misalnya `enable_remote_services: true` hanya jika pemrosesan eksternal diizinkan). Hasil OCR lama tetap tersimpan; jalankan `prepare` ulang untuk menghasilkan versi VLM dari salinan raw yang sudah diimpor.

Cache gambar VLM hanya dipakai ulang jika gambar, endpoint, model, prompt, dan `vlm_max_tokens` cocok. Cache lama tidak dipakai lagi. Untuk dataset yang sudah diproses dengan VLM lama, jalankan `prepare` lalu `chunk` dengan konfigurasi yang sama; gunakan `--version-id` pada keduanya jika hanya ingin memproses satu versi. Hasil lama tetap tersimpan sebagai riwayat. `prepare` dapat kembali memanggil endpoint yang diizinkan. Hasil OCR dan `none` tidak perlu diproses ulang.

Setelah `uv run alembic upgrade head`, jalankan `prepare` ulang dengan konfigurasi yang sama untuk mencoba lagi parsing yang gagal atau gambar yang gagal diekstrak oleh OCR/VLM. Setiap percobaan menyimpan hasilnya sendiri; percobaan terbaru menjadi acuan `revalidate` dan `chunk`. Gambar yang kosong atau sengaja dilewati tidak memicu percobaan ulang. Downgrade ke skema lama ditolak jika sudah ada beberapa hasil untuk profil yang sama, agar riwayat tidak hilang.

### Ringkasan Urutan Setup Lengkap

**Bash/Zsh:**

```bash
uv sync
cp .env.example .env
docker compose up -d
uv run alembic upgrade head
uv run python -m rag.cli db-check
uv run python -m rag.cli validate-config --config configs/datasets/generic.yaml
uv run pytest
```

**Windows PowerShell:**

```powershell
uv sync
Copy-Item .env.example .env
docker compose up -d
uv run alembic upgrade head
uv run python -m rag.cli db-check
uv run python -m rag.cli validate-config --config configs/datasets/generic.yaml
uv run pytest
```

### Chunking dari hasil M3 (M4)

Jalankan `uv run alembic upgrade head` untuk membuat tabel `chunk_sets` dan `chunks`.
Tambahkan bagian berikut pada YAML dataset yang sudah diimpor dan disiapkan.

```yaml
chunking:
  tokenizer_path: models/encoder/tokenizer.json
  max_tokens: 80
  overlap: 8
  encoder_max_tokens: 128
  document_prefix: ""
```

Pakai `tokenizer.json` lokal beserta post-processor token khusus dari revisi encoder yang sama. Sesuaikan batas input dan prefix dengan kontrak encoder. Path relatif dihitung dari akar proyek. Nilai di atas adalah contoh konfigurasi.

```sh
uv run rag chunk -c configs/datasets/generic.yaml
uv run rag chunk -c configs/datasets/generic.yaml --version-id UUID
```

Perintah menjalankan recursive pada versi aktif terbaru dengan asesmen `PASS` dan konfigurasi parsing, normalisasi, serta kualitas yang cocok. Jika M3 disiapkan dengan override CLI, masukkan nilai parsing yang sama ke YAML sebelum chunking. Output JSON memuat ID kumpulan dan ID chunk terurut. Pengulangan identik memakai kembali ID. Perubahan parameter atau artefak tokenizer menghasilkan kumpulan terpisah.

Untuk item `ineligible`, JSON menyertakan `reason`: misalnya `not_prepared`, `parser_profile_mismatch`, `normalization_missing`, `quality_profile_mismatch`, `quality_review`, atau `quality_failed`. `version_not_active_latest` berarti versi yang diminta bukan versi aktif terbaru dalam dataset itu. CLI keluar dengan kode 1 jika tidak ada chunk yang tersedia atau ada kegagalan penulisan. Batch dengan chunk yang tersedia tetap dapat sukses meskipun sebagian dokumen tidak lolos.

Setiap chunk menyimpan hitungan token isi dan input encoder, serta rentang normalisasi dan hasil ekstraksi M3 per blok. Nomor halaman dicatat jika tersedia. Rentang raw mengacu pada teks hasil ekstraksi M3, mengikuti referensi blok ke dokumen asli.

---

## 15. ERD Database

```mermaid
erDiagram
    datasets {
        varchar dataset_id PK
        varchar name
        jsonb configuration
        timestamptz created_at
    }

    documents {
        uuid document_id PK
        varchar dataset_id FK
        text source_id
        text file_name
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    document_versions {
        uuid version_id PK
        uuid document_id FK
        integer version_number
        varchar content_hash
        text storage_path
        bigint file_size
        varchar file_type
        jsonb metadata
        timestamptz created_at
    }

    ingestion_runs {
        uuid run_id PK
        varchar dataset_id FK
        varchar status
        jsonb config_snapshot
        timestamptz started_at
        timestamptz finished_at
    }

    ingestion_items {
        uuid item_id PK
        uuid run_id FK
        uuid document_id FK
        uuid version_id FK
        text source_id
        varchar change_type
        varchar status
        text error_message
    }

    datasets ||--o{ documents : "has"
    datasets ||--o{ ingestion_runs : "tracks"
    documents ||--o{ document_versions : "versions"
    ingestion_runs ||--o{ ingestion_items : "records"
    documents |o--o{ ingestion_items : "references"
    document_versions |o--o{ ingestion_items : "references"
```

Catatan desain skema:
- `UNIQUE(dataset_id, source_id)` pada `documents` menjaga isolasi identitas dokumen antar dataset.
- `UNIQUE(document_id, version_number)`, `CHECK(version_number > 0)`, dan `CHECK(file_size >= 0)` pada `document_versions`.
- `content_hash` **tidak** dibuat unik secara global karena dua dokumen berbeda sah memiliki konten identik.
- Kolom database `document_versions.metadata` dipetakan ke atribut ORM `DocumentVersion.document_metadata` untuk menghindari bentrok dengan atribut bawaan SQLAlchemy.
- `ingestion_items.document_id` dan `ingestion_items.version_id` bersifat nullable agar kegagalan validasi sebelum registrasi dokumen tetap tercatat.
- Seluruh foreign key menggunakan `ON DELETE RESTRICT` tanpa cascade delete agar riwayat versi dokumen dan eksekusi ingestion tetap terjaga.

---

## 16. Aturan Identitas Dokumen dan Versioning

Aturan bisnis berikut menjadi acuan implementasi ingestion pada tahap berikutnya:

1. **Identitas Dokumen**:
   - Unik dalam satu dataset melalui pasangan `(dataset_id, source_id)`.
   - `document_id` tetap stabil ketika isi dokumen berubah; `version_id` mengidentifikasi satu versi spesifik; `content_hash` mengidentifikasi isi file.
   - Pemindahan path lokal menghasilkan identitas sumber baru. Hanya sinkronisasi lengkap yang boleh menandai sumber sebelumnya hilang.
2. **Change Detection**:
   - `NEW`: Identitas sumber belum ada -> buat `Document` dan versi `1`.
   - `UNCHANGED`: Identitas ada dan `content_hash` sama dengan versi terakhir -> tidak membuat versi baru.
   - `MODIFIED`: Identitas ada dan `content_hash` berbeda -> buat versi berikutnya, pertahankan versi lama.
   - `DELETED`: Dokumen aktif tidak ditemukan pada inventaris sumber yang **berhasil selesai penuh** -> tandai `is_active = false`, pertahankan seluruh versi historis dan file raw.
   - `REACTIVATED`: Dokumen nonaktif muncul kembali -> aktifkan kembali; gunakan versi terakhir jika hash tetap sama, atau buat versi baru jika isi berubah.
3. **Deletion Safety**:
   - Penghapusan tidak boleh disimpulkan dari pemindaian direktori yang gagal, tidak lengkap, atau terkendala izin akses.
   - File yang ditemukan tetapi gagal validasi dibedakan dari file yang benar-benar absen.
4. **Storage Consistency**:
   - Penulisan file raw harus menangani kegagalan transaksi database, kegagalan penyalinan, kegagalan verifikasi hash, pembersihan file parsial, pelestarian versi lama, dan retry yang idempoten.

---

## 17. Panduan Pengujian

### Menjalankan Unit Test (Tanpa PostgreSQL)

```bash
uv run pytest
```

Atau secara eksplisit mengecualikan integration test:

```bash
uv run pytest -m "not integration"
```

### Menjalankan Integration Test (Database PostgreSQL Terisolasi)

Integration test ditandai dengan marker `@pytest.mark.integration` dan **hanya** berjalan jika variabel `RAG_TEST_DATABASE_URL` diarahkan ke database terisolasi yang namanya mengandung kata `test` (sebagai pengaman agar tidak pernah menyentuh database pengembangan).

**Bash/Zsh:**

```bash
export RAG_TEST_DATABASE_URL="postgresql+psycopg://rag_user:change_me@localhost:5432/modular_rag_test"
uv run pytest -m integration
```

**Windows PowerShell:**

```powershell
$env:RAG_TEST_DATABASE_URL = "postgresql+psycopg://rag_user:change_me@localhost:5432/modular_rag_test"
uv run pytest -m integration
```

### Linting dan Formatting

```bash
uv run ruff check .
uv run ruff format --check .
```

---

## 18. Status Implementasi Saat Ini

| Komponen | Status | Keterangan |
|---|---|---|
| Setup proyek (`pyproject.toml`, `uv.lock`, `.python-version`) | **Implemented** | Python 3.12, `src`-layout, Ruff & pytest terkonfigurasi |
| Infrastruktur PostgreSQL (`docker-compose.yml`, `.env.example`) | **Implemented** | PostgreSQL 16 + healthcheck + named volume |
| Konfigurasi (`rag.core.config`) & Logging (`rag.core.logging`) | **Implemented** | `Settings` dan YAML `DatasetPipelineConfig` terpisah |
| Koneksi Database (`rag.core.database`) | **Implemented** | SQLAlchemy 2.x + Psycopg 3 sync + `session_scope` |
| Model ORM (`rag.models.*`) & Migrasi Alembic (`migrations/`) | **Implemented** | `0001`–`0005`: registry ingestion, riwayat percobaan parsing, dan kumpulan chunk berversi |
| Kontrak Data (`rag.ingestion.schemas`, `rag.parsing.schemas`) | **Implemented** | Pydantic v2 models & enums lengkap untuk ingestion, parsing, normalisasi, dan quality gate |
| CLI (`rag.cli`) | **Implemented** | `validate-config`, `db-check`, `ingest`, `parse`, `prepare`, `revalidate`, dan `chunk` |
| Automated Tests (`tests/`) | **Implemented** | Unit tests + isolated PostgreSQL integration tests |
| Inventaris dan validasi | **Tersedia** | Satu jalur inventaris lokal untuk setiap konfigurasi dataset |
| Hashing | **Implemented** | SHA-256 streaming |
| Raw Storage (`LocalRawStorage`) | **Implemented** | Salinan raw berversi dan verifikasi integritas |
| Repository (`IngestionRepository`) & Pipeline (`IngestionPipeline`) | **Implemented** | Registry PostgreSQL, impor file dan sinkronisasi folder |
| Parsing & Normalisasi (`rag.parsing.*`) | **Implemented** | `parse_document()` tunggal berbasis `docling-slim` dengan mode gambar `none`, `ocr` (RapidOCR lokal), atau `vlm` (Gemma OpenAI-compatible + cache disk per gambar), normalisasi NFC dengan `span_map`, quality gate `PASS`/`REVIEW`/`FAILED`, preview Markdown (`preview.py`), `ParsingRepository`, dan `PreparationPipeline` |
| Chunking (`rag.chunking`) | **Implemented** | Recursive dengan batas token lokal dan pelacakan rentang sumber |
| Embedding, Indexing, Retrieval, Generation, Evaluation | **Future** | Milestone M5 dan berikutnya |

---

## 19. Rencana Implementasi Berikutnya

M5 membangun indeks BM25 dan dense dari ID chunk M4. Lihat [rencana implementasi](IMPLEMENTATION-PLAN.md) dan [laporan M4](docs/milestones/M4.md).
