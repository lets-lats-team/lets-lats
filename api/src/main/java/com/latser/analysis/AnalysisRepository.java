package com.latser.analysis;

import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
class AnalysisRepository {

    record Row(UUID id, UUID projectId, AnalysisState state, String stage, String errorCode, int attemptNo,
               int reviewVersion, int compareVersion, String inputJson, String suggestedInputsJson) {
    }

    record LayerRow(String name, String entityCounts, String textSamples, String role, String aiCandidates) {
    }

    record SystemRow(String systemKey, String graphJson) {
    }

    private final JdbcClient jdbc;

    AnalysisRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    boolean drawingExists(UUID projectId, UUID drawingId) {
        return jdbc.sql("SELECT count(*) FROM document WHERE project_id = ? AND id = ? AND role = 'DRAWING'")
                .params(projectId, drawingId).query(Long.class).single() > 0;
    }

    record Requested(AnalysisAccepted accepted, String requestHash) {
    }

    Optional<Requested> findByRequest(UUID projectId, UUID requestId) {
        return jdbc.sql("SELECT id, state, request_hash FROM analysis WHERE project_id = ? AND request_id = ?")
                .params(projectId, requestId)
                .query((rs, n) -> new Requested(new AnalysisAccepted(rs.getObject("id", UUID.class),
                        AnalysisState.valueOf(rs.getString("state"))), rs.getString("request_hash")))
                .optional();
    }

    /** 선택 문서가 모두 이 프로젝트의 문서인지. input_json 안의 ID에는 FK가 없다 */
    boolean documentsExist(UUID projectId, List<UUID> documentIds) {
        Set<UUID> ids = Set.copyOf(documentIds);
        if (ids.isEmpty()) {
            return true;
        }
        long found = jdbc.sql("SELECT count(*) FROM document WHERE project_id = :project AND id IN (:ids)")
                .param("project", projectId).param("ids", ids).query(Long.class).single();
        return found == ids.size();
    }

    /** 같은 requestId의 동시 요청은 UNIQUE 충돌이라 넣지 않는다. 호출한 쪽이 requestId로 다시 찾는다 */
    void insertIfAbsent(UUID projectId, UUID drawingId, String inputJson, UUID requestId, String requestHash) {
        jdbc.sql("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                VALUES (?, ?, ?, ?::jsonb, ?, ?, 'QUEUED')
                ON CONFLICT (project_id, request_id) DO NOTHING""")
                .params(UUID.randomUUID(), projectId, drawingId, inputJson, requestId, requestHash)
                .update();
    }

    Optional<Row> find(UUID id) {
        return jdbc.sql("""
                SELECT id, project_id, state, stage, error_code, attempt_no, review_version, compare_version, input_json,
                       suggested_inputs_json
                FROM analysis WHERE id = ?""")
                .param(id)
                .query((rs, n) -> new Row(rs.getObject("id", UUID.class), rs.getObject("project_id", UUID.class),
                        AnalysisState.valueOf(rs.getString("state")), rs.getString("stage"), rs.getString("error_code"),
                        rs.getInt("attempt_no"), rs.getInt("review_version"), rs.getInt("compare_version"),
                        rs.getString("input_json"), rs.getString("suggested_inputs_json")))
                .optional();
    }

    List<LayerRow> layers(UUID analysisId) {
        return jdbc.sql("""
                SELECT layer_name, entity_counts, text_samples, role, ai_candidates FROM drawing_layer
                WHERE analysis_id = ? ORDER BY layer_name""")
                .param(analysisId)
                .query((rs, n) -> new LayerRow(rs.getString("layer_name"), rs.getString("entity_counts"),
                        rs.getString("text_samples"), rs.getString("role"), rs.getString("ai_candidates")))
                .list();
    }

    List<SystemRow> systems(UUID analysisId) {
        return jdbc.sql("SELECT system_key, graph_json FROM system_graph WHERE analysis_id = ? ORDER BY system_key")
                .param(analysisId)
                .query((rs, n) -> new SystemRow(rs.getString("system_key"), rs.getString("graph_json")))
                .list();
    }
}
