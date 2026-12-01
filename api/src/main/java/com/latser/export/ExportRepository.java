package com.latser.export;

import java.time.Instant;
import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
class ExportRepository {

    record SystemRow(UUID id, String graphJson) {
    }

    record Row(UUID id, UUID analysisId, ExportFormat format, ExportState state, String systemKey, int reviewVersion,
               String targetVersion, String objectKey, String sha256, String errorCode, Instant createdAt) {
    }

    private final JdbcClient jdbc;

    ExportRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    Optional<Integer> reviewVersion(UUID analysisId) {
        return jdbc.sql("SELECT review_version FROM analysis WHERE id = ?").param(analysisId).query(Integer.class).optional();
    }

    Optional<SystemRow> system(UUID analysisId, String systemKey) {
        return jdbc.sql("SELECT id, graph_json FROM system_graph WHERE analysis_id = ? AND system_key = ?")
                .params(analysisId, systemKey)
                .query((rs, n) -> new SystemRow(rs.getObject("id", UUID.class), rs.getString("graph_json")))
                .optional();
    }

    Optional<ExportAccepted> findByRequest(UUID analysisId, UUID requestId) {
        return jdbc.sql("SELECT id, state FROM export_run WHERE analysis_id = ? AND request_id = ?")
                .params(analysisId, requestId)
                .query((rs, n) -> new ExportAccepted(rs.getObject("id", UUID.class), ExportState.valueOf(rs.getString("state"))))
                .optional();
    }

    /** 같은 requestId의 동시 요청은 UNIQUE 충돌이라 넣지 않는다. 호출한 쪽이 requestId로 다시 찾는다 */
    void insertIfAbsent(UUID analysisId, SystemRow system, int reviewVersion, CreateExportRequest.Shd request,
                        String requestHash) {
        jdbc.sql("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash,
                                        format, state, snapshot_json, target_version)
                VALUES (?, ?, ?, ?, ?, ?, 'SHD', 'QUEUED', ?::jsonb, ?)
                ON CONFLICT (analysis_id, request_id) DO NOTHING""")
                .params(UUID.randomUUID(), analysisId, system.id(), reviewVersion, request.requestId(), requestHash,
                        system.graphJson(), request.targetVersion())
                .update();
    }

    Optional<Row> find(UUID id) {
        return jdbc.sql("""
                SELECT e.id, e.analysis_id, e.format, e.state, g.system_key, e.review_version, e.target_version,
                       e.object_key, e.checksum_sha256, e.error_code, e.created_at
                FROM export_run e JOIN system_graph g ON g.id = e.system_graph_id
                WHERE e.id = ?""")
                .param(id)
                .query((rs, n) -> new Row(rs.getObject("id", UUID.class), rs.getObject("analysis_id", UUID.class),
                        ExportFormat.valueOf(rs.getString("format")), ExportState.valueOf(rs.getString("state")),
                        rs.getString("system_key"), rs.getInt("review_version"), rs.getString("target_version"),
                        rs.getString("object_key"), rs.getString("checksum_sha256"), rs.getString("error_code"),
                        rs.getTimestamp("created_at").toInstant()))
                .optional();
    }
}
