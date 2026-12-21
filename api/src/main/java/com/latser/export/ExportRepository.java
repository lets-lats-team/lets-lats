package com.latser.export;

import com.latser.analysis.ElementKind;
import com.latser.analysis.NaturalOrder;
import com.latser.catalog.Catalog;
import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.Problem;
import com.latser.common.Skeleton;
import com.latser.review.ReviewItemKind;
import com.latser.review.ReviewStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.time.Instant;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.Stream;

@Repository
class ExportRepository {

    record Row(UUID id, UUID analysisId, ExportFormat format, ExportState state, String systemKey, int reviewVersion,
               String targetVersion, boolean draft, String objectKey, String sha256, String errorCode, Instant createdAt,
               Instant downloadedAt, UUID downloadReceipt, boolean current) {
    }

    private final JdbcClient jdbc;
    private final JsonMapper json;
    private final Catalog catalog;

    ExportRepository(JdbcClient jdbc, JsonMapper json, Catalog catalog) {
        this.jdbc = jdbc;
        this.json = json;
        this.catalog = catalog;
    }

    /** A06. 검사와 스냅샷 저장을 한 트랜잭션에서 한다. A05와 같은 순서로 analysis 행을 먼저 잠가 그 사이 검토가 바뀌지 않는다 */
    @Transactional
    public ExportAccepted create(UUID analysisId, CreateExportRequest.Shd request) {
        record Current(String state, String stage, int reviewVersion) {
        }
        Current now = jdbc.sql("SELECT state, stage, review_version FROM analysis WHERE id = ? FOR SHARE").param(analysisId)
                .query((rs, n) -> new Current(rs.getString(1), rs.getString(2), rs.getInt(3)))
                .optional().orElseThrow(NotFoundException::new);
        String requestHash = Skeleton.sha256Hex(json.writeValueAsString(request));
        // 다시 보낸 요청은 그 사이 검토가 바뀌었어도 처음 만든 출력을 준다
        Optional<ExportAccepted> existing = findByRequest(analysisId, request.requestId(), requestHash);
        if (existing.isPresent()) {
            return existing.get();
        }
        if (!catalog.latsVersion().equals(request.targetVersion())) {
            throw new InvalidRequestException("targetVersion", "LATS %s용으로만 만들 수 있습니다.".formatted(catalog.latsVersion()));
        }
        // 레이어 역할을 정하기 전의 계통은 도면과 무관한 고정 계통이다
        if (!now.state().equals("REVIEW") || "LAYER_ROLES".equals(now.stage())) {
            throw notReady(now.state());
        }
        if (now.reviewVersion() != request.reviewVersion()) {
            throw new ApiException(ErrorCode.REVIEW_VERSION_CONFLICT, Map.of("currentReviewVersion", now.reviewVersion()));
        }

        record SystemRow(UUID id, JsonNode graph) {
        }
        SystemRow system = jdbc.sql("SELECT id, graph_json FROM system_graph WHERE analysis_id = ? AND system_key = ?")
                .params(analysisId, request.systemKey())
                .query((rs, n) -> new SystemRow(rs.getObject(1, UUID.class), json.readTree(rs.getString(2))))
                .optional().orElseThrow(NotFoundException::new);
        List<Item> items = items(analysisId, system.id());
        if (items.stream().noneMatch(Item::shdRequired)) {
            throw notReady(now.state());   // 계통을 판독하기 전에 만든 분석이라 확정할 항목이 없다
        }
        // 실외기부터 이어지지 않은 계통(root 없음)은 A05가 확정을 막는다. 이미 확정되어 있어도 SHD로 만들 수 없어 다시 본다
        boolean traced = system.graph().path("root").isObject();
        block(ErrorCode.SHD_REQUIRED_UNCONFIRMED, items.stream().filter(i -> i.shdRequired() && !(traced && i.confirmed())));
        List<Item> unverified = items.stream().filter(i -> i.confirmed() && !supported(i.adopted())).toList();
        block(ErrorCode.SHD_MODEL_UNSUPPORTED, unverified.stream().filter(i -> !catalog.draft(
                i.adopted().path("model").asString(""), ElementKind.valueOf(i.adopted().path("elementKind").asString()))));
        if (!Boolean.TRUE.equals(request.draftAcknowledged())) {
            block(ErrorCode.SHD_DRAFT_CONFIRMATION_REQUIRED, unverified.stream());
        }

        Map<String, JsonNode> confirmed = items.stream().filter(Item::confirmed)
                .collect(Collectors.toMap(i -> i.problem().targetKey().substring(request.systemKey().length() + 1), Item::adopted));
        var snapshot = ShdSnapshot.of(system.graph(), confirmed);
        if (!unverified.isEmpty()) {
            snapshot.put("draftAcknowledged", true);
        }
        // 같은 requestId의 동시 요청은 UNIQUE 충돌이라 넣지 않고 먼저 들어간 출력을 찾는다
        jdbc.sql("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash,
                                        format, state, snapshot_json, target_version)
                VALUES (?, ?, ?, ?, ?, ?, 'SHD', 'QUEUED', ?::jsonb, ?)
                ON CONFLICT (analysis_id, request_id) DO NOTHING""")
                .params(UUID.randomUUID(), analysisId, system.id(), now.reviewVersion(), request.requestId(), requestHash,
                        json.writeValueAsString(snapshot), request.targetVersion())
                .update();
        return findByRequest(analysisId, request.requestId(), requestHash).orElseThrow();
    }

    private Optional<ExportAccepted> findByRequest(UUID analysisId, UUID requestId, String requestHash) {
        return jdbc.sql("SELECT id, state, request_hash FROM export_run WHERE analysis_id = ? AND request_id = ?")
                .params(analysisId, requestId)
                .query((rs, n) -> {
                    if (!rs.getString("request_hash").equals(requestHash)) {
                        throw new ApiException(ErrorCode.IDEMPOTENCY_CONFLICT);
                    }
                    return new ExportAccepted(rs.getObject("id", UUID.class), ExportState.valueOf(rs.getString("state")));
                })
                .optional();
    }

    private record Item(Problem.UnconfirmedItem problem, boolean shdRequired, JsonNode adopted) {

        boolean confirmed() {
            return problem.status() == ReviewStatus.CONFIRMED;
        }
    }

    private List<Item> items(UUID analysisId, UUID systemId) {
        return jdbc.sql("""
                        SELECT id, target_key, kind, status, hold_code, shd_required, adopted_json FROM review_item
                        WHERE analysis_id = ? AND system_graph_id = ?""")
                .params(analysisId, systemId)
                .query((rs, n) -> {
                    String adopted = rs.getString("adopted_json");
                    return new Item(new Problem.UnconfirmedItem(rs.getObject("id", UUID.class), rs.getString("target_key"),
                            ReviewItemKind.valueOf(rs.getString("kind")), ReviewStatus.valueOf(rs.getString("status")),
                            rs.getString("hold_code")), rs.getBoolean("shd_required"), adopted == null ? null : json.readTree(adopted));
                })
                .list();
    }

    private static void block(ErrorCode code, Stream<Item> items) {
        List<Problem.UnconfirmedItem> problems = items.map(Item::problem)
                .sorted(Comparator.comparing(Problem.UnconfirmedItem::targetKey, NaturalOrder.INSTANCE)).toList();
        if (!problems.isEmpty()) {
            throw new ApiException(code, Map.of("items", problems));
        }
    }

    private boolean supported(JsonNode value) {
        return !value.path("valueType").asString("").equals("EQUIPMENT")
                || catalog.has(value.path("model").asString(""), ElementKind.valueOf(value.path("elementKind").asString()));
    }

    private static ApiException notReady(String state) {
        return new ApiException(ErrorCode.ANALYSIS_NOT_READY, Map.of("currentState", state));
    }

    ExportComparison comparison(UUID id) {
        return jdbc.sql("""
                SELECT target_version, snapshot_json FROM export_run
                WHERE id = ? AND state = 'READY' AND format = 'SHD'""")
                .param(id)
                .query((rs, n) -> ExportComparison.of(id, rs.getString(1), json.readTree(rs.getString(2))))
                .optional().orElseThrow(NotFoundException::new);
    }

    Optional<Row> find(UUID id) {
        return jdbc.sql("""
                SELECT e.id, e.analysis_id, e.format, e.state, g.system_key, e.review_version, e.target_version,
                       e.snapshot_json -> 'draftAcknowledged' = 'true'::jsonb AS draft,
                       e.object_key, e.checksum_sha256, e.error_code, e.created_at, e.downloaded_at, e.download_receipt,
                       e.review_version >= s.last_review_version AS current
                FROM export_run e JOIN system_graph g ON g.id = e.system_graph_id
                JOIN system_shd_status s ON s.id = g.id
                WHERE e.id = ?""")
                .param(id)
                .query((rs, n) -> new Row(rs.getObject("id", UUID.class), rs.getObject("analysis_id", UUID.class),
                        ExportFormat.valueOf(rs.getString("format")), ExportState.valueOf(rs.getString("state")),
                        rs.getString("system_key"), rs.getInt("review_version"), rs.getString("target_version"),
                        rs.getBoolean("draft"), rs.getString("object_key"), rs.getString("checksum_sha256"), rs.getString("error_code"),
                        rs.getTimestamp("created_at").toInstant(),
                        rs.getTimestamp("downloaded_at") == null ? null : rs.getTimestamp("downloaded_at").toInstant(),
                        rs.getObject("download_receipt", UUID.class), rs.getBoolean("current")))
                .optional();
    }

    UUID issueDownloadReceipt(UUID id, String sha256) {
        return jdbc.sql("""
                UPDATE export_run SET download_receipt = COALESCE(download_receipt, gen_random_uuid())
                WHERE id = ? AND state = 'READY' AND format = 'SHD' AND checksum_sha256 = ?
                RETURNING download_receipt""")
                .params(id, sha256).query(UUID.class).optional().orElseThrow(NotFoundException::new);
    }

    void confirmDownload(Row row, DownloadConfirmation request) {
        if (!row.sha256().equalsIgnoreCase(request.sha256())) {
            throw new ApiException(ErrorCode.CHECKSUM_MISMATCH);
        }
        if (!request.receipt().equals(row.downloadReceipt())) {
            throw new InvalidRequestException("receipt", "SHD 파일을 다시 내려받아 주세요.");
        }
        int updated = jdbc.sql("""
                UPDATE export_run SET downloaded_at = COALESCE(downloaded_at, now())
                WHERE id = ? AND state = 'READY' AND format = 'SHD' AND checksum_sha256 = ? AND download_receipt = ?""")
                .params(row.id(), row.sha256(), request.receipt()).update();
        if (updated == 0) {
            throw new NotFoundException();
        }
    }
}
