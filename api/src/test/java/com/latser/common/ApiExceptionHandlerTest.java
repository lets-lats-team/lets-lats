package com.latser.common;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.sql.SQLException;

import org.junit.jupiter.api.Test;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.ProblemDetail;
import org.springframework.mock.web.MockHttpServletRequest;

/** 무결성 오류 중 등록 요청의 외래 키 위반만 404로 바꾼다. 실제 PostgreSQL이 이 SQLState를 내는지는 ProjectDeleteTest가 본다. */
class ApiExceptionHandlerTest {

    final ApiExceptionHandler handler = new ApiExceptionHandler();
    final MockHttpServletRequest request = new MockHttpServletRequest("POST", "/api/projects/p/documents");

    @Test
    void foreignKeyViolationIs404() {
        ProblemDetail p = handler.integrityViolation(violation("23503"), request);
        assertThat(p.getStatus()).isEqualTo(404);
        assertThat(p.getProperties()).containsEntry("code", "NOT_FOUND");
    }

    @Test
    void otherIntegrityErrorsStayServerErrors() {
        DataIntegrityViolationException unique = violation("23505");
        assertThatThrownBy(() -> handler.integrityViolation(unique, request)).isSameAs(unique);
    }

    @Test
    void foreignKeyViolationOnDeleteStaysServerError() {
        // A16이 지울 자식 행을 빠뜨린 경우다. 404로 바꾸면 자료가 남았는데 화면은 지워졌다고 본다
        DataIntegrityViolationException fk = violation("23503");
        MockHttpServletRequest delete = new MockHttpServletRequest("DELETE", "/api/projects/p");
        assertThatThrownBy(() -> handler.integrityViolation(fk, delete)).isSameAs(fk);
    }

    private static DataIntegrityViolationException violation(String state) {
        return new DataIntegrityViolationException("x", new SQLException("x", state));
    }
}
