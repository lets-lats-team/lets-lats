package com.latser.verification;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

public record LatsCheckCreated(@Schema(example = Examples.LATS_CHECK_ID) UUID latsCheckId) {
}
