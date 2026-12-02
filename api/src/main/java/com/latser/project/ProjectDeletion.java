package com.latser.project;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.latser.auth.LoginUser;
import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import com.latser.common.NotFoundException;
import com.latser.common.ObjectStorage;

/**
 * A16 프로젝트 즉시 삭제(D-053). 한 트랜잭션에서 잠금, 진행 중 검사, DB 행 삭제, S3 접두어 삭제 순으로 한다.
 * S3 삭제가 실패하면 DB를 되돌린다. 외래 키에 연쇄 삭제가 없어 자식 표부터 지운다.
 */
@Service
class ProjectDeletion {

    private static final Logger log = LoggerFactory.getLogger(ProjectDeletion.class);

    /** 이 프로젝트의 분석 ID */
    private static final String ANALYSES = "SELECT id FROM analysis WHERE project_id = :p";

    private final JdbcClient jdbc;
    private final ObjectStorage storage;

    ProjectDeletion(JdbcClient jdbc, ObjectStorage storage) {
        this.jdbc = jdbc;
        this.storage = storage;
    }

    @Transactional
    void delete(UUID projectId, LoginUser user) {
        // 잠금 순서는 project → analysis → system_graph → export_run 하나로만 쓴다
        UUID owner = jdbc.sql("SELECT owner_id FROM project WHERE id = :p FOR UPDATE").param("p", projectId)
                .query(UUID.class).optional().orElseThrow(NotFoundException::new);
        if (!owner.equals(user.id())) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
        List<UUID> analyses = jdbc.sql(ANALYSES + " ORDER BY id FOR UPDATE").param("p", projectId).query(UUID.class).list();
        jdbc.sql("SELECT g.id FROM system_graph g WHERE g.analysis_id IN (" + ANALYSES + ") ORDER BY g.id FOR UPDATE")
                .param("p", projectId).query(UUID.class).list();
        List<UUID> exports = jdbc.sql("SELECT e.id FROM export_run e WHERE e.analysis_id IN (" + ANALYSES + ") ORDER BY e.id FOR UPDATE")
                .param("p", projectId).query(UUID.class).list();

        boolean busy = jdbc.sql("""
                        SELECT EXISTS (SELECT 1 FROM analysis WHERE project_id = :p AND state IN ('QUEUED', 'RUNNING'))
                            OR EXISTS (SELECT 1 FROM export_run WHERE analysis_id IN (%s) AND state IN ('QUEUED', 'RUNNING'))"""
                        .formatted(ANALYSES))
                .param("p", projectId).query(Boolean.class).single();
        if (busy) {
            throw new ApiException(ErrorCode.PROJECT_BUSY);
        }

        deleteRows(projectId);

        List<String> prefixes = new ArrayList<>();
        prefixes.add("projects/%s/".formatted(projectId));
        analyses.forEach(id -> prefixes.add("analyses/%s/".formatted(id)));
        // 출력 파일 exports/{id}.shd와 근거 exports/{id}/...를 함께 덮는다
        exports.forEach(id -> prefixes.add("exports/%s".formatted(id)));
        try {
            storage.deletePrefixes(prefixes);
        } catch (RuntimeException e) {
            log.warn("프로젝트 {} 파일 삭제 실패. DB를 되돌린다: {}", projectId, e.toString());
            throw new ApiException(ErrorCode.STORAGE_DELETE_FAILED);
        }
    }

    private void deleteRows(UUID projectId) {
        String exportsOfProject = "SELECT id FROM export_run WHERE analysis_id IN (" + ANALYSES + ")";
        update("DELETE FROM lats_check WHERE export_id IN (" + exportsOfProject + ")", projectId);
        update("DELETE FROM export_run WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        update("DELETE FROM review_revision WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        // 근거 위치는 project_id가 없어 이 프로젝트 문서, 값, 검토 항목이 가리키는 것을 먼저 모은다
        update("""
                CREATE TEMP TABLE purge_source_ref ON COMMIT DROP AS
                SELECT id FROM source_ref WHERE document_id IN (SELECT id FROM document WHERE project_id = :p)
                UNION SELECT source_ref_id FROM document_value WHERE analysis_id IN (%1$s)
                UNION SELECT s.id FROM source_ref s WHERE s.id::text IN (
                    SELECT jsonb_array_elements_text(r.source_ref_ids) FROM review_item r WHERE r.analysis_id IN (%1$s))"""
                .formatted(ANALYSES), projectId);
        update("DELETE FROM review_item WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        update("DELETE FROM document_value WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        // 다른 분석의 값이 아직 가리키는 근거는 남긴다(지금은 그런 경우가 없다. 재사용 구현 뒤를 위한 것)
        update("""
                DELETE FROM source_ref s WHERE s.id IN (SELECT id FROM purge_source_ref)
                AND NOT EXISTS (SELECT 1 FROM document_value d WHERE d.source_ref_id = s.id)""", projectId);
        update("DELETE FROM drawing_layer WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        update("DELETE FROM system_graph WHERE analysis_id IN (" + ANALYSES + ")", projectId);
        update("DELETE FROM event_log WHERE project_id = :p", projectId);
        update("UPDATE analysis SET reused_from = NULL WHERE reused_from IN (" + ANALYSES + ")", projectId);
        update("DELETE FROM analysis WHERE project_id = :p", projectId);
        update("DELETE FROM document WHERE project_id = :p", projectId);
        update("DELETE FROM project WHERE id = :p", projectId);
    }

    private void update(String sql, UUID projectId) {
        var spec = jdbc.sql(sql);
        if (sql.contains(":p")) {
            spec = spec.param("p", projectId);
        }
        spec.update();
    }
}
