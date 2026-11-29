package com.latser.document;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

public record DocumentCreated(@Schema(example = Examples.DOCUMENT_ID) UUID documentId) {
}
