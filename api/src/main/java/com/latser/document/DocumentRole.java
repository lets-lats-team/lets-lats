package com.latser.document;

import com.latser.common.UnsupportedFileTypeException;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.Locale;

@Schema(description = "문서 역할. DRAWING 도면, BOQ 공내역서, SPEC 시방서, NOTICE 공고문과 현장설명서", enumAsRef = true, example = "DRAWING")
public enum DocumentRole {
    DRAWING("dwg", "dxf"),
    BOQ("xlsx", "pdf"),
    SPEC("pdf", "hwp", "hwpx"),
    NOTICE("pdf", "hwp", "hwpx");

    private final List<String> extensions;

    DocumentRole(String... extensions) {
        this.extensions = List.of(extensions);
    }

    /** A02A, A02가 같이 쓴다. 확장자는 대소문자를 가리지 않는다. */
    void requireAccepted(String fileName) {
        int dot = fileName.lastIndexOf('.');
        String ext = dot < 0 ? "" : fileName.substring(dot + 1).toLowerCase(Locale.ROOT);
        if (!extensions.contains(ext)) {
            throw new UnsupportedFileTypeException(extensions);
        }
    }
}
