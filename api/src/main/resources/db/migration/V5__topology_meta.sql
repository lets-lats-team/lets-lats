-- 역할 확정 분석의 배관 잇기 미매칭 힌트 수(GET /api/analyses/{id}/topology). 첫 분석과 기존 행은 NULL
ALTER TABLE analysis ADD COLUMN topology_meta_json jsonb;
