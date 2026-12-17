package com.latser.auth;

import com.latser.common.ApiException;
import com.latser.common.ErrorCode;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

import static org.assertj.core.api.Assertions.assertThatThrownBy;

/** 서버의 가입 코드가 비었거나 16자 미만이면 어떤 코드로도 가입할 수 없다. 저장소에는 닿지 않는다. */
class SignupClosedTest {

    @ParameterizedTest
    // 이모지 8개는 UTF-16으로 16칸이지만 8글자라 닫혀야 한다
    @ValueSource(strings = {"", "short-code-15ch", "\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00\uD83D\uDE00"})
    void signupIsClosed(String configured) {
        AuthController controller = new AuthController(null, new BCryptPasswordEncoder(4), null, null, configured);
        SignupRequest request = new SignupRequest(configured, "sample.design", "example-password-only", "설계 담당");
        assertThatThrownBy(() -> controller.signup(request))
                .isInstanceOfSatisfying(ApiException.class, e -> org.assertj.core.api.Assertions.assertThat(e.code())
                        .isEqualTo(ErrorCode.SIGNUP_CODE_INVALID));
    }
}
