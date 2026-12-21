package com.latser;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.core.NestedExceptionUtils;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;

import java.sql.SQLException;
import java.util.List;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.catchThrowableOfType;

/**
 * Flyway V1이 DB 설계(docs/db/schema-v2.sql)의 테이블을 만들고 핵심 제약이 실제로 동작하는지 확인한다.
 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class SchemaMigrationTest {

    static final List<String> TABLES = List.of(
            "analysis", "app_user", "document", "document_value", "drawing_layer", "event_log",
            "export_run", "lats_check", "project", "review_item", "review_revision", "source_ref",
            "system_graph", "spring_session", "spring_session_attributes");

    @Autowired
    JdbcTemplate jdbc;

    @Test
    void migrationsAreApplied() {
        List<String> applied = jdbc.queryForList(
                "SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank", String.class);
        assertThat(applied).containsExactly("1", "2", "3", "4", "5", "6");
    }

    @Test
    void createsDesignedTables() {
        List<String> tables = jdbc.queryForList("""
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                  AND table_name <> 'flyway_schema_history'""", String.class);
        assertThat(tables).containsExactlyInAnyOrderElementsOf(TABLES);
    }

    @Test
    void rejectsConfirmedReviewWithoutAdoptedValue() {
        UUID analysisId = insertAnalysis();
        UUID itemId = UUID.randomUUID();
        // 같은 행이 PENDING으로는 저장돼야 CONFIRMED 거부가 상태 규칙 때문이라고 말할 수 있다
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, target_key, kind, status, original_json)
                VALUES (?, ?, 'legend:1', 'LEGEND', 'PENDING', '{}')""", itemId, analysisId);
        assertCheckViolation(() -> jdbc.update(
                "UPDATE review_item SET status = 'CONFIRMED' WHERE id = ?", itemId),
                "review_item", "adopted_json");
    }

    @Test
    void rejectsEmptyDocument() {
        UUID projectId = insertProject();
        assertCheckViolation(() -> jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dwg', 0, ?, 'h')""",
                UUID.randomUUID(), projectId, "k/" + UUID.randomUUID(), UUID.randomUUID()),
                "document", "file_size");
    }

    @Test
    void rejectsUnknownAnalysisState() {
        UUID projectId = insertProject();
        UUID drawingId = insertDrawing(projectId);
        assertCheckViolation(() -> jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                VALUES (?, ?, ?, '{}', ?, 'h', 'DONE')""",
                UUID.randomUUID(), projectId, drawingId, UUID.randomUUID()),
                "analysis", "state");
    }

    static final Pattern CHECK_NAME = Pattern.compile("check constraint \"([^\"]+)\"");

    /** 외래 키 같은 다른 위반이 아니라 그 컬럼을 검사하는 CHECK 제약(SQLSTATE 23514)에 걸렸는지 본다. */
    void assertCheckViolation(Runnable insert, String table, String column) {
        DataIntegrityViolationException ex = catchThrowableOfType(DataIntegrityViolationException.class, insert::run);
        assertThat(ex).as("INSERT가 거부돼야 한다").isNotNull();
        SQLException sql = (SQLException) NestedExceptionUtils.getMostSpecificCause(ex);
        assertThat(sql.getSQLState()).isEqualTo("23514");
        Matcher m = CHECK_NAME.matcher(sql.getMessage());
        assertThat(m.find()).as(sql.getMessage()).isTrue();
        String definition = jdbc.queryForObject(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = ? AND conrelid = ?::regclass",
                String.class, m.group(1), table);
        assertThat(definition).contains(column);
    }

    UUID insertProject() {
        UUID userId = UUID.randomUUID();
        UUID projectId = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, 'USER')", userId, "u-" + userId);
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, 'p')", projectId, userId);
        return projectId;
    }

    UUID insertDrawing(UUID projectId) {
        UUID documentId = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dwg', 1, ?, 'h')""",
                documentId, projectId, "k/" + documentId, UUID.randomUUID());
        return documentId;
    }

    UUID insertAnalysis() {
        UUID projectId = insertProject();
        UUID analysisId = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                VALUES (?, ?, ?, '{}', ?, 'h', 'QUEUED')""",
                analysisId, projectId, insertDrawing(projectId), UUID.randomUUID());
        return analysisId;
    }
}
