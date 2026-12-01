package com.latser.auth;

import com.latser.TestcontainersConfiguration;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 가입, 로그인, 로그아웃과 쿠키(T18의 M2 항목). 쿠키 속성과 Nginx 헤더(X-Forwarded-Proto)는 실제 Tomcat을 거쳐야
 * 드러나므로 실제 포트로 띄우고 쿠키는 직접 주고받는다.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        // springdoc은 문맥마다 전역 스키마 변환기를 더한다. 이 문맥에서 켜면 계약 시험 문맥의 null 표시가 섞인다
        properties = {"latser.auth.signup-code=" + AuthTest.SIGNUP_CODE, "springdoc.api-docs.enabled=false"})
@Import(TestcontainersConfiguration.class)
class AuthTest {

    static final String SIGNUP_CODE = "beta-test-code-0123456789";
    static final String TEST_PW = "correct-horse-battery";   // 시험용 값
    static final JsonMapper JSON = JsonMapper.builder().build();
    static final HttpClient HTTP = HttpClient.newHttpClient();

    @LocalServerPort
    int port;

    @Autowired
    JdbcTemplate jdbc;

    record Res(int status, String body, List<String> setCookies) {
        JsonNode json() {
            return JSON.readTree(body);
        }

        Optional<String> setCookie(String name) {
            return setCookies.stream().filter(c -> c.startsWith(name + "=")).findFirst();
        }

        String cookieValue(String name) {
            String c = setCookie(name).orElseThrow();
            return c.substring(name.length() + 1, c.indexOf(';'));
        }
    }

    /** 쿠키 상자. 받은 Set-Cookie를 담고 다음 요청에 보낸다. 값이 비면(만료) 뺀다. */
    static final class Jar {
        final Map<String, String> cookies = new LinkedHashMap<>();

        void take(Res res) {
            for (String c : res.setCookies()) {
                String name = c.substring(0, c.indexOf('='));
                String value = c.substring(name.length() + 1, c.indexOf(';') < 0 ? c.length() : c.indexOf(';'));
                if (value.isEmpty() || c.contains("Max-Age=0")) {
                    cookies.remove(name);
                } else {
                    cookies.put(name, value);
                }
            }
        }

        Jar copy() {
            Jar j = new Jar();
            j.cookies.putAll(cookies);
            return j;
        }
    }

