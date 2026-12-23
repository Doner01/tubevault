CREATE TABLE batches (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('playlist','batch')),
  title TEXT,
  source_url TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  batch_id TEXT REFERENCES batches(id) ON DELETE SET NULL,
  video_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  title TEXT,
  channel TEXT,
  channel_id TEXT,
  duration_s REAL,
  upload_date TEXT,
  thumbnail_path TEXT,
  metadata_json TEXT,
  license_raw TEXT,
  rights_basis TEXT CHECK (rights_basis IN ('own_upload','creative_commons','public_domain')),
  rights_evidence TEXT,
  rights_confirmed_at TEXT,
  format_key TEXT NOT NULL,
  container TEXT NOT NULL CHECK (container IN ('mkv','mp4','m4a','opus','mp3')),
  loudness_preset TEXT NOT NULL CHECK (loudness_preset IN ('off','r128','loud')),
  state TEXT NOT NULL CHECK (state IN ('probing','needs_review','queued','running','paused',
                                       'retry_wait','completed','failed','cancelled')),
  stage TEXT CHECK (stage IN ('download','merge','measure','normalize','verify','finalize')),
  progress_json TEXT,
  queue_pos INTEGER NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  error_code TEXT,
  error_detail TEXT,
  control_request TEXT CHECK (control_request IN ('pause','cancel')),
  worker_pid INTEGER,
  worker_started_at REAL,
  final_path TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK (state NOT IN ('queued','running','completed') OR rights_basis IS NOT NULL),
  CHECK (rights_basis IS NOT 'public_domain' OR length(trim(coalesce(rights_evidence,''))) > 0)
);
CREATE UNIQUE INDEX ux_jobs_active ON jobs(video_id, format_key, container, loudness_preset)
  WHERE state NOT IN ('completed','failed','cancelled');
CREATE INDEX ix_jobs_queue ON jobs(state, queue_pos);

CREATE TABLE archive_items (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
  video_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  title TEXT NOT NULL,
  channel TEXT,
  channel_id TEXT,
  upload_date TEXT,
  duration_s REAL,
  format_key TEXT NOT NULL,
  container TEXT NOT NULL,
  loudness_preset TEXT NOT NULL,
  loudness_json TEXT,
  height INTEGER,
  vcodec TEXT,
  acodec TEXT,
  rel_path TEXT NOT NULL UNIQUE,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  license_raw TEXT,
  rights_basis TEXT NOT NULL,
  rights_evidence TEXT,
  attribution TEXT,
  vault_rel_path TEXT,
  vault_status TEXT NOT NULL DEFAULT 'pending' CHECK (vault_status IN ('pending','written','error')),
  missing_since TEXT,
  completed_at TEXT NOT NULL,
  UNIQUE (video_id, format_key, container, loudness_preset)
);

CREATE TABLE job_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  ts TEXT NOT NULL,
  level TEXT NOT NULL CHECK (level IN ('info','warning','error')),
  code TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE INDEX ix_events_job ON job_events(job_id, id);

CREATE TABLE sim_outbox (
  id TEXT PRIMARY KEY,
  archive_item_id TEXT NOT NULL UNIQUE REFERENCES archive_items(id) ON DELETE CASCADE,
  run_id TEXT NOT NULL UNIQUE,
  payload_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','sending','accepted','completed','failed','uncertain')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  http_status INTEGER,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

PRAGMA user_version = 1;
