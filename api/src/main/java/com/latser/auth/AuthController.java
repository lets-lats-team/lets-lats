package com.latser.auth;

import com.latser.common.ApiException;
import com.latser.common.ErrorResponses;
import com.latser.common.InvalidRequestException;
import io.swagger.v3.oas.annotations.Operation;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.http.HttpSession;
import jakarta.validation.Valid;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.core.context.SecurityContextHolderStrategy;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.security.web.csrf.CsrfTokenRepository;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;

import static com.latser.common.ErrorCode.LOGIN_FAILED;
import static com.latser.common.ErrorCode.LOGIN_ID_TAKEN;
import static com.latser.common.ErrorCode.SIGNUP_CODE_INVALID;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
@RequestMapping("/api/auth")
class AuthController {

    private static final Pattern LOGIN_ID = Pattern.compile("[a-z0-9._-]{4,32}");
    private static final int MIN_SIGNUP_CODE_LENGTH = 16;
    private static final int BCRYPT_MAX_BYTES = 72;

    private final UserRepository users;
    private final PasswordEncoder encoder;
    private final SecurityContextRepository contexts;
    private final CsrfTokenRepository csrf;
    private final SecurityContextHolderStrategy holder = SecurityContextHolder.getContextHolderStrategy();
    /** null이면 가입을 받지 않는다 */
    private final byte[] signupCode;
    /** 없는 아이디도 같은 시간이 걸리게 비교할 해시 */
    private final String dummyHash;

    AuthController(UserRepository users, PasswordEncoder encoder, SecurityContextRepository contexts,
                   CsrfTokenRepository csrf, @Value("${latser.auth.signup-code}") String signupCode) {
        this.users = users;
        this.encoder = encoder;
        this.contexts = contexts;
        this.csrf = csrf;
        this.signupCode = codePoints(signupCode) >= MIN_SIGNUP_CODE_LENGTH ? signupCode.getBytes(StandardCharsets.UTF_8) : null;
        this.dummyHash = encoder.encode(UUID.randomUUID().toString());
    }

    @Operation(summary = "A12 가입", description = "가입 코드는 아이디 중복보다 먼저 확인한다. 가입한 계정은 USER이고 자동으로 로그인하지 않는다.")
    @PostMapping(value = "/signup", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    @ErrorResponses({VALIDATION_FAILED, SIGNUP_CODE_INVALID, LOGIN_ID_TAKEN})
    SignupResult signup(@Valid @RequestBody SignupRequest request) {
        String loginId = normalize(request.loginId());
        if (!LOGIN_ID.matcher(loginId).matches()) {
            throw new InvalidRequestException("loginId", "영문 소문자, 숫자, ., _, -로 4~32자여야 합니다.");
        }
        String password = request.password();
        if (codePoints(password) < 10 || utf8Length(password) > BCRYPT_MAX_BYTES) {
            throw new InvalidRequestException("password", "10자 이상, UTF-8 72바이트 이하여야 합니다.");
        }
        String displayName = request.displayName().strip();
        int nameLength = codePoints(displayName);
        // PostgreSQL text는 NUL 문자를 받지 않는다. 다른 제어 문자도 화면 이름에 쓸 일이 없다
        if (nameLength < 1 || nameLength > 40 || displayName.chars().anyMatch(Character::isISOControl)) {
            throw new InvalidRequestException("displayName", "1~40자여야 합니다.");
        }
        if (!signupCodeMatches(request.signupCode())) {
            throw new ApiException(SIGNUP_CODE_INVALID);
        }
        UUID id = users.insertIfAbsent(loginId, encoder.encode(password), displayName)
                .orElseThrow(() -> new ApiException(LOGIN_ID_TAKEN));
        return new SignupResult(id);
    }

    @Operation(summary = "A13 로그인", description = "성공하면 기존 세션을 버리고 새 세션 쿠키와 새 XSRF-TOKEN 쿠키를 준다. "
            + "없는 아이디와 틀린 비밀번호는 같은 401이다.")
    @PostMapping(value = "/login", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ErrorResponses({VALIDATION_FAILED, LOGIN_FAILED})
    CurrentUser login(@Valid @RequestBody LoginRequest body, HttpServletRequest request, HttpServletResponse response) {
        String loginId = normalize(body.loginId());
        // 형식에 맞지 않는 아이디는 있을 수 없으므로 DB를 찾지 않는다(NUL 문자는 DB 오류가 된다)
        var row = LOGIN_ID.matcher(loginId).matches() ? users.findByLoginId(loginId) : Optional.<UserRepository.Row>empty();
        String hash = row.map(UserRepository.Row::passwordHash).orElse(null);
        boolean matches = passwordMatches(body.password(), hash == null ? dummyHash : hash);
        if (!matches || hash == null) {
            throw new ApiException(LOGIN_FAILED);
        }
        UserRepository.Row user = row.get();
        LoginUser login = new LoginUser(user.id(), user.loginId(), user.displayName(), user.role());

        // 세션 고정을 막는다. 로그인 전 세션의 속성은 하나도 이어 쓰지 않는다
        HttpSession old = request.getSession(false);
        if (old != null) {
            old.invalidate();
        }
        request.getSession(true);
        SecurityContext context = holder.createEmptyContext();
        context.setAuthentication(login.authentication());
        holder.setContext(context);
        contexts.saveContext(context, request, response);
        // 로그인 전 CSRF 토큰을 이어 쓰지 않는다
        csrf.saveToken(csrf.generateToken(request), request, response);
        return login.view();
    }

    @Operation(summary = "A14 로그아웃", description = "현재 세션만 지우고 세션 쿠키를 지운다. 다른 기기의 세션은 남는다.")
    @PostMapping("/logout")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @ErrorResponses({UNAUTHENTICATED})
    void logout(HttpServletRequest request) {
        HttpSession session = request.getSession(false);
        if (session != null) {
            session.invalidate();
        }
        holder.clearContext();
    }

    @Operation(summary = "A15 내 정보", description = "XSRF-TOKEN 쿠키가 없으면 새로 준다. 앱을 다시 열면 이 쿠키가 없으므로 처음에 부른다.")
    @GetMapping("/me")
    @ErrorResponses({UNAUTHENTICATED})
    CurrentUser me(@AuthenticationPrincipal LoginUser user, HttpServletRequest request, HttpServletResponse response) {
        if (csrf.loadToken(request) == null) {
            csrf.saveToken(csrf.generateToken(request), request, response);
        }
        return user.view();
    }

    private static String normalize(String loginId) {
        return loginId.strip().toLowerCase(Locale.ROOT);
    }

    private static int codePoints(String text) {
        return text.codePointCount(0, text.length());
    }

    private static int utf8Length(String text) {
        return text.getBytes(StandardCharsets.UTF_8).length;
    }

    /** bcrypt는 72바이트를 넘는 입력을 받지 않는다. 그런 입력도 같은 시간을 쓰고 틀린 것으로 본다. */
    private boolean passwordMatches(String password, String hash) {
        if (utf8Length(password) > BCRYPT_MAX_BYTES) {
            encoder.matches("over-limit", hash);   // 빈 문자열은 비교 없이 바로 false라 시간이 달라진다
            return false;
        }
        return encoder.matches(password, hash);
    }

    private boolean signupCodeMatches(String given) {
        if (signupCode == null || given == null) {
            return false;
        }
        return MessageDigest.isEqual(signupCode, given.getBytes(StandardCharsets.UTF_8));
    }
}
