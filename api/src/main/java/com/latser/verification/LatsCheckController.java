package com.latser.verification;

import com.latser.auth.LoginUser;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

import static com.latser.common.ErrorCode.CHECKSUM_MISMATCH;
import static com.latser.common.ErrorCode.EXPORT_NOT_CHECKABLE;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.TARGET_VERSION_MISMATCH;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
class LatsCheckController {

    private final LatsCheckRepository checks;

    LatsCheckController(LatsCheckRepository checks) {
        this.checks = checks;
    }

    @Operation(summary = "A08 LATS 실물 검증 기록(VERIFIER)")
    @PostMapping(value = "/api/exports/{exportId}/lats-checks", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, CHECKSUM_MISMATCH, TARGET_VERSION_MISMATCH, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND,
            EXPORT_NOT_CHECKABLE})
    LatsCheckCreated createLatsCheck(@Parameter(example = Examples.EXPORT_ID) @PathVariable UUID exportId,
                                     @Valid @RequestBody CreateLatsCheckRequest request,
                                     @AuthenticationPrincipal LoginUser user) {
        // 검증 담당인지는 SecurityConfig가 본다
        return new LatsCheckCreated(checks.create(exportId, request, user.id()));
    }
}
