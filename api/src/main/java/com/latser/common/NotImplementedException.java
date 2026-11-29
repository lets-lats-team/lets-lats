package com.latser.common;

/** 계약만 있고 구현 전인 엔드포인트가 던진다. */
public class NotImplementedException extends RuntimeException {
    public NotImplementedException() {
        super(ErrorCode.NOT_IMPLEMENTED.message());
    }
}
