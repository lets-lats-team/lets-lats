-- 로그인(DB 설계 v0.7 D00, D12, D12A). V1, V2는 병합된 뒤라 고치지 않고 여기서 더한다
ALTER TABLE app_user
  ADD COLUMN password_hash text,
  ADD COLUMN display_name text NOT NULL DEFAULT '',
  ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();

-- Spring Session JDBC 표준 구조. 이름을 바꾸면 라이브러리 설정을 따로 해야 한다
CREATE TABLE spring_session (
  primary_id char(36) PRIMARY KEY, session_id char(36) NOT NULL,
  creation_time bigint NOT NULL, last_access_time bigint NOT NULL,
  max_inactive_interval int NOT NULL, expiry_time bigint NOT NULL,
  principal_name varchar(100)
);
CREATE UNIQUE INDEX spring_session_ix1 ON spring_session(session_id);
CREATE INDEX spring_session_ix2 ON spring_session(expiry_time);
CREATE INDEX spring_session_ix3 ON spring_session(principal_name);
CREATE TABLE spring_session_attributes (
  session_primary_id char(36) NOT NULL REFERENCES spring_session(primary_id) ON DELETE CASCADE,
  attribute_name varchar(200) NOT NULL, attribute_bytes bytea NOT NULL,
  PRIMARY KEY (session_primary_id, attribute_name)
);
