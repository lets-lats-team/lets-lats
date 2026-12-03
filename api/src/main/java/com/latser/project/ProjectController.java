package com.latser.project;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.DeleteMapping;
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
import static com.latser.common.ErrorCode.PROJECT_BUSY;
import static com.latser.common.ErrorCode.STORAGE_DELETE_FAILED;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
@RequestMapping("/api/projects")
class ProjectController {

    private final ProjectRepository projects;
    private final ProjectDeletion deletion;

    ProjectController(ProjectRepository projects, ProjectDeletion deletion) {
        this.projects = projects;
        this.deletion = deletion;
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
            @RequestParam(defaultValue = "20") @Min(1) @Max(100) int limit,
            @AuthenticationPrincipal LoginUser user) {
        return projects.list(user.id(), cursor, limit);
    }

    @Operation(summary = "A11 프로젝트 상세")
    @GetMapping("/{projectId}")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    ProjectDetail getProject(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                             @AuthenticationPrincipal LoginUser user) {
        return projects.detail(projectId, user.id());
    }

    @Operation(summary = "A16 프로젝트 삭제", description = """
            소유자만 지운다. 이 프로젝트의 문서, 분석, 검토, 출력, 검증 기록, 이벤트 행과 S3의 업로드 원본, 분석 산출물, 출력 파일을 그 자리에서 함께 지운다.
            분석이나 출력이 대기 중이거나 실행 중이면 409다. 파일 삭제가 실패하면 503이고 DB는 그대로 남으므로 다시 요청하면 된다.
            S3 백업은 만든 지 3일이 지나면 수명 주기 규칙으로 차례로 지워진다.""")
    @DeleteMapping("/{projectId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, PROJECT_BUSY, STORAGE_DELETE_FAILED})
    void deleteProject(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                       @AuthenticationPrincipal LoginUser user) {
        deletion.delete(projectId, user);
    }
}
