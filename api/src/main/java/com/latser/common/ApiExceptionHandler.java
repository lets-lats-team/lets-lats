package com.latser.common;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.context.support.DefaultMessageSourceResolvable;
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
import java.util.List;

/** 오류를 Problem 형식(application/problem+json)으로 바꾼다. */
@RestControllerAdvice
public class ApiExceptionHandler {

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
        return problem(e.code(), request);
    }

    @ExceptionHandler(NotFoundException.class)
    ProblemDetail notFound(NotFoundException e, HttpServletRequest request) {
        return problem(ErrorCode.NOT_FOUND, request);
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
