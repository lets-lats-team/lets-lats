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


    /** A16이 그 프로젝트를 지우는 중이면 끝날 때까지 기다린 뒤 본다(A16은 project 행을 FOR UPDATE로 잡는다) */
    boolean projectExists(UUID projectId) {
        return jdbc.sql("SELECT 1 FROM project WHERE id = ? FOR SHARE").param(projectId).query(Integer.class).optional().isPresent();
    }

    record Registered(UUID id, String requestHash) {
    }

    Optional<Registered> findByRequest(UUID projectId, UUID requestId) {
        return jdbc.sql("SELECT id, request_hash FROM document WHERE project_id = ? AND request_id = ?")
                .params(projectId, requestId)
                .query((rs, n) -> new Registered(rs.getObject("id", UUID.class), rs.getString("request_hash")))
                .optional();
    }

    /**
     * 같은 requestId의 동시 요청이나 이미 쓴 objectKey는 UNIQUE 충돌이라 넣지 않고 빈 값을 돌려준다. 호출한 쪽이 requestId로 다시 찾는다.
     * 넣었으면 그 id를 돌려준다. 다시 읽지 않으므로 그 사이 프로젝트가 지워져도 성공한 요청을 실패로 보지 않는다
     */
    Optional<UUID> insertIfAbsent(UUID projectId, CreateDocumentRequest request, long fileSize, String scopeJson, String requestHash) {
        UUID id = UUID.randomUUID();
        int inserted = jdbc.sql("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, revision_label, scope_json,
                                      request_id, request_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?)
                ON CONFLICT DO NOTHING""")
                .params(id, projectId, request.role().name(), request.objectKey(), request.fileName(), fileSize,
                        request.revisionLabel(), scopeJson, request.requestId(), requestHash)
                .update();
        return inserted == 1 ? Optional.of(id) : Optional.empty();
    }
}
