package com.latser.verification;

import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.UserRef;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tools.jackson.databind.json.JsonMapper;

import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Stream;

/** LATS 실물 검증 기록(A08)과 조회(A07) */
@Repository
public class LatsCheckRepository {

    private final JdbcClient jdbc;
    private final JsonMapper json;

    LatsCheckRepository(JdbcClient jdbc, JsonMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    /** 최근 순 */
    public List<LatsCheckView> byExport(UUID exportId) {
        return jdbc.sql("""
                        SELECT c.*, u.display_name FROM lats_check c JOIN app_user u ON u.id = c.checked_by
                        WHERE c.export_id = ? ORDER BY c.checked_at DESC""")
                .param(exportId)
                .query((rs, n) -> new LatsCheckView(rs.getObject("id", UUID.class),
                        new UserRef(rs.getObject("checked_by", UUID.class), rs.getString("display_name")), rs.getString("app_version"),
                        LatsCheckResult.valueOf(rs.getString("result")), rs.getString("file_sha256"),
                        json.readValue(rs.getString("checks_json"), LatsChecks.class), rs.getString("evidence_key"),
                        rs.getTimestamp("checked_at").toInstant()))
                .list();
    }

    /** 준비된 출력의 파일과 버전은 바뀌지 않아 잠그지 않는다 */
    UUID create(UUID exportId, CreateLatsCheckRequest request, UUID userId) {
        record Export(String format, String state, String targetVersion, String sha256) {
        }
        Export export = jdbc.sql("SELECT format, state, target_version, checksum_sha256 FROM export_run WHERE id = ?").param(exportId)
                .query((rs, n) -> new Export(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4)))
                .optional().orElseThrow(NotFoundException::new);
        if (!export.format().equals("SHD") || !export.state().equals("READY")) {
            throw new ApiException(ErrorCode.EXPORT_NOT_CHECKABLE, Map.of("currentState", export.state()));
        }
        if (!export.targetVersion().equals(request.appVersion())) {
            throw new ApiException(ErrorCode.TARGET_VERSION_MISMATCH, Map.of("expectedVersion", export.targetVersion()));
        }
        if (!export.sha256().equals(request.sha256())) {
            throw new ApiException(ErrorCode.CHECKSUM_MISMATCH);
        }
        LatsChecksInput checks = request.checks();
        List<CheckStepResult> steps = Stream.of(checks.shdImport(), checks.valueMatch(), checks.hvcReopen(), checks.systemCheck())
                .map(LatsChecks.CheckStep::result).toList();
        if (request.result() == LatsCheckResult.PASS && !steps.stream().allMatch(CheckStepResult.PASS::equals)) {
            throw new InvalidRequestException("result", "네 단계가 모두 통과해야 PASS로 기록할 수 있습니다.");
        }
        if (request.result() == LatsCheckResult.FAIL && !steps.contains(CheckStepResult.FAIL)) {
            throw new InvalidRequestException("result", "실패한 단계가 있어야 FAIL로 기록할 수 있습니다.");
        }
        LatsChecks.CheckStep systemCheck = checks.systemCheck();
        if (systemCheck.result() == CheckStepResult.FAIL && (systemCheck.note() == null || systemCheck.note().isBlank())) {
            throw new InvalidRequestException("checks.systemCheck.note", "System Check가 실패한 원인을 적어야 합니다.");
        }
        UUID id = UUID.randomUUID();
        jdbc.sql("""
                        INSERT INTO lats_check (id, export_id, checked_by, app_version, result, file_sha256, checks_json, evidence_key)
                        VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?)""")
                .params(Arrays.asList(id, exportId, userId, request.appVersion(), request.result().name(), request.sha256(),
                        json.writeValueAsString(checks), request.evidenceKey()))
                .update();
        return id;
    }
}
