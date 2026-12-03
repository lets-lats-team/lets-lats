package com.latser.common;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;

import org.junit.jupiter.api.Test;

class ObjectStorageTest {

    final ObjectStorage storage = new ObjectStorage("latser-test", "us-east-1", "http://localhost:9000", "http://localhost:9000", "k", "s");

    @Test
    void downloadNameIsPercentEncodedForRfc5987() {
        String url = storage.presignGet("exports/x.shd", "계통 A*B_v0.shd").url();
        String query = url.substring(url.indexOf('?') + 1);
        String disposition = URLDecoder.decode(
                query.replaceAll(".*response-content-disposition=([^&]*).*", "$1"), StandardCharsets.UTF_8);
        // 한글, 공백, 별표 모두 퍼센트 인코딩이고 RFC 5987의 attr-char 밖 문자가 남지 않는다
        assertThat(disposition).isEqualTo("attachment; filename*=UTF-8''%EA%B3%84%ED%86%B5%20A%2AB_v0.shd");
    }

    @Test
    void localEndpointUsesPathStyleAndSignsLength() {
        assertThat(storage.presignPut("projects/p/uploads/u.dwg", "application/octet-stream", 2048).url())
                .startsWith("http://localhost:9000/latser-test/projects/p/uploads/u.dwg?")
                .contains("X-Amz-SignedHeaders=content-length%3Bcontent-type%3Bhost")
                .doesNotContainIgnoringCase("checksum");
    }
}
