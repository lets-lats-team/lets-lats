package com.latser.review;

import com.latser.common.UserRef;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ObjectNode;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Collection;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.stream.Collectors;

/** 검토 항목 조회(A04) */
@Repository
public class ReviewRepository {

    private static final String USER_HELD = "USER_HELD";
    private static final TypeReference<List<UUID>> IDS = new TypeReference<>() {
    };
    private static final TypeReference<List<ReviewItem.ModelCandidate>> CANDIDATES = new TypeReference<>() {
    };

    private final JdbcClient jdbc;
    private final JsonMapper json;

    ReviewRepository(JdbcClient jdbc, JsonMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    /** 계통의 항목과 계통에 속하지 않은 항목. systemKey가 null이면 계통에 속하지 않은 항목만 준다. 순서는 정하지 않는다 */
    public List<ReviewItem> items(UUID analysisId, String systemKey, ReviewStatus status) {
        record Found(ReviewItem item, List<UUID> sourceRefIds) {
        }
        List<Found> found = jdbc.sql("""
                        SELECT r.*, g.system_key, v.revision_no, v.changed_by, u.display_name, v.reason, v.created_at AS changed_at
                        FROM review_item r
                        LEFT JOIN system_graph g ON g.id = r.system_graph_id
                        LEFT JOIN LATERAL (SELECT * FROM review_revision h WHERE h.analysis_id = r.analysis_id AND h.item_id = r.id
                                           ORDER BY h.revision_no DESC LIMIT 1) v ON true
                        LEFT JOIN app_user u ON u.id = v.changed_by
                        WHERE r.analysis_id = :analysis
                          AND (r.system_graph_id IS NULL OR g.system_key = CAST(:system AS text))
                          AND (CAST(:status AS text) IS NULL OR r.status = CAST(:status AS text))""")
                .param("analysis", analysisId).param("system", systemKey).param("status", status == null ? null : status.name())
                .query((rs, n) -> new Found(item(rs), json.readValue(rs.getString("source_ref_ids"), IDS)))
                .list();
        Map<UUID, SourceRef> refs = sourceRefs(found.stream().flatMap(f -> f.sourceRefIds().stream()).collect(Collectors.toSet()));
        return found.stream()
                .map(f -> f.item().withSourceRefs(f.sourceRefIds().stream().map(refs::get).filter(Objects::nonNull).toList()))
                .toList();
    }

    private ReviewItem item(ResultSet rs) throws SQLException {
        String systemKey = rs.getString("system_key");
        String targetKey = rs.getString("target_key");
        String holdCode = rs.getString("hold_code");
        String verdict = rs.getString("verdict");
        JsonNode original = json.readTree(rs.getString("original_json"));
        ReviewValue value = value(rs.getString("original_json"));
        UUID changedBy = rs.getObject("changed_by", UUID.class);
        ReviewItem.Revision last = changedBy == null ? null : new ReviewItem.Revision(rs.getInt("revision_no"),
                new UserRef(changedBy, rs.getString("display_name")), rs.getString("reason"),
                rs.getTimestamp("changed_at").toInstant());
        boolean equipment = value instanceof ReviewValue.Equipment;
        JsonNode typeText = original.path("typeText");
        JsonNode candidates = original.path("modelCandidates");
        return new ReviewItem(rs.getObject("id", UUID.class), systemKey, targetKey, elementId(systemKey, targetKey),
                ReviewItemKind.valueOf(rs.getString("kind")), ReviewStatus.valueOf(rs.getString("status")),
                verdict == null ? null : Verdict.valueOf(verdict), value, value(rs.getString("adopted_json")), holdCode,
                // 수정이나 확정은 USER_HELD를 지우므로 USER_HELD의 마지막 이력은 보류다
                USER_HELD.equals(holdCode) && last != null ? last.reason() : null,
                rs.getBoolean("shd_required"), List.of(), last,
                equipment && typeText.isString() ? typeText.asString() : null,
                !equipment ? null : candidates.isArray() ? json.readerFor(CANDIDATES).readValue(candidates) : List.of());
    }

    /** 검토 항목 키는 `계통:요소:값`이다. 단위는 도면 전체의 값이라 미리보기 요소가 없다 */
    private static String elementId(String systemKey, String targetKey) {
        if (systemKey == null || !targetKey.startsWith(systemKey + ":")) {
            return null;
        }
        String element = targetKey.substring(systemKey.length() + 1).split(":", 2)[0];
        return element.equals("unit") ? null : element;
    }

    private ReviewValue value(String stored) {
        return stored == null ? null : json.readValue(stored, ReviewValue.class);
    }

    private Map<UUID, SourceRef> sourceRefs(Collection<UUID> ids) {
        Map<UUID, SourceRef> refs = new HashMap<>();
        if (!ids.isEmpty()) {
            jdbc.sql("SELECT id, document_id, kind, location_json FROM source_ref WHERE id IN (:ids)").param("ids", ids)
                    .query(rs -> {
                        ObjectNode node = (ObjectNode) json.readTree(rs.getString("location_json"));
                        node.put("kind", rs.getString("kind")).put("sourceRefId", rs.getString("id"))
                                .put("documentId", rs.getString("document_id"));
                        refs.put(rs.getObject("id", UUID.class), json.treeToValue(node, SourceRef.class));
                    });
        }
        return refs;
    }
}
