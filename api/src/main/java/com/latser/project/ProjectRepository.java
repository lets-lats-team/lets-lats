package com.latser.project;

import java.nio.charset.StandardCharsets;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import com.latser.analysis.AnalysisState;
import com.latser.analysis.AnalysisSummary;
import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.Scope;
import com.latser.document.DocumentRole;
import com.latser.document.DocumentSummary;
import com.latser.export.ExportFormat;
import com.latser.export.ExportState;
import com.latser.export.ExportSummary;
import com.latser.verification.LatsCheckResult;

import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

@Repository
class ProjectRepository {

    private final JdbcClient jdbc;
    private final JsonMapper json;

    ProjectRepository(JdbcClient jdbc, JsonMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    UUID create(UUID ownerId, CreateProjectRequest request) {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO project (id, owner_id, name, external_ref, ai_enabled) VALUES (?, ?, ?, ?, ?)")
                .params(id, ownerId, request.name(), request.externalRef(), Boolean.TRUE.equals(request.aiEnabled()))
                .update();
        return id;
    }

    /** A10. 최근에 만든 순서(created_at, id 내림차순)로 limit개를 주고 더 있으면 마지막 행을 커서로 준다. */
    ProjectPage list(UUID ownerId, String cursor, int limit) {
        Cursor after = cursor == null ? null : decode(cursor);
        List<ProjectSummary> rows = jdbc.sql("""
                        SELECT p.id, p.name, p.external_ref, p.created_at,
                               a.id AS a_id, a.state, a.stage, a.error_code, a.created_at AS a_created_at,
                               d.id AS d_id, d.file_name, d.file_size, d.revision_label,
                               sp.target, sp.ready, sp.downloaded, sp.draft, sp.unconnected, sp.excluded
                        FROM project p
                        LEFT JOIN LATERAL (SELECT id, drawing_id, state, stage, error_code, created_at FROM analysis
                                           WHERE project_id = p.id ORDER BY created_at DESC, id DESC LIMIT 1) a ON true
                        LEFT JOIN LATERAL (SELECT id, file_name, file_size, revision_label FROM document
                                           WHERE project_id = p.id AND role = 'DRAWING' ORDER BY created_at DESC, id DESC LIMIT 1) d ON true
                        LEFT JOIN LATERAL (
                            SELECT count(*) FILTER (WHERE s.target) AS target,
                                   count(*) FILTER (WHERE s.target AND s.connected AND x.ready) AS ready,
                                   count(*) FILTER (WHERE s.target AND s.connected AND x.downloaded) AS downloaded,
                                   count(*) FILTER (WHERE s.target AND s.connected AND x.downloaded AND NOT x.final_downloaded) AS draft,
                                   count(*) FILTER (WHERE s.target AND s.connected IS NOT TRUE) AS unconnected,
                                   count(*) FILTER (WHERE NOT s.target) AS excluded
                            FROM system_shd_status s
                            LEFT JOIN LATERAL (
                                SELECT count(*) > 0 AS ready,
                                       count(*) FILTER (WHERE e.downloaded_at IS NOT NULL) > 0 AS downloaded,
                                       count(*) FILTER (WHERE e.downloaded_at IS NOT NULL AND
                                           NOT COALESCE(e.snapshot_json -> 'draftAcknowledged' = 'true'::jsonb, false)) > 0 AS final_downloaded
                                FROM export_run e WHERE e.analysis_id = s.analysis_id AND e.system_graph_id = s.id
                                    AND e.format = 'SHD' AND e.state = 'READY' AND e.review_version >= s.last_review_version
                            ) x ON s.target
                            WHERE s.analysis_id = a.id
                        ) sp ON a.state = 'REVIEW' AND a.stage IS DISTINCT FROM 'LAYER_ROLES' AND a.drawing_id = d.id
                        WHERE p.owner_id = :owner""" + (after == null ? "" : " AND (p.created_at, p.id) < (:createdAt, :id)") + """

                        ORDER BY p.created_at DESC, p.id DESC LIMIT :n""")
                .param("owner", ownerId)
                .params(after == null ? Map.of() : Map.of("createdAt", OffsetDateTime.ofInstant(after.createdAt(), ZoneOffset.UTC),
                        "id", after.id()))
                .param("n", limit + 1)
                .query((rs, n) -> new ProjectSummary(rs.getObject("id", UUID.class), rs.getString("name"), rs.getString("external_ref"),
                        instant(rs, "created_at"),
                        rs.getObject("a_id") == null ? null : new ProjectSummary.LatestAnalysis(rs.getObject("a_id", UUID.class),
                                AnalysisState.valueOf(rs.getString("state")), rs.getString("stage"), rs.getString("error_code"),
                                instant(rs, "a_created_at")),
                        rs.getObject("d_id") == null ? null : new ProjectSummary.LatestDrawing(rs.getObject("d_id", UUID.class),
                                rs.getString("file_name"), rs.getLong("file_size"), rs.getString("revision_label")),
                        rs.getObject("target") == null ? null : new ProjectSummary.ShdProgress(rs.getInt("target"),
                                rs.getInt("ready"), rs.getInt("downloaded"), rs.getInt("draft"), rs.getInt("unconnected"),
                                rs.getInt("excluded"))))
                .list();
        if (rows.size() <= limit) {
            return new ProjectPage(rows, null);
        }
        List<ProjectSummary> page = rows.subList(0, limit);
        ProjectSummary last = page.getLast();
        return new ProjectPage(page, encode(new Cursor(last.createdAt(), last.projectId())));
    }

    /** A11. 권한 판정과 네 번의 조회를 한 스냅샷에서 읽어 중간에 삭제(A16)가 끼어도 한 시점의 모습만 준다. */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    ProjectDetail detail(UUID projectId, UUID userId) {
        record Head(UUID ownerId, String name, String externalRef, boolean aiEnabled, Instant createdAt) {
        }
        Head head = jdbc.sql("SELECT owner_id, name, external_ref, ai_enabled, created_at FROM project WHERE id = ?")
                .param(projectId)
                .query((rs, n) -> new Head(rs.getObject("owner_id", UUID.class), rs.getString("name"), rs.getString("external_ref"),
                        rs.getBoolean("ai_enabled"), instant(rs, "created_at")))
                .optional().orElseThrow(NotFoundException::new);
        if (!head.ownerId().equals(userId)) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
        List<DocumentSummary> documents = jdbc.sql("""
                        SELECT id, role, file_name, file_size, revision_label, scope_json::text AS scope, created_at
                        FROM document WHERE project_id = ? ORDER BY created_at, id""")
                .param(projectId)
                .query((rs, n) -> new DocumentSummary(rs.getObject("id", UUID.class), DocumentRole.valueOf(rs.getString("role")),
                        rs.getString("file_name"), rs.getLong("file_size"), rs.getString("revision_label"),
                        json.readValue(rs.getString("scope"), Scope.class), instant(rs, "created_at")))
                .list();
        Map<UUID, List<ExportSummary>> exports = jdbc.sql("""
                        SELECT e.id, e.analysis_id, e.format, e.state, g.system_key, e.review_version, e.target_version,
                               e.checksum_sha256, e.error_code, c.result, e.created_at, e.downloaded_at,
                               e.snapshot_json -> 'draftAcknowledged' = 'true'::jsonb AS draft,
                               e.review_version >= s.last_review_version AS current
                        FROM export_run e
                        JOIN analysis a ON a.id = e.analysis_id
                        JOIN system_graph g ON g.id = e.system_graph_id
                        JOIN system_shd_status s ON s.id = g.id
                        LEFT JOIN LATERAL (SELECT result FROM lats_check WHERE export_id = e.id
                                           ORDER BY checked_at DESC, id DESC LIMIT 1) c ON true
                        WHERE a.project_id = ? ORDER BY e.created_at DESC, e.id DESC""")
                .param(projectId)
                .query((rs, n) -> Map.entry(rs.getObject("analysis_id", UUID.class), new ExportSummary(rs.getObject("id", UUID.class),
                        ExportFormat.valueOf(rs.getString("format")), ExportState.valueOf(rs.getString("state")),
                        rs.getString("system_key"), rs.getInt("review_version"), rs.getString("target_version"),
                        rs.getString("checksum_sha256"), rs.getString("error_code"),
                        rs.getString("result") == null ? null : LatsCheckResult.valueOf(rs.getString("result")), instant(rs, "created_at"),
                        rs.getBoolean("draft"), rs.getBoolean("current"),
                        rs.getTimestamp("downloaded_at") == null ? null : instant(rs, "downloaded_at"))))
                .list().stream()
                .collect(Collectors.groupingBy(Map.Entry::getKey, Collectors.mapping(Map.Entry::getValue, Collectors.toList())));
        List<AnalysisSummary> analyses = jdbc.sql("""
                        SELECT id, drawing_id, state, stage, error_code, created_at
                        FROM analysis WHERE project_id = ? ORDER BY created_at DESC, id DESC""")
                .param(projectId)
                .query((rs, n) -> {
                    UUID id = rs.getObject("id", UUID.class);
                    return new AnalysisSummary(id, rs.getObject("drawing_id", UUID.class), AnalysisState.valueOf(rs.getString("state")),
                            rs.getString("stage"), rs.getString("error_code"), instant(rs, "created_at"), exports.getOrDefault(id, List.of()));
                })
                .list();
        return new ProjectDetail(projectId, head.name(), head.externalRef(), head.aiEnabled(), head.createdAt(), documents, analyses);
    }

    /** 다음 쪽의 시작점. base64url(패딩 없음)로 감싼 {"createdAt","id"} JSON이다. */
    record Cursor(Instant createdAt, UUID id) {
    }

    private String encode(Cursor c) {
        String text = json.writeValueAsString(Map.of("createdAt", c.createdAt().toString(), "id", c.id().toString()));
        return Base64.getUrlEncoder().withoutPadding().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    /** 서버가 만든 커서는 DB 시각이라 이 범위 안이다. 범위 밖 시각은 OffsetDateTime이나 timestamptz로 바꿀 때 실패한다 */
    private static final Instant CURSOR_MIN = Instant.parse("0001-01-01T00:00:00Z");
    private static final Instant CURSOR_MAX = Instant.parse("+10000-01-01T00:00:00Z");

    private Cursor decode(String cursor) {
        try {
            if (cursor.contains("=")) {
                throw new IllegalArgumentException();
            }
            JsonNode node = json.readTree(new String(Base64.getUrlDecoder().decode(cursor), StandardCharsets.UTF_8));
            JsonNode createdAt = node == null ? null : node.get("createdAt");
            JsonNode id = node == null ? null : node.get("id");
            if (createdAt == null || id == null || !createdAt.isString() || !id.isString()) {
                throw new IllegalArgumentException();
            }
            Instant at = Instant.parse(createdAt.asString());
            UUID uuid = UUID.fromString(id.asString());
            // UUID.fromString은 "1-1-1-1-1"도 받으므로 다시 쓴 값이 입력과 같아야 한다(UuidBinding과 같은 8-4-4-4-12 규칙)
            if (at.isBefore(CURSOR_MIN) || !at.isBefore(CURSOR_MAX) || !uuid.toString().equalsIgnoreCase(id.asString())) {
                throw new IllegalArgumentException();
            }
            return new Cursor(at, uuid);
        } catch (IllegalArgumentException | JacksonException | java.time.format.DateTimeParseException e) {
            throw new InvalidRequestException("cursor", "이전 응답의 nextCursor 값을 그대로 보내야 합니다.");
        }
    }

    private static Instant instant(ResultSet rs, String column) throws SQLException {
        return rs.getTimestamp(column).toInstant();
    }
}
