package com.latser.common;

import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.support.DefaultMessageSourceResolvable;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.ProblemDetail;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.validation.FieldError;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import java.net.URI;
import java.sql.SQLException;
import java.util.List;
import java.util.Set;

/** 오류를 Problem 형식(application/problem+json)으로 바꾼다. */
@RestControllerAdvice
public class ApiExceptionHandler {

    private static final String FOREIGN_KEY_VIOLATION = "23503";
    /** text의 NUL 문자(22021, character_not_in_repertoire)와 jsonb의 U+0000 이스케이프(22P05, untranslatable_character) */
    private static final Set<String> UNSTORABLE_TEXT = Set.of("22021", "22P05");
    private static final Set<String> BODY_METHODS = Set.of("POST", "PUT", "PATCH");
    private static final Logger log = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ProblemDetail invalidBody(MethodArgumentNotValidException e, HttpServletRequest request) {
        List<Problem.FieldError> errors = e.getBindingResult().getAllErrors().stream()
                .map(err -> new Problem.FieldError(
                        err instanceof FieldError f ? f.getField() : err.getObjectName(),
                        err.getDefaultMessage()))
                .toList();
        return validationFailed(errors, request);
    }

    @ExceptionHandler(HandlerMethodValidationException.class)
    ProblemDetail invalidParameter(HandlerMethodValidationException e, HttpServletRequest request) {
        List<Problem.FieldError> errors = e.getParameterValidationResults().stream()
                .flatMap(r -> r.getResolvableErrors().stream()
                        .map(err -> new Problem.FieldError(r.getMethodParameter().getParameterName(),
                                ((DefaultMessageSourceResolvable) err).getDefaultMessage())))
                .toList();
        return validationFailed(errors, request);
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ProblemDetail unreadable(HttpMessageNotReadableException e, HttpServletRequest request) {
        return validationFailed(List.of(new Problem.FieldError("body", "본문 형식이 올바르지 않습니다.")), request);
    }

    /** 경로의 ID가 UUID가 아니면 그런 자료는 없으므로 404, 쿼리 값이 틀리면 400이다. */
    @ExceptionHandler(MethodArgumentTypeMismatchException.class)
    ProblemDetail typeMismatch(MethodArgumentTypeMismatchException e, HttpServletRequest request) {
        if (e.getParameter().hasParameterAnnotation(PathVariable.class)) {
            return problem(ErrorCode.NOT_FOUND, request);
        }
        return validationFailed(List.of(new Problem.FieldError(e.getName(), "형식이 올바르지 않습니다.")), request);
    }

    @ExceptionHandler(UnsupportedFileTypeException.class)
    ProblemDetail unsupportedFileType(UnsupportedFileTypeException e, HttpServletRequest request) {
        ProblemDetail p = problem(ErrorCode.UNSUPPORTED_MEDIA_TYPE, request);
        p.setProperty("allowedExtensions", e.allowedExtensions());
        return p;
    }

    /** 처리하지 않으면 Spring이 본문 없이 415를 보내 화면이 code로 분기하지 못한다. */
    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    ProblemDetail unsupportedContentType(HttpMediaTypeNotSupportedException e, HttpServletRequest request) {
        return problem(ErrorCode.UNSUPPORTED_CONTENT_TYPE, request);
    }

    @ExceptionHandler(InvalidRequestException.class)
    ProblemDetail invalidRequest(InvalidRequestException e, HttpServletRequest request) {
        return validationFailed(List.of(new Problem.FieldError(e.field(), e.getMessage())), request);
    }

    @ExceptionHandler(ApiException.class)
    ProblemDetail apiError(ApiException e, HttpServletRequest request) {
        ProblemDetail p = problem(e.code(), request);
        e.properties().forEach(p::setProperty);
        return p;
    }

    @ExceptionHandler(NotFoundException.class)
    ProblemDetail notFound(NotFoundException e, HttpServletRequest request) {
        return problem(ErrorCode.NOT_FOUND, request);
    }

    /**
     * 등록(POST)의 확인과 INSERT 사이에 부모 행이 지워지면(A16) 외래 키 위반이다. 그런 자료는 이제 없으므로 404다.
     * 삭제(A16) 자체의 외래 키 위반은 지울 행을 빠뜨린 것이므로 다른 무결성 오류처럼 500으로 남긴다.
     * PostgreSQL이 저장하지 못하는 문자(NUL)가 든 본문 입력은 어느 필드든 400이다. 필드 이름은 DB 오류에 없어 body로 답한다.
     * DB와 연결이 모두 UTF-8이라 서버 쪽 문자 변환은 없고 두 SQLState는 요청에서 온 문자열로만 생긴다.
     */
    @ExceptionHandler(DataIntegrityViolationException.class)
    ProblemDetail integrityViolation(DataIntegrityViolationException e, HttpServletRequest request) {
        // Set.of(...).contains(null)은 false가 아니라 예외라서 SQLState가 없으면 원래 오류로 둔다
        if (e.getMostSpecificCause() instanceof SQLException s && s.getSQLState() != null) {
            // 본문이 있는 요청만 입력 문제로 본다. 서버 쪽 원인이 섞여도 운영 로그에서 PostgreSQL 원문으로 가릴 수 있게 남긴다
            if (UNSTORABLE_TEXT.contains(s.getSQLState()) && BODY_METHODS.contains(request.getMethod())) {
                log.warn("저장할 수 없는 문자로 400: {} {} SQLState {} {}", request.getMethod(), request.getRequestURI(),
                        s.getSQLState(), s.getMessage());
                return validationFailed(List.of(new Problem.FieldError("body", "저장할 수 없는 문자(NUL)가 들어 있습니다.")), request);
            }
            if ("POST".equals(request.getMethod()) && FOREIGN_KEY_VIOLATION.equals(s.getSQLState())) {
                return problem(ErrorCode.NOT_FOUND, request);
            }
        }
        throw e;
    }

    @ExceptionHandler(NotImplementedException.class)
    ProblemDetail notImplemented(NotImplementedException e, HttpServletRequest request) {
        return problem(ErrorCode.NOT_IMPLEMENTED, request);
    }

    private static ProblemDetail validationFailed(List<Problem.FieldError> errors, HttpServletRequest request) {
        ProblemDetail p = problem(ErrorCode.VALIDATION_FAILED, request);
        p.setProperty("errors", errors);
        return p;
    }

    public static ProblemDetail problem(ErrorCode code, HttpServletRequest request) {
        ProblemDetail p = ProblemDetail.forStatusAndDetail(code.status(), code.message());
        p.setInstance(URI.create(request.getRequestURI()));
        p.setProperty("code", code.name());
        return p;
    }
}
