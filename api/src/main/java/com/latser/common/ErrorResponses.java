package com.latser.common;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/** 엔드포인트가 낼 수 있는 오류 code. OpenApiConfig가 상태 코드별 응답과 예시로 바꿔 문서에 넣는다. */
@Target(ElementType.METHOD)
@Retention(RetentionPolicy.RUNTIME)
public @interface ErrorResponses {
    ErrorCode[] value();
}
