package com.latser.common;

import java.lang.annotation.Documented;
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * 계약에서 null이 될 수 있는 필드. 표시하지 않은 필드는 required다.
 * {@code @Schema(nullable = true)}를 쓰지 않는 이유: springdoc이 그 값을 참조 대상 스키마에 옮겨 적어 다른 곳까지 nullable이 된다.
 */
@Documented
@Retention(RetentionPolicy.RUNTIME)
@Target({ElementType.RECORD_COMPONENT, ElementType.FIELD, ElementType.METHOD, ElementType.PARAMETER})
public @interface Nullable {
}
