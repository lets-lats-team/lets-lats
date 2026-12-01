package com.latser.common;

/** 경로나 본문이 가리키는 자료가 없다. 404 NOT_FOUND가 된다. */
public class NotFoundException extends RuntimeException {
    public NotFoundException() {
        super(ErrorCode.NOT_FOUND.message());
    }
}
