package com.latser.document;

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
 * A02B 잘못 올린 문서 하나를 지운다. 분석이 쓴 문서는 근거로 남아야 하므로 지우지 않는다.
 * A16처럼 project 행을 먼저 잠그고, S3 삭제가 실패하면 DB를 되돌린다.
 */
@Service
class DocumentDeletion {

    private static final Logger log = LoggerFactory.getLogger(DocumentDeletion.class);

    private final JdbcClient jdbc;
    private final ObjectStorage storage;

    DocumentDeletion(JdbcClient jdbc, ObjectStorage storage) {
        this.jdbc = jdbc;
        this.storage = storage;
    }

    @Transactional
    void delete(UUID projectId, UUID documentId, LoginUser user) {
        UUID owner = jdbc.sql("SELECT owner_id FROM project WHERE id = ? FOR UPDATE").param(projectId)
                .query(UUID.class).optional().orElseThrow(NotFoundException::new);
        if (!owner.equals(user.id())) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
        String key = jdbc.sql("SELECT object_key FROM document WHERE project_id = ? AND id = ?").params(projectId, documentId)
                .query(String.class).optional().orElseThrow(NotFoundException::new);
        // 도면은 외래 키라 실패한 분석도 막는다. 선택 문서는 실패한 분석에만 쓰였고 근거가 없으면 지울 수 있다(빼고 다시 판독하려는 경우)
        boolean used = jdbc.sql("""
                        SELECT EXISTS (SELECT 1 FROM analysis WHERE project_id = :p AND (drawing_id = :d
                                       OR (state <> 'FAILED' AND jsonb_exists(input_json -> 'documentIds', :text))))
                            OR EXISTS (SELECT 1 FROM source_ref WHERE document_id = :d)""")
                .param("p", projectId).param("d", documentId).param("text", documentId.toString())
                .query(Boolean.class).single();
        if (used) {
            throw new ApiException(ErrorCode.DOCUMENT_IN_USE);
        }
        jdbc.sql("DELETE FROM document WHERE id = ?").param(documentId).update();
        try {
            // 키가 UUID와 확장자로 끝나 이 파일 하나만 걸린다
            storage.deletePrefixes(List.of(key));
        } catch (RuntimeException e) {
            log.warn("문서 {} 파일 삭제 실패. DB를 되돌린다: {}", documentId, e.toString());
            throw new ApiException(ErrorCode.STORAGE_DELETE_FAILED);
        }
    }
}
