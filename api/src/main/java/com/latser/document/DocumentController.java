package com.latser.document;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.Access;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.InvalidRequestException;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;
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
import tools.jackson.databind.json.JsonMapper;

import java.util.Locale;
import java.util.Map;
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

    private final DocumentRepository documents;
    private final ObjectStorage storage;
    private final JsonMapper json;
    private final Access access;

    DocumentController(DocumentRepository documents, ObjectStorage storage, JsonMapper json, Access access) {
        this.access = access;
        this.documents = documents;
        this.storage = storage;
        this.json = json;
    }

    @Operation(summary = "A02A 업로드 주소 받기")
    @PostMapping(value = "/uploads", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, UNSUPPORTED_MEDIA_TYPE})
    UploadTicket createUpload(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                              @Valid @RequestBody CreateUploadRequest request,
                              @AuthenticationPrincipal LoginUser user) {
        request.role().requireAccepted(request.fileName());
        access.requireProjectOwner(projectId, user);
        // 원본 이름(한글, 공백, 경로 구분자)은 키에 넣지 않고 A02에서 file_name으로 남긴다
        String name = request.fileName();
        String ext = name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        String key = "projects/%s/uploads/%s.%s".formatted(projectId, UUID.randomUUID(), ext);
        ObjectStorage.SignedUrl put = storage.presignPut(key, request.contentType());
        return new UploadTicket(key, put.url(), "PUT", Map.of("Content-Type", request.contentType()), put.expiresAt());
    }

    @Operation(summary = "A02 문서 등록")
    @PostMapping(value = "/documents", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT, UNSUPPORTED_MEDIA_TYPE})
    DocumentCreated createDocument(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                                   @Valid @RequestBody CreateDocumentRequest request,
                                   @AuthenticationPrincipal LoginUser user) {
        request.role().requireAccepted(request.fileName());
        access.requireProjectOwner(projectId, user);
        var existing = documents.findByRequest(projectId, request.requestId());
        if (existing.isPresent()) {
            return new DocumentCreated(existing.get());
        }
        if (!request.objectKey().startsWith("projects/%s/uploads/".formatted(projectId))) {
            throw new InvalidRequestException("objectKey", "이 프로젝트의 A02A로 받은 업로드 키가 아닙니다.");
        }
        documents.insertIfAbsent(projectId, request,
                request.scope() == null ? "{}" : json.writeValueAsString(request.scope()),
                Skeleton.sha256Hex(json.writeValueAsString(request)));
        // 넣지 못했는데 requestId로도 없으면 objectKey를 이미 다른 문서가 쓰고 있다
        return new DocumentCreated(documents.findByRequest(projectId, request.requestId()).orElseThrow(
                () -> new InvalidRequestException("objectKey", "이미 다른 문서로 등록한 업로드 키입니다.")));
    }
}
