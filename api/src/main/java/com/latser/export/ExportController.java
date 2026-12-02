package com.latser.export;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.Access;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.NotFoundException;
import com.latser.common.NotImplementedException;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;
import java.util.UUID;

import static com.latser.common.ErrorCode.ANALYSIS_NOT_READY;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.IDEMPOTENCY_CONFLICT;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.REVIEW_VERSION_CONFLICT;
import static com.latser.common.ErrorCode.SHD_REQUIRED_UNCONFIRMED;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
class ExportController {

    private final ExportRepository exports;
    private final ObjectStorage storage;
    private final JsonMapper json;

    private final Access access;

    ExportController(ExportRepository exports, ObjectStorage storage, JsonMapper json, Access access) {
        this.access = access;
        this.exports = exports;
        this.storage = storage;
        this.json = json;
    }

    @Operation(summary = "A06 출력 요청(CSV, PDF, SHD)")
    @PostMapping(value = "/api/analyses/{analysisId}/exports", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT,
            REVIEW_VERSION_CONFLICT, ANALYSIS_NOT_READY, SHD_REQUIRED_UNCONFIRMED})
    ExportAccepted createExport(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
                                @Valid @RequestBody CreateExportRequest request,
                                @AuthenticationPrincipal LoginUser user) {
        access.requireAnalysisOwner(analysisId, user);
        if (!(request instanceof CreateExportRequest.Shd shd)) {
            throw new NotImplementedException();   // CSV, PDF는 시연 뒤
        }
        // shortcut: MS 골격은 shd_required 확정과 카탈로그 검사(422)를 하지 않는다. PR 14에서 넣는다
        int currentVersion = exports.reviewVersion(analysisId).orElseThrow(NotFoundException::new);
        var existing = exports.findByRequest(analysisId, shd.requestId());
        if (existing.isPresent()) {
            return existing.get();
        }
        ExportRepository.SystemRow system = exports.system(analysisId, shd.systemKey()).orElseThrow(NotFoundException::new);
        int version = shd.reviewVersion() == null ? currentVersion : shd.reviewVersion();
        exports.insertIfAbsent(analysisId, system, version, shd, Skeleton.sha256Hex(json.writeValueAsString(shd)));
        return exports.findByRequest(analysisId, shd.requestId()).orElseThrow();
    }

    @Operation(summary = "A07 출력 상태와 내려받기 주소")
    @GetMapping("/api/exports/{exportId}")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    ExportView getExport(@Parameter(example = Examples.EXPORT_ID) @PathVariable UUID exportId, @AuthenticationPrincipal LoginUser user) {
        access.requireExportReader(exportId, user);
        ExportRepository.Row row = exports.find(exportId).orElseThrow(NotFoundException::new);
        String fileName = null;
        ObjectStorage.SignedUrl download = null;
        if (row.state() == ExportState.READY) {
            fileName = "%s_v%d.shd".formatted(row.systemKey(), row.reviewVersion());
            download = storage.presignGet(row.objectKey(), fileName);
        }
        return new ExportView(row.id(), row.analysisId(), row.format(), row.state(), row.systemKey(), row.reviewVersion(),
                row.targetVersion(), fileName, download == null ? null : row.sha256(),
                download == null ? null : download.url(), download == null ? null : download.expiresAt(),
                row.errorCode(), row.createdAt(), List.of());
    }
}
