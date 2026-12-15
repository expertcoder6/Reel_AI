CREATE TABLE projects (
  id VARCHAR(36) PRIMARY KEY,
  title VARCHAR(200) NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  prompt TEXT NOT NULL DEFAULT '',
  script TEXT NOT NULL DEFAULT '',
  video_type VARCHAR(20) NOT NULL CHECK (video_type IN ('cinematic','presenter','mixed')),
  status VARCHAR(40) NOT NULL,
  target_duration INTEGER NOT NULL CHECK (target_duration > 0),
  aspect_ratio VARCHAR(8) NOT NULL,
  resolution VARCHAR(8) NOT NULL,
  language VARCHAR(40) NOT NULL,
  voice_id VARCHAR(100) NOT NULL DEFAULT '',
  style VARCHAR(200) NOT NULL DEFAULT '',
  transition VARCHAR(8) NOT NULL DEFAULT 'fade',
  subtitles BOOLEAN NOT NULL DEFAULT TRUE,
  music_volume DOUBLE PRECISION NOT NULL,
  narration_volume DOUBLE PRECISION NOT NULL,
  auto_approve BOOLEAN NOT NULL DEFAULT FALSE,
  idempotency_key VARCHAR(100) UNIQUE,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_projects_created ON projects (created_at);

CREATE TABLE generation_jobs (
  id VARCHAR(36) PRIMARY KEY,
  project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  status VARCHAR(40) NOT NULL CHECK (status IN ('DRAFT','VALIDATING','QUEUED','SCRIPT_GENERATING',
    'AWAITING_STORYBOARD_APPROVAL','REFERENCE_GENERATING','SCENE_GENERATING','VOICE_GENERATING',
    'LIP_SYNC_GENERATING','ASSET_VALIDATING','COMPOSING','FINAL_VALIDATING','COMPLETED','PAUSED_QUOTA',
    'AWAITING_USER_APPROVAL','FAILED','CANCELLED')),
  current_step TEXT NOT NULL DEFAULT '',
  progress_metadata JSONB NOT NULL DEFAULT '{}',
  error_code VARCHAR(60),
  error_message TEXT,
  error_retryable BOOLEAN NOT NULL DEFAULT FALSE,
  paid_approved BOOLEAN NOT NULL DEFAULT FALSE,
  locked_until TIMESTAMPTZ,
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_jobs_project ON generation_jobs (project_id);
CREATE INDEX ix_jobs_status ON generation_jobs (status);

CREATE TABLE storyboards (
  id VARCHAR(36) PRIMARY KEY,
  project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  content_json JSONB NOT NULL,
  approved_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE (project_id, version)
);

CREATE TABLE scenes (
  id VARCHAR(36) PRIMARY KEY,
  project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  storyboard_id VARCHAR(36) NOT NULL REFERENCES storyboards(id) ON DELETE CASCADE,
  scene_number INTEGER NOT NULL CHECK (scene_number > 0),
  scene_type VARCHAR(20) NOT NULL CHECK (scene_type IN ('cinematic','presenter')),
  duration DOUBLE PRECISION NOT NULL CHECK (duration > 0),
  visual_prompt TEXT NOT NULL,
  narration_text TEXT NOT NULL DEFAULT '',
  camera_movement TEXT NOT NULL DEFAULT '',
  lighting TEXT NOT NULL DEFAULT '',
  environment TEXT NOT NULL DEFAULT '',
  characters TEXT NOT NULL DEFAULT '',
  transition VARCHAR(8) NOT NULL DEFAULT 'cut',
  status VARCHAR(20) NOT NULL,
  provider_name VARCHAR(60),
  provider_task_id TEXT,
  submit_state VARCHAR(20) NOT NULL DEFAULT '',
  submitted_at TIMESTAMPTZ,
  attempts INTEGER NOT NULL DEFAULT 0,
  error_code VARCHAR(60),
  error_message TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  UNIQUE (storyboard_id, scene_number)
);
CREATE INDEX ix_scenes_project ON scenes (project_id);

CREATE TABLE assets (
  id VARCHAR(36) PRIMARY KEY,
  project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  scene_id VARCHAR(36) REFERENCES scenes(id) ON DELETE SET NULL,
  asset_type VARCHAR(30) NOT NULL,
  storage_key TEXT NOT NULL UNIQUE,
  file_name VARCHAR(200) NOT NULL,
  mime_type VARCHAR(100) NOT NULL,
  file_size BIGINT NOT NULL DEFAULT 0,
  duration DOUBLE PRECISION,
  width INTEGER,
  height INTEGER,
  provider VARCHAR(60) NOT NULL,
  metadata_json JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_assets_project_type ON assets (project_id, asset_type);
CREATE INDEX ix_assets_scene ON assets (scene_id);

CREATE TABLE provider_calls (
  id VARCHAR(36) PRIMARY KEY,
  job_id VARCHAR(36) NOT NULL REFERENCES generation_jobs(id) ON DELETE CASCADE,
  scene_id VARCHAR(36) REFERENCES scenes(id) ON DELETE SET NULL,
  provider VARCHAR(60) NOT NULL,
  operation VARCHAR(40) NOT NULL,
  model VARCHAR(100) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL,
  request_metadata JSONB NOT NULL DEFAULT '{}',
  response_metadata JSONB NOT NULL DEFAULT '{}',
  error_code VARCHAR(60),
  duration_ms INTEGER NOT NULL DEFAULT 0,
  estimated_cost DOUBLE PRECISION,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_calls_job ON provider_calls (job_id);

CREATE TABLE provider_usage (
  id VARCHAR(36) PRIMARY KEY,
  provider VARCHAR(60) NOT NULL,
  observation VARCHAR(40) NOT NULL,
  value DOUBLE PRECISION,
  unavailable_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_usage_provider ON provider_usage (provider, created_at);

CREATE TABLE job_events (
  id VARCHAR(36) PRIMARY KEY,
  job_id VARCHAR(36) NOT NULL REFERENCES generation_jobs(id) ON DELETE CASCADE,
  from_status VARCHAR(40),
  to_status VARCHAR(40) NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  metadata_json JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_events_job ON job_events (job_id, created_at);

CREATE TABLE app_settings (
  id VARCHAR(36) PRIMARY KEY,
  key VARCHAR(60) NOT NULL UNIQUE,
  value_json JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);
