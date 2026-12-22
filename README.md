# Modular RAG

Pondasi codebase untuk sistem **Retrieval-Augmented Generation (RAG)** yang modular, dapat digunakan ulang lintas dataset (*dataset-agnostic*), terstruktur, dan dapat diaudit.

---

## 1. Ringkasan Proyek

**Modular RAG** dirancang sebagai *modular monolith* berbasis Python dan PostgreSQL agar satu pipeline inti dapat menangani berbagai koleksi dokumen dengan struktur, domain, dan metadata yang berbeda.

Pilot **Dokumentasi dan Tiket JOSS** menggunakan Markdown dan DOCX. Aturan penamaan ekspor berada di `JOSSAdapter`. Koleksi umum menggunakan `GenericAdapter` dengan contoh konfigurasi PDF dan TXT.

---

## 2. Tujuan Proyek

- **Reusabilitas lintas dataset**: Memisahkan konfigurasi dataset dan adapter dari alur ingestion inti.
- **Reproduksibilitas**: Mencatat konfigurasi (*config snapshot*), versi dokumen, dan hash isi pada setiap eksekusi.
- **Ketertelusuran (*traceability*)**: Setiap dokumen dan versinya memiliki identitas persisten serta jejak hasil per eksekusi ingestion.
- **Maintainability & Testability**: Kontrak data eksplisit menggunakan Pydantic v2, batas modul yang tegas, dan pengujian unit yang berjalan tanpa ketergantungan database.
- **Infrastruktur minimal**: Hanya menggunakan filesystem lokal dan PostgreSQL 16 pada tahap pondasi tanpa layanan eksternal yang tidak diperlukan.

---

## 3. Cakupan Implementasi Saat Ini

Pipeline jangka panjang terdiri dari 12 tahap:

1. Data Source
2. Dataset Adapter
3. Document Ingestion
4. Document Registry
5. Document Parsing *(tahap mendatang)*
6. Document Preprocessing *(tahap mendatang)*
7. Document Chunking *(tahap mendatang)*
8. Embedding *(tahap mendatang)*
9. Indexing *(tahap mendatang)*
10. Retrieval *(tahap mendatang)*
11. Generation *(tahap mendatang)*
12. Evaluation *(tahap mendatang)*

**Fase saat ini** berfokus sepenuhnya pada **pondasi tahap 1–4** (FR-01 & FR-02):
- Setup proyek Python 3.12 dengan `uv` dan `src`-layout.
- Infrastruktur PostgreSQL 16 melalui Docker Compose.
- Manajemen konfigurasi terpisah antara infrastruktur (`Settings`) dan dataset (`DatasetPipelineConfig`).
- Koneksi SQLAlchemy 2.x sinkron (Psycopg 3), 5 tabel ORM inti, dan migrasi awal Alembic.
- Kontrak data Pydantic v2 (`SourceDocument`, enum status, `IngestionResult`, `IngestionReport`).
- Inventaris file lokal, adapter generic dan JOSS, serta validasi file terpisah. Hashing, penyimpanan raw, dan registry masih berupa kerangka.
- CLI dasar berbasis Typer serta automated test suite (unit test & integration test terisolasi).

> Pemindaian dan validasi file tersedia melalui adapter. CLI ingestion, hashing, penyimpanan raw dan pemrosesan hilir belum diimplementasikan. Lihat [M0](docs/milestones/M0.md) dan [M1](docs/milestones/M1.md) untuk cakupan pengujian.

---

## 4. Arsitektur Tingkat Tinggi

