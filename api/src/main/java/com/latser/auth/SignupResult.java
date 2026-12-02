package com.latser.auth;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

@Schema(description = "A12 가입 결과. 자동으로 로그인하지 않는다")
public record SignupResult(@Schema(example = Examples.USER_ID) UUID userId) {
}
