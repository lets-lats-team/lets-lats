package com.latser.review;

import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.UserRef;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ObjectNode;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

/** 검토 항목 조회(A04)와 저장(A05) */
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
                equipment && original.path("requirements").isObject()
                        ? json.treeToValue(original.path("requirements"), ReviewItem.EquipmentRequirements.class) : null,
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

    private record Stored(ReviewStatus status, ReviewValue original, ReviewValue adopted, String holdCode, boolean shdRequired,
                          boolean traced, List<UUID> sourceRefIds) {

        Stored with(ReviewStatus status, ReviewValue adopted, String holdCode) {
            return new Stored(status, original, adopted, holdCode, shdRequired, traced, sourceRefIds);
        }
    }

    /** A05. 값, 이력, 새 검토 버전을 한 트랜잭션에 쓴다. 하나라도 틀리면 아무것도 바꾸지 않는다 */
    @Transactional
    public int save(UUID analysisId, SaveReviewsRequest request, UUID userId) {
        List<ReviewChange> changes = request.items();
        Set<UUID> ids = new HashSet<>();
        for (int i = 0; i < changes.size(); i++) {
            if (!ids.add(changes.get(i).itemId())) {
                throw new InvalidRequestException("items[%d].itemId".formatted(i), "같은 항목을 한 번에 두 번 바꿀 수 없습니다.");
            }
        }
        // 재대조 저장, A06과 같은 순서로 analysis 행을 먼저 잠근다. 검토 항목은 그 뒤에 읽는다
        int version = jdbc.sql("""
                        UPDATE analysis SET review_version = review_version + 1, compare_attempt_no = 0
                        WHERE id = ? AND review_version = ? AND state = 'REVIEW' RETURNING review_version""")
                .params(analysisId, request.reviewVersion()).query(Integer.class).optional()
                .orElseThrow(() -> notSaved(analysisId));

        Map<UUID, Stored> stored = new HashMap<>();
        jdbc.sql("""
                        SELECT r.*, g.id IS NULL OR jsonb_exists(g.graph_json, 'root') AS traced
                        FROM review_item r LEFT JOIN system_graph g ON g.id = r.system_graph_id
                        WHERE r.analysis_id = :analysis AND r.id IN (:ids)""")
                .param("analysis", analysisId).param("ids", ids)
                .query(rs -> {
                    stored.put(rs.getObject("id", UUID.class), new Stored(ReviewStatus.valueOf(rs.getString("status")),
                            value(rs.getString("original_json")), value(rs.getString("adopted_json")), rs.getString("hold_code"),
                            rs.getBoolean("shd_required"), rs.getBoolean("traced"), json.readValue(rs.getString("source_ref_ids"), IDS)));
                });
        if (stored.size() != ids.size()) {
            throw new NotFoundException();
        }
        for (int i = 0; i < changes.size(); i++) {
            save(analysisId, version, userId, changes.get(i), stored.get(changes.get(i).itemId()), "items[%d]".formatted(i));
        }
        return version;
    }

    private ApiException notSaved(UUID analysisId) {
        record Current(String state, int reviewVersion) {
        }
        Current now = jdbc.sql("SELECT state, review_version FROM analysis WHERE id = ?").param(analysisId)
                .query((rs, n) -> new Current(rs.getString(1), rs.getInt(2))).optional().orElseThrow(NotFoundException::new);
        return now.state().equals("REVIEW")
                ? new ApiException(ErrorCode.REVIEW_VERSION_CONFLICT, Map.of("currentReviewVersion", now.reviewVersion()))
                : new ApiException(ErrorCode.ANALYSIS_NOT_READY, Map.of("currentState", now.state()));
    }

    private void save(UUID analysisId, int version, UUID userId, ReviewChange change, Stored before, String field) {
        Stored after = switch (change) {
            case ReviewChange.Edit edit -> {
                ReviewValues.check(edit.value(), before.original(), false, field);
                yield before.with(ReviewStatus.PENDING, edit.value(), null);
            }
            case ReviewChange.Confirm confirm -> {
                // 실외기부터 실내기까지 이어지지 않은 계통은 값을 다 채워도 SHD로 낼 수 없다
                if (before.shdRequired() && !before.traced()) {
                    throw new InvalidRequestException(field + ".itemId", "배관이 실외기부터 실내기까지 이어지지 않은 계통이라 확정할 수 없습니다.");
                }
                ReviewValue value = confirm.value() != null ? confirm.value()
                        : before.adopted() != null ? before.adopted() : before.original();
                ReviewValues.check(value, before.original(), before.shdRequired(), field);
                yield before.with(ReviewStatus.CONFIRMED, value, null);
            }
            case ReviewChange.Hold hold -> before.with(ReviewStatus.HELD, before.adopted(), USER_HELD);
        };
        Set<UUID> refs = new LinkedHashSet<>(before.sourceRefIds());
        refs.addAll(evidence(analysisId, change, field));
        jdbc.sql("""
                        UPDATE review_item SET status = ?, adopted_json = ?::jsonb, hold_code = ?, source_ref_ids = ?::jsonb
                        WHERE analysis_id = ? AND id = ?""")
                .params(Arrays.asList(after.status().name(), after.adopted() == null ? null : write(after.adopted()),
                        after.holdCode(), json.writeValueAsString(refs), analysisId, change.itemId()))
                .update();
        jdbc.sql("""
                        INSERT INTO review_revision (analysis_id, revision_no, item_id, changed_by, before_json, after_json, reason)
                        VALUES (?, ?, ?, ?, ?::jsonb, ?::jsonb, ?)""")
                .params(analysisId, version, change.itemId(), userId, state(before), state(after), change.reason())
                .update();
    }

    /** 이 변경이 더하는 근거. 담당자 입력은 MANUAL 근거로 새로 저장한다 */
    private List<UUID> evidence(UUID analysisId, ReviewChange change, String field) {
        List<UUID> ids = new ArrayList<>(change.sourceRefIds() == null ? Set.of() : new LinkedHashSet<>(change.sourceRefIds()));
        if (!ids.isEmpty()) {
            // 근거에는 프로젝트가 없어 문서나 검토 항목으로 이 프로젝트의 것인지 본다
            long known = jdbc.sql("""
                            SELECT count(*) FROM source_ref s
                            JOIN analysis a ON a.id = :analysis
                            LEFT JOIN document d ON d.id = s.document_id
                            WHERE s.id IN (:ids) AND (d.project_id = a.project_id OR EXISTS (
                                SELECT 1 FROM review_item r JOIN analysis b ON b.id = r.analysis_id
                                WHERE b.project_id = a.project_id AND r.source_ref_ids @> to_jsonb(s.id::text)))""")
                    .param("analysis", analysisId).param("ids", ids).query(Long.class).single();
            if (known != ids.size()) {
                throw new InvalidRequestException(field + ".sourceRefIds", "이 프로젝트의 근거가 아닙니다.");
            }
        }
        if (change.manualEvidence() != null) {
            UUID id = UUID.randomUUID();
            jdbc.sql("INSERT INTO source_ref (id, kind, location_json) VALUES (?, 'MANUAL', ?::jsonb)")
                    .params(id, json.writeValueAsString(change.manualEvidence())).update();
            ids.add(id);
        }
        return ids;
    }

    /** 이력에 남기는 한 시점의 모습 */
    private String state(Stored s) {
        ObjectNode node = json.createObjectNode().put("status", s.status().name()).put("holdCode", s.holdCode());
        node.set("adopted", s.adopted() == null ? null : json.readTree(write(s.adopted())));
        return json.writeValueAsString(node);
    }

    /** valueType이 빠지지 않게 ReviewValue로 쓴다 */
    private String write(ReviewValue value) {
        return json.writerFor(ReviewValue.class).writeValueAsString(value);
    }
}
