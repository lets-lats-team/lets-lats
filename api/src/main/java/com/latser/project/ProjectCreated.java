package com.latser.project;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

public record ProjectCreated(@Schema(example = Examples.PROJECT_ID) UUID projectId) {
}
