-- 첫 스키마. DB 설계(docs/db/schema-v2.sql)와 같은 내용이다. 병합된 뒤에는 고치지 않고 다음 버전 파일로 바꾼다.
CREATE TABLE app_user (
  id uuid PRIMARY KEY, auth_subject text NOT NULL UNIQUE,
  role text NOT NULL CHECK (role IN ('USER','VERIFIER'))
);

CREATE TABLE project (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL REFERENCES app_user(id),
  name text NOT NULL, external_ref text, ai_enabled boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE document (
  id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES project(id),
  role text NOT NULL CHECK (role IN ('DRAWING','BOQ','SPEC','NOTICE')),
  object_key text NOT NULL UNIQUE, file_name text NOT NULL,
  file_size bigint NOT NULL CHECK (file_size > 0), sha256 text,
  revision_label text, scope_json jsonb NOT NULL DEFAULT '{}',
  request_id uuid NOT NULL, request_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, request_id), UNIQUE (project_id, id)
);
CREATE TABLE analysis (
  id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES project(id),
  drawing_id uuid NOT NULL, input_json jsonb NOT NULL,
  request_id uuid NOT NULL, request_hash text NOT NULL,
  parser_version text,
  state text NOT NULL CHECK (state IN ('QUEUED','RUNNING','REVIEW','FAILED')),
  stage text, error_code text, review_version int NOT NULL DEFAULT 0, compare_version int NOT NULL DEFAULT 0,
  compare_attempt_no int NOT NULL DEFAULT 0,
  attempt_no int NOT NULL DEFAULT 0, lease_until timestamptz,
  ai_config_json jsonb, reuse_key text, reused_from uuid REFERENCES analysis(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz, finished_at timestamptz,
  FOREIGN KEY (project_id, drawing_id) REFERENCES document(project_id,id),
  UNIQUE (project_id, request_id), UNIQUE (project_id, id)
);
CREATE INDEX ix_analysis_project_created ON analysis(project_id, created_at DESC);
CREATE INDEX ix_analysis_queue ON analysis(created_at) WHERE state IN ('QUEUED','RUNNING');
CREATE INDEX ix_analysis_reuse ON analysis(reuse_key) WHERE state = 'REVIEW';
CREATE TABLE system_graph (
  id uuid PRIMARY KEY, analysis_id uuid NOT NULL REFERENCES analysis(id),
  system_key text NOT NULL, graph_json jsonb NOT NULL,
  UNIQUE (analysis_id, system_key), UNIQUE (analysis_id, id)
);

CREATE TABLE drawing_layer (
  analysis_id uuid NOT NULL REFERENCES analysis(id),
  layer_name text NOT NULL, entity_counts jsonb NOT NULL,
  text_samples jsonb NOT NULL DEFAULT '[]',
  role text CHECK (role IN ('REFRIGERANT_PIPE','DRAIN_PIPE','BRANCH_FITTING','UNIT_LABEL',
    'PIPE_TAG','LEGEND_TABLE','DEMOLITION','ROOM_NAME','ARCH_BACKGROUND',
    'ANNOTATION','TITLE_BLOCK','UNKNOWN')),
  ai_candidates jsonb,
  PRIMARY KEY (analysis_id, layer_name)
);

CREATE TABLE source_ref (
  id uuid PRIMARY KEY, document_id uuid REFERENCES document(id),
  kind text NOT NULL CHECK (kind IN ('CAD','PDF','XLSX','HWP','AI','MANUAL')),
  CHECK (kind = 'MANUAL' OR document_id IS NOT NULL),
  location_json jsonb NOT NULL
);

CREATE TABLE document_value (
  id uuid PRIMARY KEY, analysis_id uuid NOT NULL REFERENCES analysis(id),
  source_ref_id uuid NOT NULL REFERENCES source_ref(id),
  value_key text NOT NULL, raw_value text NOT NULL,
  normalized_json jsonb, condition_json jsonb
);
CREATE INDEX ix_document_value_analysis ON document_value(analysis_id, value_key);
CREATE TABLE review_item (
  id uuid PRIMARY KEY, analysis_id uuid NOT NULL REFERENCES analysis(id),
  system_graph_id uuid, target_key text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('CAD_VALUE','COMPARISON','LEGEND')),
  status text NOT NULL CHECK (status IN ('PENDING','CONFIRMED','HELD')),
  verdict text CHECK (verdict IN ('MATCH','DIFFERENT','CONDITION_UNMET','NOT_COMPARABLE')),
  original_json jsonb NOT NULL, adopted_json jsonb,
  hold_code text, source_ref_ids jsonb NOT NULL DEFAULT '[]',
  shd_required boolean NOT NULL DEFAULT false,
  CHECK (kind <> 'CAD_VALUE' OR system_graph_id IS NOT NULL),
  CHECK (NOT shd_required OR kind = 'CAD_VALUE'),
  CHECK (status <> 'CONFIRMED' OR adopted_json IS NOT NULL),
  FOREIGN KEY (analysis_id, system_graph_id) REFERENCES system_graph(analysis_id,id),
  UNIQUE (analysis_id, id), UNIQUE (analysis_id, target_key)
);
CREATE INDEX ix_review_item_query ON review_item(analysis_id, status);
CREATE TABLE review_revision (
  analysis_id uuid NOT NULL, revision_no int NOT NULL CHECK (revision_no > 0),
  item_id uuid NOT NULL, changed_by uuid NOT NULL REFERENCES app_user(id),
  before_json jsonb NOT NULL, after_json jsonb NOT NULL,
  reason text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (analysis_id, revision_no, item_id),
  FOREIGN KEY (analysis_id,item_id) REFERENCES review_item(analysis_id,id)
);

CREATE TABLE export_run (
  id uuid PRIMARY KEY, analysis_id uuid NOT NULL,
  system_graph_id uuid NOT NULL, review_version int NOT NULL,
  request_id uuid NOT NULL, request_hash text NOT NULL,
  format text NOT NULL CHECK (format IN ('CSV','PDF','SHD')),
  state text NOT NULL CHECK (state IN ('QUEUED','RUNNING','READY','FAILED')),
  snapshot_json jsonb NOT NULL, target_version text, module_version text,
  object_key text UNIQUE, checksum_sha256 text, error_code text,
  attempt_no int NOT NULL DEFAULT 0, lease_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
  FOREIGN KEY (analysis_id, system_graph_id) REFERENCES system_graph(analysis_id,id),
  UNIQUE (analysis_id, request_id),
  CHECK (format <> 'SHD' OR target_version IS NOT NULL),
  CHECK (state <> 'READY' OR (object_key IS NOT NULL AND checksum_sha256 IS NOT NULL))
);
CREATE INDEX ix_export_queue ON export_run(created_at) WHERE state IN ('QUEUED','RUNNING');
CREATE TABLE lats_check (
  id uuid PRIMARY KEY, export_id uuid NOT NULL REFERENCES export_run(id),
  checked_by uuid NOT NULL REFERENCES app_user(id),
  app_version text NOT NULL, result text NOT NULL CHECK (result IN ('PASS','FAIL')),
  file_sha256 text NOT NULL, checks_json jsonb NOT NULL, evidence_key text,
  checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_lats_check_export ON lats_check(export_id, checked_at DESC);
CREATE TABLE event_log (
  id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES project(id),
  analysis_id uuid, actor_id uuid REFERENCES app_user(id),
  event_type text NOT NULL, stage text, error_code text,
  duration_ms bigint CHECK (duration_ms >= 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (project_id,analysis_id) REFERENCES analysis(project_id,id)
);
CREATE INDEX ix_event_project_time ON event_log(project_id, created_at);
