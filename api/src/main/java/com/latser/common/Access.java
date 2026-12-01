package com.latser.common;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

import java.util.Optional;
import java.util.UUID;

/** 프로젝트 소유자 확인. 자료가 없으면 404, 소유자가 아니면 403이다. */
@Component
public class Access {

    private final JdbcClient jdbc;

    Access(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void requireProjectOwner(UUID projectId, LoginUser user) {
        requireOwner(jdbc.sql("SELECT owner_id FROM project WHERE id = ?").param(projectId).query(UUID.class).optional(), user);
    }

    public void requireAnalysisOwner(UUID analysisId, LoginUser user) {
        requireOwner(jdbc.sql("SELECT p.owner_id FROM analysis a JOIN project p ON p.id = a.project_id WHERE a.id = ?")
                .param(analysisId).query(UUID.class).optional(), user);
    }

    /** 검증 담당은 다른 담당자의 프로젝트라도 SHD 출력은 본다(A07). */
    public void requireExportReader(UUID exportId, LoginUser user) {
        record Owner(UUID ownerId, String format) {
        }
        Owner owner = jdbc.sql("""
                        SELECT p.owner_id, e.format FROM export_run e
                        JOIN analysis a ON a.id = e.analysis_id JOIN project p ON p.id = a.project_id
                        WHERE e.id = ?""")
                .param(exportId)
                .query((rs, n) -> new Owner(rs.getObject(1, UUID.class), rs.getString(2)))
                .optional().orElseThrow(NotFoundException::new);
        boolean verifierReadsShd = user.role() == Role.VERIFIER && "SHD".equals(owner.format());
        if (!owner.ownerId().equals(user.id()) && !verifierReadsShd) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
    }

    private static void requireOwner(Optional<UUID> owner, LoginUser user) {
        if (!owner.orElseThrow(NotFoundException::new).equals(user.id())) {
            throw new ApiException(ErrorCode.FORBIDDEN);
        }
    }
}