    Res send(String method, String path, String body, Jar jar, Map<String, String> headers) throws Exception {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .method(method, body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(body));
        if (body != null) {
            b.header("Content-Type", "application/json");
        }
        if (jar != null && !jar.cookies.isEmpty()) {
            b.header("Cookie", String.join("; ", jar.cookies.entrySet().stream().map(e -> e.getKey() + "=" + e.getValue()).toList()));
        }
        headers.forEach(b::header);
        HttpResponse<String> r = HTTP.send(b.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        Res res = new Res(r.statusCode(), r.body(), r.headers().allValues("Set-Cookie"));
        if (jar != null) {
            jar.take(res);
        }
        return res;
    }

    Res send(String method, String path, String body, Jar jar) throws Exception {
        return send(method, path, body, jar, Map.of());
    }

    /** 로그인한 뒤의 상태 변경 요청: 쿠키의 XSRF 값을 헤더로 보낸다. */
    Res sendWithCsrf(String method, String path, String body, Jar jar) throws Exception {
        return send(method, path, body, jar, Map.of("X-XSRF-TOKEN", jar.cookies.get("XSRF-TOKEN")));
    }

    static String newLoginId() {
        return "u" + UUID.randomUUID().toString().substring(0, 8);
    }

    Res signup(String code, String loginId, String password, String name) throws Exception {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("signupCode", code);
        body.put("loginId", loginId);
        body.put("password", password);
        body.put("displayName", name);
        return send("POST", "/api/auth/signup", JSON.writeValueAsString(body), null);
    }

    Res login(String loginId, String password, Jar jar, Map<String, String> headers) throws Exception {
        return send("POST", "/api/auth/login",
                JSON.writeValueAsString(Map.of("loginId", loginId, "password", password)), jar, headers);
    }

    Jar signedUpAndLoggedIn(String loginId) throws Exception {
        assertThat(signup(SIGNUP_CODE, loginId, TEST_PW, "설계 담당").status()).isEqualTo(201);
        Jar jar = new Jar();
        assertThat(login(loginId, TEST_PW, jar, Map.of()).status()).isEqualTo(200);
        return jar;
    }

    @Test
    void signupCodeIsCheckedBeforeDuplicateLoginId() throws Exception {
        String id = newLoginId();
        assertThat(signup(SIGNUP_CODE, id, TEST_PW, "설계 담당").status()).isEqualTo(201);
        // 코드를 모르는 사람은 아이디가 있는지 알 수 없다
        Res wrong = signup("wrong-code-wrong-code", id, TEST_PW, "설계 담당");
        assertThat(wrong.status()).isEqualTo(403);
        assertThat(wrong.json().get("code").asString()).isEqualTo("SIGNUP_CODE_INVALID");
        assertThat(signup(null, id, TEST_PW, "설계 담당").status()).isEqualTo(403);
        assertThat(signup("", id, TEST_PW, "설계 담당").status()).isEqualTo(403);
        Res taken = signup(SIGNUP_CODE, id, TEST_PW, "설계 담당");
        assertThat(taken.status()).isEqualTo(409);
        assertThat(taken.json().get("code").asString()).isEqualTo("LOGIN_ID_TAKEN");
        assertThat(jdbc.queryForObject("SELECT role FROM app_user WHERE auth_subject = ?", String.class, id)).isEqualTo("USER");
    }

    @Test
    void signupNormalizesLoginIdAndChecksFormat() throws Exception {
        String id = newLoginId();
        assertThat(signup(SIGNUP_CODE, "  " + id.toUpperCase() + " ", TEST_PW, " 설계 담당 ").status()).isEqualTo(201);
        assertThat(login(id, TEST_PW, new Jar(), Map.of()).status()).isEqualTo(200);
        assertThat(jdbc.queryForObject("SELECT display_name FROM app_user WHERE auth_subject = ?", String.class, id))
                .isEqualTo("설계 담당");

        assertInvalid(signup(SIGNUP_CODE, "ab", TEST_PW, "이름"), "loginId");
        assertInvalid(signup(SIGNUP_CODE, "has space", TEST_PW, "이름"), "loginId");
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), "short-pw9", "이름"), "password");
        // 한글 25자는 25자이지만 UTF-8 75바이트라 bcrypt 한도(72바이트)를 넘는다
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), "가".repeat(25), "이름"), "password");
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), TEST_PW, "   "), "displayName");
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), TEST_PW, "가".repeat(41)), "displayName");
    }

    private static void assertInvalid(Res res, String field) {
        assertThat(res.status()).isEqualTo(400);
        assertThat(res.json().get("code").asString()).isEqualTo("VALIDATION_FAILED");
        assertThat(res.json().get("errors").get(0).get("field").asString()).isEqualTo(field);
    }

    @Test
    void loginFailuresLookTheSame() throws Exception {
        String id = newLoginId();
        signup(SIGNUP_CODE, id, TEST_PW, "설계 담당");
        List<Res> failures = List.of(
                login("nobody-" + id, TEST_PW, new Jar(), Map.of()),
                login(id, "wrong-password-1", new Jar(), Map.of()),
                login("seed-user", TEST_PW, new Jar(), Map.of()),   // 비밀번호 없는 계정
                login(id, "가".repeat(30), new Jar(), Map.of()));      // bcrypt 한도를 넘는 입력
        for (Res r : failures) {
            assertThat(r.status()).isEqualTo(401);
            assertThat(r.json().get("code").asString()).isEqualTo("LOGIN_FAILED");
            assertThat(r.json().get("detail").asString()).isEqualTo(failures.getFirst().json().get("detail").asString());
            assertThat(r.setCookie("SESSION")).isEmpty();
        }
        assertThat(send("POST", "/api/auth/login", "{\"loginId\": \"\", \"password\": \"\"}", null).status()).isEqualTo(400);
    }

    @Test
    void loginIssuesPersistentSessionAndCsrfCookies() throws Exception {
        String id = newLoginId();
        signup(SIGNUP_CODE, id, TEST_PW, "설계 담당");
        Jar jar = new Jar();
        Res res = login(id, TEST_PW, jar, Map.of());
        assertThat(res.status()).isEqualTo(200);
        assertThat(res.json().get("loginId").asString()).isEqualTo(id);
        assertThat(res.json().get("role").asString()).isEqualTo("USER");

        String session = res.setCookie("SESSION").orElseThrow();
        assertThat(session).contains("Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=1209600").doesNotContain("Secure");
        String xsrf = res.setCookie("XSRF-TOKEN").orElseThrow();
        assertThat(xsrf).contains("Path=/", "SameSite=Lax").doesNotContain("HttpOnly").doesNotContain("Secure");

        // 쿠키 값은 세션 ID의 base64다. 세션은 DB에 있고 운영자가 아이디로 찾을 수 있다
        String sessionId = new String(Base64.getDecoder().decode(res.cookieValue("SESSION")), StandardCharsets.UTF_8);
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT principal_name, max_inactive_interval FROM spring_session WHERE session_id = ?", sessionId);
        assertThat(row.get("principal_name")).isEqualTo(id);
        assertThat(row.get("max_inactive_interval")).isEqualTo(1209600);

        Res me = send("GET", "/api/auth/me", null, jar);
        assertThat(me.status()).isEqualTo(200);
        assertThat(me.json().get("displayName").asString()).isEqualTo("설계 담당");
    }

    @Test
    void cookiesAreSecureBehindHttpsProxy() throws Exception {
        String id = newLoginId();
        signup(SIGNUP_CODE, id, TEST_PW, "설계 담당");
        Res res = login(id, TEST_PW, new Jar(), Map.of("X-Forwarded-Proto", "https"));
        assertThat(res.status()).isEqualTo(200);
        assertThat(res.setCookie("SESSION").orElseThrow()).contains("Secure");
        assertThat(res.setCookie("XSRF-TOKEN").orElseThrow()).contains("Secure");
    }

    @Test
    void loginAgainReplacesSession() throws Exception {
        String id = newLoginId();
        Jar jar = signedUpAndLoggedIn(id);
        Jar before = jar.copy();
        String oldXsrf = jar.cookies.get("XSRF-TOKEN");
        assertThat(login(id, TEST_PW, jar, Map.of()).status()).isEqualTo(200);
        assertThat(jar.cookies.get("SESSION")).isNotEqualTo(before.cookies.get("SESSION"));
        assertThat(jar.cookies.get("XSRF-TOKEN")).isNotEqualTo(oldXsrf);
        String oldId = new String(Base64.getDecoder().decode(before.cookies.get("SESSION")), StandardCharsets.UTF_8);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM spring_session WHERE session_id = ?", Integer.class, oldId)).isZero();
        assertThat(send("GET", "/api/auth/me", null, before).status()).isEqualTo(401);
        assertThat(send("GET", "/api/auth/me", null, jar).status()).isEqualTo(200);
    }

    @Test
    void requestsWithoutLoginAre401EvenWithoutCsrfHeader() throws Exception {
        Res me = send("GET", "/api/auth/me", null, null);
        assertThat(me.status()).isEqualTo(401);
        assertThat(me.json().get("code").asString()).isEqualTo("UNAUTHENTICATED");
        // CSRF 검사가 먼저 돌지만 로그인하지 않은 요청은 401로 답한다
        Res post = send("POST", "/api/projects", "{\"name\": \"x\"}", null);
        assertThat(post.status()).isEqualTo(401);
        assertThat(post.json().get("code").asString()).isEqualTo("UNAUTHENTICATED");
        assertThat(send("PATCH", "/api/analyses/" + UUID.randomUUID() + "/reviews", "{}", null).status()).isEqualTo(401);
        assertThat(send("POST", "/api/auth/logout", null, null).status()).isEqualTo(401);
    }

    @Test
    void stateChangesAfterLoginNeedCsrfHeader() throws Exception {
        Jar jar = signedUpAndLoggedIn(newLoginId());
        Res noHeader = send("POST", "/api/projects", "{\"name\": \"헤더 없음\"}", jar);
        assertThat(noHeader.status()).isEqualTo(403);
        assertThat(noHeader.json().get("code").asString()).isEqualTo("CSRF_TOKEN_INVALID");
        assertThat(send("POST", "/api/projects", "{\"name\": \"틀린 헤더\"}", jar, Map.of("X-XSRF-TOKEN", "nope")).status())
                .isEqualTo(403);
        assertThat(send("PATCH", "/api/analyses/" + UUID.randomUUID() + "/reviews", "{}", jar).status()).isEqualTo(403);
        assertThat(send("POST", "/api/auth/logout", null, jar).status()).isEqualTo(403);
        assertThat(sendWithCsrf("POST", "/api/projects", "{\"name\": \"헤더 있음\"}", jar).status()).isEqualTo(201);
    }

    @Test
    void csrfTokenIsReadOnlyFromHeader() throws Exception {
        Jar jar = signedUpAndLoggedIn(newLoginId());
        // 기본 처리기는 _csrf 파라미터도 받는다. 헤더만 받아야 한다
        Res res = send("POST", "/api/projects?_csrf=" + jar.cookies.get("XSRF-TOKEN"), "{\"name\": \"파라미터 토큰\"}", jar);
        assertThat(res.status()).isEqualTo(403);
        assertThat(res.json().get("code").asString()).isEqualTo("CSRF_TOKEN_INVALID");
    }

    @Test
    void passwordOfOnlySpacesWorksForSignupAndLogin() throws Exception {
        String id = newLoginId();
        String spaces = " ".repeat(10);
        assertThat(signup(SIGNUP_CODE, id, spaces, "공백 비밀번호").status()).isEqualTo(201);
        assertThat(login(id, spaces, new Jar(), Map.of()).status()).isEqualTo(200);
    }

    @Test
    void controlCharactersAreRejectedWithout500() throws Exception {
        assertThat(login("\u0000abcd", TEST_PW, new Jar(), Map.of()).status()).isEqualTo(401);
        assertInvalid(signup(SIGNUP_CODE, "ab\u0000cd", TEST_PW, "이름"), "loginId");
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), TEST_PW, "이\u0000름"), "displayName");
    }

    @Test
    void lengthsCountCharactersNotUtf16Units() throws Exception {
        // 이모지 하나는 UTF-16 두 칸이지만 한 글자다
        assertInvalid(signup(SIGNUP_CODE, newLoginId(), "\uD83D\uDE00".repeat(5), "이름"), "password");
        assertThat(signup(SIGNUP_CODE, newLoginId(), "\uD83D\uDE00".repeat(10), "이름").status()).isEqualTo(201);
    }

    @Test
    void meReissuesCsrfCookieOnlyWhenMissing() throws Exception {
        Jar jar = signedUpAndLoggedIn(newLoginId());
        assertThat(send("GET", "/api/auth/me", null, jar).setCookie("XSRF-TOKEN")).isEmpty();
        // 앱을 다시 열면 세션 쿠키만 남는다
        jar.cookies.remove("XSRF-TOKEN");
        Res me = send("GET", "/api/auth/me", null, jar);
        assertThat(me.status()).isEqualTo(200);
        assertThat(me.setCookie("XSRF-TOKEN")).isPresent();
        assertThat(sendWithCsrf("POST", "/api/projects", "{\"name\": \"다시 연 앱\"}", jar).status()).isEqualTo(201);
    }

    @Test
    void logoutEndsOnlyThisSession() throws Exception {
        String id = newLoginId();
        Jar pc = signedUpAndLoggedIn(id);
        Jar phone = new Jar();
        assertThat(login(id, TEST_PW, phone, Map.of()).status()).isEqualTo(200);
        Jar pcBefore = pc.copy();

        Res out = sendWithCsrf("POST", "/api/auth/logout", null, pc);
        assertThat(out.status()).isEqualTo(204);
        assertThat(out.setCookie("SESSION").orElseThrow()).contains("Max-Age=0");
        assertThat(send("GET", "/api/auth/me", null, pcBefore).status()).isEqualTo(401);
        assertThat(send("GET", "/api/auth/me", null, phone).status()).isEqualTo(200);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM spring_session WHERE principal_name = ?", Integer.class, id))
                .isEqualTo(1);
    }

    @Test
    void verifierOnlyPathsRejectUsers() throws Exception {
        Jar jar = signedUpAndLoggedIn(newLoginId());
        Res res = sendWithCsrf("POST", "/api/exports/" + UUID.randomUUID() + "/lats-checks", "{}", jar);
        assertThat(res.status()).isEqualTo(403);
        assertThat(res.json().get("code").asString()).isEqualTo("FORBIDDEN");
        assertThat(send("GET", "/api/exports?format=SHD", null, jar).status()).isEqualTo(403);
    }
}
