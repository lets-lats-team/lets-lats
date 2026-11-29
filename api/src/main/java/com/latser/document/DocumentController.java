package com.latser.document;

import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.NotImplementedException;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.IDEMPOTENCY_CONFLICT;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.UNSUPPORTED_MEDIA_TYPE;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
@RequestMapping("/api/projects/{projectId}")
class DocumentController {

    @Operation(summary = "A02A 업로드 주소 받기")
    @PostMapping(value = "/uploads", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, UNSUPPORTED_MEDIA_TYPE})
    UploadTicket createUpload(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                              @Valid @RequestBody CreateUploadRequest request) {
        request.role().requireAccepted(request.fileName());
        throw new NotImplementedException();
    }

    @Operation(summary = "A02 문서 등록")
    @PostMapping(value = "/documents", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT, UNSUPPORTED_MEDIA_TYPE})
    DocumentCreated createDocument(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                                   @Valid @RequestBody CreateDocumentRequest request) {
        request.role().requireAccepted(request.fileName());
        throw new NotImplementedException();
    }
}
