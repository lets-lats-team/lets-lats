package com.latser.auth;

import com.latser.common.ApiExceptionHandler;
import com.latser.common.ErrorCode;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.http.ProblemDetail;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.security.web.csrf.CookieCsrfTokenRepository;
import org.springframework.security.web.csrf.CsrfException;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.security.web.csrf.CsrfTokenRepository;
import org.springframework.security.web.csrf.CsrfTokenRequestAttributeHandler;
import org.springframework.security.web.servlet.util.matcher.PathPatternRequestMatcher;
import org.springframework.security.web.util.matcher.RequestMatcher;
import org.springframework.session.web.http.CookieSerializer;
import org.springframework.session.web.http.DefaultCookieSerializer;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Predicate;
import java.util.regex.Pattern;

/** 세션 쿠키 인증(기능 명세 F-09). 로그인은 AuthController가 하고 여기서는 규칙과 쿠키만 정한다. */
@Configuration
class SecurityConfig {

    static final int SESSION_DAYS = 14;
    private static final Predicate<String> SESSION_ID =
            Pattern.compile("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}").asMatchPredicate();

    @Bean
    PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder(10);
    }

    @Bean
    SecurityContextRepository securityContextRepository() {
        return new HttpSessionSecurityContextRepository();
    }

    /** 화면이 쿠키 값을 읽어 X-XSRF-TOKEN 헤더로 보내야 하므로 HttpOnly를 끈다. Secure는 요청이 HTTPS일 때 붙는다. */
    @Bean
    CsrfTokenRepository csrfTokenRepository() {
        CookieCsrfTokenRepository repository = CookieCsrfTokenRepository.withHttpOnlyFalse();
        repository.setCookiePath("/");
        repository.setCookieCustomizer(cookie -> cookie.sameSite("Lax"));
        return repository;
    }

    /** 이 빈을 두면 server.servlet.session.cookie.* 설정이 쓰이지 않으므로 속성을 모두 적는다. Secure는 요청 기준이다. */
    @Bean
    CookieSerializer cookieSerializer() {
        DefaultCookieSerializer serializer = new DefaultCookieSerializer() {
            /** 세션 ID는 서버가 만든 UUID다. 다른 모양(NUL 같은 제어 문자 포함)은 DB 조회 전에 없는 세션으로 본다 */
            @Override
            public List<String> readCookieValues(HttpServletRequest request) {
                return super.readCookieValues(request).stream().filter(SESSION_ID).toList();
            }
        };
        serializer.setCookieName("SESSION");
        serializer.setCookiePath("/");
        serializer.setUseHttpOnlyCookie(true);
        serializer.setSameSite("Lax");
        // 쿠키에 만료가 없으면 웹뷰가 앱을 닫을 때 지운다
        serializer.setCookieMaxAge((int) Duration.ofDays(SESSION_DAYS).toSeconds());
        return serializer;
    }

    @Bean
    SecurityFilterChain api(HttpSecurity http, SecurityContextRepository contexts, CsrfTokenRepository csrf,
                            JsonMapper json) throws Exception {
        RequestMatcher signup = PathPatternRequestMatcher.withDefaults().matcher(HttpMethod.POST, "/api/auth/signup");
        RequestMatcher login = PathPatternRequestMatcher.withDefaults().matcher(HttpMethod.POST, "/api/auth/login");
        http.securityContext(c -> c.securityContextRepository(contexts))
                // 로그인 전 두 요청은 JSON만 받고 CORS를 열지 않아 다른 사이트가 대신 보낼 수 없다
                .csrf(c -> c.csrfTokenRepository(csrf)
                        .csrfTokenRequestHandler(new HeaderOnlyCsrfHandler())
                        .ignoringRequestMatchers(signup, login))
                .authorizeHttpRequests(a -> a
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        .requestMatchers(signup, login).permitAll()
                        .requestMatchers("/v3/api-docs/**", "/swagger-ui/**", "/swagger-ui.html").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/exports").hasRole(Role.VERIFIER.name())
                        .requestMatchers(HttpMethod.POST, "/api/exports/*/lats-checks", "/api/exports/*/lats-checks/uploads")
                        .hasRole(Role.VERIFIER.name())
                        .anyRequest().authenticated())
                .exceptionHandling(e -> e
                        .authenticationEntryPoint((req, res, ex) -> writeProblem(json, req, res, ErrorCode.UNAUTHENTICATED))
                        .accessDeniedHandler((req, res, ex) -> writeProblem(json, req, res, deniedCode(ex))))
                .formLogin(AbstractHttpConfigurer::disable)
                .httpBasic(AbstractHttpConfigurer::disable)
                .logout(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable);
        return http.build();
    }

    /** 기본 처리기는 요청 파라미터(_csrf)의 토큰도 받는다. 기능 명세 F-09대로 X-XSRF-TOKEN 헤더만 받는다. */
    static final class HeaderOnlyCsrfHandler extends CsrfTokenRequestAttributeHandler {
        @Override
        public String resolveCsrfTokenValue(HttpServletRequest request, CsrfToken token) {
            return request.getHeader(token.getHeaderName());
        }
    }

    /** CSRF 검사는 인가보다 먼저 돈다. 로그인하지 않은 요청의 CSRF 실패는 401로 답한다. */
    private static ErrorCode deniedCode(AccessDeniedException e) {
        if (!(e instanceof CsrfException)) {
            return ErrorCode.FORBIDDEN;
        }
        Authentication auth = SecurityContextHolder.getContextHolderStrategy().getContext().getAuthentication();
        boolean loggedIn = auth != null && auth.isAuthenticated() && !(auth instanceof AnonymousAuthenticationToken);
        return loggedIn ? ErrorCode.CSRF_TOKEN_INVALID : ErrorCode.UNAUTHENTICATED;
    }

    private static void writeProblem(JsonMapper json, HttpServletRequest request, HttpServletResponse response,
                                     ErrorCode code) throws IOException {
        ProblemDetail p = ApiExceptionHandler.problem(code, request);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("type", String.valueOf(p.getType()));
        body.put("title", p.getTitle());
        body.put("status", p.getStatus());
        body.put("detail", p.getDetail());
        body.put("instance", String.valueOf(p.getInstance()));
        body.put("code", code.name());
        response.setStatus(code.status().value());
        response.setContentType("application/problem+json");
        response.setCharacterEncoding("UTF-8");
        response.getWriter().write(json.writeValueAsString(body));
    }
}
