package com.latser.project;

import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
class ProjectRepository {

    private final JdbcClient jdbc;

    ProjectRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    UUID create(UUID ownerId, CreateProjectRequest request) {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO project (id, owner_id, name, external_ref, ai_enabled) VALUES (?, ?, ?, ?, ?)")
                .params(id, ownerId, request.name(), request.externalRef(), Boolean.TRUE.equals(request.aiEnabled()))
                .update();
        return id;
    }
}
