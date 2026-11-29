package com.latser.export;

import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.NotImplementedException;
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

    @Operation(summary = "A06 출력 요청(CSV, PDF, SHD)")
    @PostMapping(value = "/api/analyses/{analysisId}/exports", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT,
            REVIEW_VERSION_CONFLICT, ANALYSIS_NOT_READY, SHD_REQUIRED_UNCONFIRMED})
    ExportAccepted createExport(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
                                @Valid @RequestBody CreateExportRequest request) {
        throw new NotImplementedException();
    }

    @Operation(summary = "A07 출력 상태와 내려받기 주소")
    @GetMapping("/api/exports/{exportId}")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    ExportView getExport(@Parameter(example = Examples.EXPORT_ID) @PathVariable UUID exportId) {
        throw new NotImplementedException();
    }
}
