package com.latser.common;

/** 확장 필드 없이 code 하나로 끝나는 오류. 상태 코드는 ErrorCode가 정한다. */
public class ApiException extends RuntimeException {

    private final ErrorCode code;

    public ApiException(ErrorCode code) {
        super(code.message());
        this.code = code;
    }

    public ErrorCode code() {
        return code;
    }
}
