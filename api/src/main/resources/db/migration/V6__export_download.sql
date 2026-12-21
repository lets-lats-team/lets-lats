ALTER TABLE export_run ADD COLUMN downloaded_at timestamptz;
ALTER TABLE export_run ADD COLUMN download_receipt uuid;
ALTER TABLE export_run ADD CONSTRAINT export_download_ready
    CHECK (downloaded_at IS NULL OR (format = 'SHD' AND state = 'READY'));

CREATE VIEW system_shd_status AS
SELECT g.id, g.analysis_id,
       NOT COALESCE(g.graph_json ->> 'holdReason' = 'NO_OUTDOOR'
           AND g.graph_json -> 'candidates' = '[]'::jsonb
           AND g.graph_json -> 'nodes' = '[]'::jsonb
           AND NOT jsonb_path_exists(g.graph_json,
               '$.terminals[*] ? (@.kind == "INDOOR" || @.kind == "OUTDOOR" || @.kind == "UNIT" || @.kind == "PENDING_UNIT")'), false) AS target,
       jsonb_typeof(g.graph_json -> 'root') = 'object' AS connected,
       COALESCE((SELECT max(v.revision_no)
                 FROM review_revision v JOIN review_item r ON r.analysis_id = v.analysis_id AND r.id = v.item_id
                 WHERE v.analysis_id = g.analysis_id AND r.system_graph_id = g.id AND r.kind = 'CAD_VALUE'), 0) AS last_review_version
FROM system_graph g;
