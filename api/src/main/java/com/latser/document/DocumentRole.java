package com.latser.document;

import com.latser.common.UnsupportedFileTypeException;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.Locale;
import java.util.Map;

@Schema(description = "문서 역할. DRAWING 도면, BOQ 공내역서, SPEC 시방서, NOTICE 공고문과 현장설명서", enumAsRef = true, example = "DRAWING")
public enum DocumentRole {
    DRAWING("dwg", "dxf"),
    BOQ("xlsx", "pdf"),
    SPEC("pdf", "hwp", "hwpx"),
    NOTICE("pdf", "hwp", "hwpx");

    /** 서명 PUT의 Content-Type. 요청의 contentType은 브라우저마다 달라 쓰지 않는다 */
    private static final Map<String, String> CONTENT_TYPES = Map.of(
            "pdf", "application/pdf",
            "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");

    private final List<String> extensions;

    DocumentRole(String... extensions) {
        this.extensions = List.of(extensions);
    }

    /** A02A, A02가 같이 쓴다. 확장자는 대소문자를 가리지 않는다. */
    void requireAccepted(String fileName) {
        if (!extensions.contains(extension(fileName))) {
            throw new UnsupportedFileTypeException(extensions);
        }
    }

    /** 마지막 점 뒤를 소문자로. 점이 없으면 빈 문자열 */
    static String extension(String fileName) {
        int dot = fileName.lastIndexOf('.');
        return dot < 0 ? "" : fileName.substring(dot + 1).toLowerCase(Locale.ROOT);
    }

    static String contentType(String extension) {
        return CONTENT_TYPES.getOrDefault(extension, "application/octet-stream");
    }
}