```mermaid
flowchart LR
    DS["Data Source (Local Filesystem)"] --> CFG["Configuration Loader (YAML + Pydantic v2)"]
    CFG --> ADP["Dataset Adapter (GenericAdapter / JOSSAdapter)"]
    ADP --> DISC["File Discovery"]
    DISC --> VAL["File Validation"]
    VAL --> META["Metadata Extraction"]
    META --> ID["Document Identification"]
    ID --> HASH["Content Hashing (SHA-256)"]
    HASH --> CHG["Change Detection"]
    CHG --> RAW["Local Raw Storage (Immutable Versions)"]
    CHG --> REG["Document Registry (PostgreSQL 16)"]
    RAW --> REG
    REG --> REP["Ingestion Report"]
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
│   │   └── 20261222_0001_initial_ingestion_schema.py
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
│       │   ├── pipeline.py
│       │   └── adapters/
│       │       ├── __init__.py
│       │       ├── base.py
│       │       ├── generic.py
│       │       └── joss.py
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
│   ├── test_adapters.py
│   ├── test_cli.py
│   ├── test_config.py
│   ├── test_database.py
│   ├── test_discovery.py
│   ├── test_evaluation_fixtures.py
│   ├── test_joss_adapter.py
│   ├── test_schemas.py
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
| `rag.ingestion.adapters.*` | `get_adapter` memilih `GenericAdapter` atau `JOSSAdapter` sesuai konfigurasi. |
| `rag.ingestion.discovery` | `discover_local_files` memindai direktori secara deterministik sesuai `recursive` dan melewati `.gitkeep`. |
| `rag.ingestion.validation` | `validate_document` memeriksa ekstensi, akses baca, ukuran, dan metadata file. |
| `rag.ingestion.hashing` | Skeleton fungsi `calculate_file_hash` untuk streaming SHA-256. |
| `rag.ingestion.storage` | Skeleton `LocalRawStorage` untuk manajemen salinan dokumen mentah berversi yang *immutable*. |
| `rag.ingestion.repository` | Skeleton `IngestionRepository` untuk mengisolasi seluruh operasi SQLAlchemy terhadap tabel ingestion. |
| `rag.ingestion.pipeline` | Skeleton `IngestionPipeline` untuk mengorkestrasi alur ingestion berbasis constructor injection. |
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

- `configs/datasets/generic.yaml` — contoh konfigurasi untuk koleksi dokumen umum (`adapter: generic`).
- `configs/datasets/joss.yaml` — dokumentasi dan tiket JOSS (`.md`, `.docx`).

Gunakan `get_adapter(config).discover()` untuk memperoleh inventaris lengkap, termasuk file kosong dan format yang tidak didukung. Identitas sumber adalah pasangan `dataset_id` dan `source_id` (path relatif dengan pemisah `/`). Panggil `validate_document(document, config.ingestion.allowed_extensions)` untuk setiap kandidat. Kegagalan pemindaian direktori berarti inventaris belum lengkap. Jangan menyimpulkan bahwa file yang belum terlihat telah dihapus.

Adapter JOSS mengisi `product` dari folder pertama dan `document_type` dari pola berikut. Jalur lain tetap terdaftar tanpa klasifikasi JOSS.

| Pola | Jenis | Metadata tambahan |
| --- | --- | --- |
| `<produk>/tickets/<angka>.md` | `ticket` | `ticket_code` berupa teks agar nol awal tetap tersimpan |
| `<produk>/index.md` | `index` | — |
| `<produk>/<nama>.docx` | `manual` | — |

Validasi konfigurasi hanya memeriksa struktur dan aturan konfigurasi. Pemeriksaan file ini belum mencakup parsing atau penyimpanan.

Contoh struktur (`configs/datasets/generic.yaml`):

```yaml
dataset:
  id: generic
  name: General Documents
  adapter: generic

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
- `dataset.id` dan `dataset.adapter` wajib berupa identifier huruf kecil valid (`^[a-z0-9][a-z0-9_-]{0,63}$`).
- Ekstensi file otomatis dinormalisasi ke huruf kecil dengan awalan titik (misalnya `PDF` menjadi `.pdf`).
- Path relatif diselesaikan secara konsisten terhadap root repositori.
- Direktori `source.path` dan `storage.raw_path` tidak boleh identik maupun saling bersarang (*overlapping*).
- Menambahkan dataset baru yang memakai adapter yang sudah ada cukup dengan menambahkan file YAML baru.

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

### Placeholder Ingestion

```bash
uv run python -m rag.cli ingest --config configs/datasets/generic.yaml
```

Perintah `ingest` akan memvalidasi konfigurasi lalu keluar dengan *non-zero exit code* sambil melaporkan secara eksplisit bahwa alur ingestion belum diimplementasikan (tidak membuat record database maupun menyalin file).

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

---

## 15. ERD Database

```mermaid
erDiagram
    datasets {
        varchar dataset_id PK
        varchar name
        varchar adapter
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
   - Perubahan nama atau pemindahan path file dianggap sebagai identitas sumber baru kecuali adapter menyediakan identifier stabil independen.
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
| Model ORM (`rag.models.*`) & Migrasi Alembic (`migrations/`) | **Implemented** | 5 tabel inti + migrasi awal upgrade/downgrade |
| Kontrak Data (`rag.ingestion.schemas`) | **Implemented** | Pydantic v2 models & enums lengkap |
| CLI (`rag.cli`) | **Implemented** | `validate-config`, `db-check`, dan placeholder `ingest` |
| Automated Tests (`tests/`) | **Implemented** | Unit tests + isolated PostgreSQL integration tests |
| Adapter, discovery, validation | **Implemented** | Inventaris lokal dan validasi per file untuk generic dan JOSS |
| Hashing | **Skeleton** | Belum diimplementasikan |
| Raw Storage (`LocalRawStorage`) | **Skeleton** | Signature & konvensi path siap; melempar `NotImplementedError` |
| Repository (`IngestionRepository`) & Pipeline (`IngestionPipeline`) | **Skeleton** | Signature & constructor injection siap; melempar `NotImplementedError` |
| Parsing, Preprocessing, Chunking, Embedding, Indexing, Retrieval, Generation, Evaluation | **Future** | Belum dibuat pada tahap pondasi ini |

---

## 19. Rencana Implementasi Berikutnya

Implementasi tahap selanjutnya dilakukan secara inkremental per komponen beserta unit/integration test masing-masing:

1. **Streaming Hashing** — Implementasi `calculate_file_hash` beserta unit test.
2. **Managed Raw Storage**: Implementasi `LocalRawStorage` dengan penulisan atomik/verifikasi hash dan pembersihan file parsial.
3. **Document Registry Repository**: Implementasi seluruh metode SQLAlchemy pada `IngestionRepository` dengan uji integrasi PostgreSQL.
4. **Ingestion Pipeline & CLI `ingest`**: Menghubungkan seluruh komponen pada `IngestionPipeline.run()` termasuk aturan change detection, deletion safety, dan laporan `IngestionReport`.
