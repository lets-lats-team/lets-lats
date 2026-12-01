package com.latser.common;

/** 형식은 맞지만 값으로는 요청을 처리할 수 없다. 400 VALIDATION_FAILED와 필드 하나의 오류가 된다. */
public class InvalidRequestException extends RuntimeException {

    private final String field;

    public InvalidRequestException(String field, String message) {
        super(message);
        this.field = field;
    }

    public String field() {
        return field;
    }
}
