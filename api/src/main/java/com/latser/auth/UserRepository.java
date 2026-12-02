package com.latser.auth;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import java.util.Optional;
import java.util.UUID;

@Repository
class UserRepository {

    record Row(UUID id, String loginId, String passwordHash, String displayName, Role role) {
    }

    private final JdbcClient jdbc;

    UserRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** 같은 아이디가 이미 있으면 넣지 않고 빈 값을 돌려준다. */
    Optional<UUID> insertIfAbsent(String loginId, String passwordHash, String displayName) {
        UUID id = UUID.randomUUID();
        int rows = jdbc.sql("""
                        INSERT INTO app_user (id, auth_subject, role, password_hash, display_name)
                        VALUES (?, ?, 'USER', ?, ?) ON CONFLICT (auth_subject) DO NOTHING""")
                .params(id, loginId, passwordHash, displayName)
                .update();
        return rows == 1 ? Optional.of(id) : Optional.empty();
    }

    Optional<Row> findByLoginId(String loginId) {
        return jdbc.sql("SELECT id, auth_subject, password_hash, display_name, role FROM app_user WHERE auth_subject = ?")
                .param(loginId)
                .query((rs, n) -> new Row(rs.getObject(1, UUID.class), rs.getString(2), rs.getString(3),
                        rs.getString(4), Role.valueOf(rs.getString(5))))
                .optional();
    }
}
