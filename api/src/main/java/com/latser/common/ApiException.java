package com.latser.common;

import java.util.Map;

/** code와 그 code에 딸린 확장 필드(Problem)로 끝나는 오류. 상태 코드는 ErrorCode가 정한다. */
public class ApiException extends RuntimeException {

    private final ErrorCode code;
    private final Map<String, Object> properties;

    public ApiException(ErrorCode code) {
        this(code, Map.of());
    }

    public ApiException(ErrorCode code, Map<String, Object> properties) {
        super(code.message());
        this.code = code;
        this.properties = properties;
    }

    public ErrorCode code() {
        return code;
    }

    public Map<String, Object> properties() {
        return properties;
    }
}
