package com.latser.common;

import org.springframework.http.HttpStatus;

/** 오류 본문 `code` 값. 계약 문서 6장 표와 같다. */
public enum ErrorCode {
    VALIDATION_FAILED(HttpStatus.BAD_REQUEST, "요청 값이 올바르지 않습니다."),
    CHECKSUM_MISMATCH(HttpStatus.BAD_REQUEST, "SHA-256이 출력 파일과 다릅니다."),
    TARGET_VERSION_MISMATCH(HttpStatus.BAD_REQUEST, "앱 버전이 출력의 대상 버전과 다릅니다."),
    UNAUTHENTICATED(HttpStatus.UNAUTHORIZED, "로그인이 필요합니다."),
    LOGIN_FAILED(HttpStatus.UNAUTHORIZED, "아이디나 비밀번호가 맞지 않습니다."),
    FORBIDDEN(HttpStatus.FORBIDDEN, "이 자료에 접근할 권한이 없습니다."),
    SIGNUP_CODE_INVALID(HttpStatus.FORBIDDEN, "가입 코드가 맞지 않거나 지금은 가입을 받지 않습니다."),
    CSRF_TOKEN_INVALID(HttpStatus.FORBIDDEN, "보안 토큰이 없거나 맞지 않습니다. 내 정보를 다시 불러온 뒤 시도하세요."),
    NOT_FOUND(HttpStatus.NOT_FOUND, "자료를 찾을 수 없습니다."),
    BACKGROUND_NOT_FOUND(HttpStatus.NOT_FOUND, "이 분석에는 배경 레이어가 없습니다."),
    LOGIN_ID_TAKEN(HttpStatus.CONFLICT, "이미 쓰고 있는 아이디입니다."),
    IDEMPOTENCY_CONFLICT(HttpStatus.CONFLICT, "같은 요청 ID로 다른 입력이 들어왔습니다."),
    REVIEW_VERSION_CONFLICT(HttpStatus.CONFLICT, "다른 화면에서 먼저 저장했습니다. 최신 검토 버전으로 다시 불러오세요."),
    ANALYSIS_NOT_READY(HttpStatus.CONFLICT, "분석이 아직 검토 단계가 아닙니다."),
    EXPORT_NOT_CHECKABLE(HttpStatus.CONFLICT, "SHD 출력이 아니거나 아직 준비되지 않았습니다."),
    PROJECT_BUSY(HttpStatus.CONFLICT, "분석이나 출력이 진행 중입니다. 끝난 뒤 다시 지우세요."),
    DOCUMENT_IN_USE(HttpStatus.CONFLICT, "이미 판독에 쓴 파일이라 지울 수 없습니다."),
    UNSUPPORTED_MEDIA_TYPE(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "이 문서 역할에서 받지 않는 파일 형식입니다."),
    UNSUPPORTED_CONTENT_TYPE(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "요청 본문은 application/json이어야 합니다."),
    SHD_REQUIRED_UNCONFIRMED(HttpStatus.UNPROCESSABLE_CONTENT, "SHD에 필요한 항목 가운데 확정하지 않은 항목이 있습니다."),
    SHD_MODEL_UNSUPPORTED(HttpStatus.UNPROCESSABLE_CONTENT, "SHD로 출력할 수 없는 장비가 있습니다. 모델명과 장비 종류 및 가져오기 검증 여부를 확인하세요."),
    SHD_DRAFT_CONFIRMATION_REQUIRED(HttpStatus.UNPROCESSABLE_CONTENT, "LATS에서 실내기별 전력과 전류가 0으로 바뀔 수 있습니다. 확인 후 초안으로 출력하세요."),
    STORAGE_DELETE_FAILED(HttpStatus.SERVICE_UNAVAILABLE, "파일을 지우지 못했습니다. 잠시 뒤 다시 시도하세요."),
    STORAGE_DOWNLOAD_FAILED(HttpStatus.SERVICE_UNAVAILABLE, "출력 파일을 내려받지 못했습니다. 잠시 뒤 다시 시도하세요."),
    /** 이번 판의 컨트롤러 껍데기 전용. openapi.json에는 넣지 않는다. */
    NOT_IMPLEMENTED(HttpStatus.NOT_IMPLEMENTED, "아직 구현하지 않은 API입니다.");

    private final HttpStatus status;
    private final String message;

    ErrorCode(HttpStatus status, String message) {
        this.status = status;
        this.message = message;
    }

    public HttpStatus status() {
        return status;
    }

    public String message() {
        return message;
    }
}
