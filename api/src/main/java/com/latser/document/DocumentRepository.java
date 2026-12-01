package com.latser.document;

import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
class DocumentRepository {

    private final JdbcClient jdbc;

    DocumentRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    boolean projectExists(UUID projectId) {
        return jdbc.sql("SELECT count(*) FROM project WHERE id = ?").param(projectId).query(Long.class).single() > 0;
    }

    Optional<UUID> findByRequest(UUID projectId, UUID requestId) {
        return jdbc.sql("SELECT id FROM document WHERE project_id = ? AND request_id = ?")
                .params(projectId, requestId).query(UUID.class).optional();
    }

    /**
     * 같은 requestId의 동시 요청이나 이미 쓴 objectKey는 UNIQUE 충돌이라 넣지 않는다. 호출한 쪽이 requestId로 다시 찾는다.
     * 크기는 MS에서 확인하지 않아 골격 최소값 1을 넣는다(CHECK file_size > 0). PR 9에서 HeadObject 값으로 바꾼다
     */
    void insertIfAbsent(UUID projectId, CreateDocumentRequest request, String scopeJson, String requestHash) {
        jdbc.sql("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, revision_label, scope_json,
                                      request_id, request_hash)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?::jsonb, ?, ?)
                ON CONFLICT DO NOTHING""")
                .params(UUID.randomUUID(), projectId, request.role().name(), request.objectKey(), request.fileName(),
                        request.revisionLabel(), scopeJson, request.requestId(), requestHash)
                .update();
    }
}
