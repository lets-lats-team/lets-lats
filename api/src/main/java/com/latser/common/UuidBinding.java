package com.latser.common;

import org.springframework.web.bind.WebDataBinder;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.InitBinder;

import java.beans.PropertyEditorSupport;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * 경로와 쿼리의 UUID를 8-4-4-4-12 형식으로만 받는다. UUID.fromString은 "1-1-1-1-1"도 받는다.
 * 형식이 틀리면 변환 실패가 되고 ApiExceptionHandler가 경로 ID면 404로 바꾼다.
 */
@ControllerAdvice
class UuidBinding {

    private static final Pattern CANONICAL =
            Pattern.compile("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$");

    @InitBinder
    void strictUuid(WebDataBinder binder) {
        binder.registerCustomEditor(UUID.class, new PropertyEditorSupport() {
            @Override
            public void setAsText(String text) {
                if (!CANONICAL.matcher(text).matches()) {
                    throw new IllegalArgumentException("UUID 형식이 아닙니다.");
                }
                setValue(UUID.fromString(text));
            }
        });
    }
}
