package com.latser.analysis;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.NotFoundException;

@Repository
class AnalysisRepository {

    record Row(UUID id, UUID projectId, AnalysisState state, String stage, String errorCode, int attemptNo,
               int reviewVersion, int compareVersion, String inputJson, String suggestedInputsJson, String topologyMetaJson) {
    }

    record GraphRow(String systemKey, String graphJson) {
    }

    record TopologySnapshot(Row analysis, List<GraphRow> graphs) {
    }

    record LayerRow(String name, String entityCounts, String textSamples, String role, String aiCandidates) {
    }

    /** candidateIndoor: 실외기까지 이어지지 않아 root가 없는 계통에서 찾은 실내기 수 */
    record SystemRow(String systemKey, String outdoorTag, String rootJson, String equipment, int candidateIndoor, int pending, int held, int unconfirmed, String floorNames) {
    }

    private final JdbcClient jdbc;

    AnalysisRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    private boolean drawingExists(UUID projectId, UUID drawingId) {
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
    private boolean documentsExist(UUID projectId, List<UUID> documentIds) {
        Set<UUID> ids = Set.copyOf(documentIds);
        if (ids.isEmpty()) {
            return true;
        }
        long found = jdbc.sql("SELECT count(*) FROM document WHERE project_id = :project AND id IN (:ids)")
                .param("project", projectId).param("ids", ids).query(Long.class).single();
        return found == ids.size();
    }

    /** 같은 requestId의 동시 요청은 UNIQUE 충돌이라 넣지 않는다. 호출한 쪽이 requestId로 다시 찾는다 */
    @Transactional
    void insertIfAbsent(UUID projectId, UUID drawingId, List<UUID> documentIds, String inputJson,
                        UUID requestId, String requestHash) {
        // 선택 문서에는 외래 키가 없어 문서 확인부터 분석 등록까지 같은 작업의 삭제를 막는다.
        boolean exists = jdbc.sql("SELECT 1 FROM project WHERE id = ? FOR SHARE")
                .param(projectId).query(Integer.class).optional().isPresent();
        if (!exists || !drawingExists(projectId, drawingId) || !documentsExist(projectId, documentIds)) {
            throw new NotFoundException();
        }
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
                       suggested_inputs_json, topology_meta_json
                FROM analysis WHERE id = ?""")
                .param(id)
                .query((rs, n) -> new Row(rs.getObject("id", UUID.class), rs.getObject("project_id", UUID.class),
                        AnalysisState.valueOf(rs.getString("state")), rs.getString("stage"), rs.getString("error_code"),
                        rs.getInt("attempt_no"), rs.getInt("review_version"), rs.getInt("compare_version"),
                        rs.getString("input_json"), rs.getString("suggested_inputs_json"), rs.getString("topology_meta_json")))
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
        return jdbc.sql("""
                SELECT g.system_key, g.graph_json -> 'outdoor' ->> 'tag' AS tag, COALESCE(g.graph_json -> 'root', 'null') AS root,
                       COALESCE(g.graph_json -> 'floorNames', '[]') AS floor_names,
                       jsonb_path_query_array(g.graph_json, '$.nodes[*] ? (@.kind == "INDOOR" || @.kind == "OUTDOOR")') AS equipment,
                       jsonb_array_length(jsonb_path_query_array(g.graph_json, '$.candidates[*] ? (@.kind == "INDOOR")')) AS indoor,
                       count(r.id) FILTER (WHERE r.status = 'PENDING') AS pending,
                       count(r.id) FILTER (WHERE r.status = 'HELD') AS held,
                       count(r.id) FILTER (WHERE r.shd_required AND r.status <> 'CONFIRMED') AS unconfirmed
                FROM system_graph g LEFT JOIN review_item r ON r.system_graph_id = g.id
                WHERE g.analysis_id = ? GROUP BY g.id""")
                .param(analysisId)
                .query((rs, n) -> new SystemRow(rs.getString("system_key"), rs.getString("tag"), rs.getString("root"), rs.getString("equipment"),
                        rs.getInt("indoor"), rs.getInt("pending"), rs.getInt("held"), rs.getInt("unconfirmed"), rs.getString("floor_names")))
                .list();
    }

    /** 계통과 길이 종류별 합계. 채택값이 원본보다 먼저이고 보류한 값과 못 구한 값은 더하지 않는다 */
    Map<String, List<SystemSummary.LengthSummary>> lengths(UUID analysisId) {
        record Found(String systemKey, SystemSummary.LengthSummary summary) {
        }
        return jdbc.sql("""
                SELECT g.system_key, v.value ->> 'lengthKind' AS kind, count(*) AS segments, sum((v.value ->> 'lengthM')::numeric) AS total
                FROM review_item r JOIN system_graph g ON g.id = r.system_graph_id,
                     LATERAL (SELECT COALESCE(r.adopted_json, r.original_json) AS value) v
                WHERE r.analysis_id = ? AND r.status <> 'HELD' AND v.value ->> 'valueType' = 'SEGMENT_LENGTH'
                  AND v.value ->> 'lengthM' IS NOT NULL
                GROUP BY 1, 2 ORDER BY 1, 2""")
                .param(analysisId)
                .query((rs, n) -> new Found(rs.getString("system_key"), new SystemSummary.LengthSummary(
                        LengthKind.valueOf(rs.getString("kind")), rs.getInt("segments"), rs.getDouble("total"))))
                .list().stream()
                .collect(Collectors.groupingBy(Found::systemKey, Collectors.mapping(Found::summary, Collectors.toList())));
    }

    Optional<String> graph(UUID analysisId, String systemKey) {
        return jdbc.sql("SELECT graph_json FROM system_graph WHERE analysis_id = ? AND system_key = ?")
                .params(analysisId, systemKey).query(String.class).optional();
    }

    List<GraphRow> graphs(UUID analysisId) {
        return jdbc.sql("SELECT system_key, graph_json FROM system_graph WHERE analysis_id = ?")
                .param(analysisId)
                .query((rs, n) -> new GraphRow(rs.getString("system_key"), rs.getString("graph_json")))
                .list();
    }

    /** 분석 소유자, 상태, 미매칭 메타데이터, 계통 그래프를 한 REPEATABLE_READ 스냅샷에서 읽는다(삭제 경합 방지) */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public TopologySnapshot readTopology(UUID analysisId, UUID userId) {
        UUID owner = jdbc.sql("""
                        SELECT p.owner_id FROM analysis a JOIN project p ON p.id = a.project_id
                        WHERE a.id = ?""")
                .param(analysisId)
                .query(UUID.class)
                .optional()
                .orElseThrow(NotFoundException::new);
        if (!owner.equals(userId)) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
        Row row = find(analysisId).orElseThrow(NotFoundException::new);
        if (row.state() != AnalysisState.REVIEW || row.stage() != null) {
            throw new ApiException(ErrorCode.ANALYSIS_NOT_READY, Map.of("currentState", row.state().name()));
        }
        return new TopologySnapshot(row, graphs(analysisId));
    }
}
