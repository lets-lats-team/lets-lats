package com.latser.document;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.Access;
import com.latser.common.ApiException;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.json.JsonMapper;

import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

import static com.latser.common.ErrorCode.DOCUMENT_IN_USE;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.IDEMPOTENCY_CONFLICT;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.STORAGE_DELETE_FAILED;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.UNSUPPORTED_MEDIA_TYPE;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
@RequestMapping("/api/projects/{projectId}")
class DocumentController {

    /** A02A가 만드는 키의 꼬리. 소문자 UUID와 소문자 확장자 */
    private static final Pattern UPLOAD_NAME = Pattern.compile("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\\.[a-z0-9]+");

    private final DocumentRepository documents;
    private final DocumentDeletion deletion;
    private final ObjectStorage storage;
    private final JsonMapper json;
    private final Access access;

    DocumentController(DocumentRepository documents, DocumentDeletion deletion, ObjectStorage storage, JsonMapper json, Access access) {
        this.access = access;
        this.documents = documents;
        this.deletion = deletion;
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
        String ext = DocumentRole.extension(request.fileName());
        String key = "projects/%s/uploads/%s.%s".formatted(projectId, UUID.randomUUID(), ext);
        String contentType = DocumentRole.contentType(ext);
        ObjectStorage.SignedUrl put = storage.presignPut(key, contentType, request.fileSize());
        return new UploadTicket(key, put.url(), "PUT", Map.of("Content-Type", contentType), put.expiresAt());
    }

    @Operation(summary = "A02 문서 등록")
    @PostMapping(value = "/documents", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT, UNSUPPORTED_MEDIA_TYPE})
    DocumentCreated createDocument(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                                   @Valid @RequestBody CreateDocumentRequest request,
                                   @AuthenticationPrincipal LoginUser user) {
        access.requireProjectOwner(projectId, user);
        String requestHash = Skeleton.sha256Hex(json.writeValueAsString(request));
        // 다시 보낸 요청은 입력 검사와 S3 확인 없이 판정한다. 같은 내용이면 기존 문서이고 다르면 409다
        var existing = documents.findByRequest(projectId, request.requestId());
        if (existing.isPresent()) {
            return replayed(existing.get(), requestHash);
        }
        request.role().requireAccepted(request.fileName());
        String prefix = "projects/%s/uploads/".formatted(projectId);
        String key = request.objectKey();
        if (!key.startsWith(prefix) || !UPLOAD_NAME.matcher(key.substring(prefix.length())).matches()) {
            throw new InvalidRequestException("objectKey", "이 프로젝트의 A02A로 받은 업로드 키가 아닙니다.");
        }
        if (!DocumentRole.extension(key).equals(DocumentRole.extension(request.fileName()))) {
            throw new InvalidRequestException("objectKey", "업로드 키의 확장자가 파일 이름의 확장자와 다릅니다.");
        }
        // 트랜잭션 밖에서 부른다. 그 사이 프로젝트가 지워지면 INSERT의 외래 키 위반이 404가 된다
        long size;
        try {
            size = storage.requireUploaded(key, CreateUploadRequest.MAX_UPLOAD_BYTES);
        } catch (InvalidRequestException e) {
            // 소유자 확인 뒤 A16이 객체를 지웠을 수 있다. 그러면 파일 문제가 아니라 404다
            requireProjectStillExists(projectId);
            throw e;
        }
        var inserted = documents.insertIfAbsent(projectId, request, size,
                request.scope() == null ? "{}" : json.writeValueAsString(request.scope()), requestHash);
        if (inserted.isPresent()) {
            return new DocumentCreated(inserted.get());
        }
        // 넣지 못했는데 requestId로도 없으면 objectKey를 이미 다른 문서가 쓰고 있거나 그 사이 프로젝트가 지워졌다
        var raced = documents.findByRequest(projectId, request.requestId());
        if (raced.isEmpty()) {
            requireProjectStillExists(projectId);
            throw new InvalidRequestException("objectKey", "이미 다른 문서로 등록한 업로드 키입니다.");
        }
        return replayed(raced.get(), requestHash);
    }

    @Operation(summary = "A02B 문서 삭제", description = """
            소유자만 지운다. 잘못 올린 도면이나 문서를 DB와 S3에서 함께 지운다.
            분석에 쓴 도면과, 실패하지 않은 분석에 넣은 문서는 409다. 파일 삭제가 실패하면 503이고 문서는 그대로 남는다.""")
    @DeleteMapping("/documents/{documentId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, DOCUMENT_IN_USE, STORAGE_DELETE_FAILED})
    void deleteDocument(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                        @Parameter(example = Examples.DOCUMENT_ID) @PathVariable UUID documentId,
                        @AuthenticationPrincipal LoginUser user) {
        deletion.delete(projectId, documentId, user);
    }

    private void requireProjectStillExists(UUID projectId) {
        if (!documents.projectExists(projectId)) {
            throw new NotFoundException();
        }
    }

    private static DocumentCreated replayed(DocumentRepository.Registered existing, String requestHash) {
        if (!existing.requestHash().equals(requestHash)) {
            throw new ApiException(IDEMPOTENCY_CONFLICT);
        }
        return new DocumentCreated(existing.id());
    }
}
