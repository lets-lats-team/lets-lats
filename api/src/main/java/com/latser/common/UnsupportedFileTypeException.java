package com.latser.common;

import java.util.List;

/** 문서 역할이 받지 않는 확장자. 415 UNSUPPORTED_MEDIA_TYPE과 허용 확장자로 바뀐다. */
public class UnsupportedFileTypeException extends RuntimeException {

    private final List<String> allowedExtensions;

    public UnsupportedFileTypeException(List<String> allowedExtensions) {
        this.allowedExtensions = List.copyOf(allowedExtensions);
    }

    public List<String> allowedExtensions() {
        return allowedExtensions;
    }
}
