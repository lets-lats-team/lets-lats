package com.latser.project;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.NotImplementedException;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
@RequestMapping("/api/projects")
class ProjectController {

    private final ProjectRepository projects;

    ProjectController(ProjectRepository projects) {
        this.projects = projects;
    }

    @Operation(summary = "A01 프로젝트 만들기")
    @PostMapping(consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED})
    ProjectCreated createProject(@Valid @RequestBody CreateProjectRequest request, @AuthenticationPrincipal LoginUser user) {
        return new ProjectCreated(projects.create(user.id(), request));
    }

    @Operation(summary = "A10 내 프로젝트 목록")
    @GetMapping
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED})
    ProjectPage listProjects(
            @Parameter(description = "이전 응답의 nextCursor", example = "eyJjcmVhdGVkQXQiOiIyMDI2LTExLTI2In0")
            @RequestParam(required = false) String cursor,
            @Parameter(description = "한 쪽 개수(1~100)", example = "20")
            @RequestParam(defaultValue = "20") @Min(1) @Max(100) int limit) {
        throw new NotImplementedException();
    }

    @Operation(summary = "A11 프로젝트 상세")
    @GetMapping("/{projectId}")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    ProjectDetail getProject(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId) {
        throw new NotImplementedException();
    }
}
