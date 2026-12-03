package com.latser.common;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.function.Consumer;

import org.junit.jupiter.api.Test;

import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.model.HeadObjectResponse;
import software.amazon.awssdk.services.s3.model.S3Exception;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;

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

    // 50 MiB를 넘는 객체는 실제로 올리지 않고 HeadObject 응답만 꾸민다
    @Test
    void sizeOverLimitOrUnknownIsBadObjectKey() {
        assertThatThrownBy(() -> withHead(HeadObjectResponse.builder().contentLength(101L).build()).requireUploaded("k", 100))
                .isInstanceOf(InvalidRequestException.class).extracting("field").isEqualTo("objectKey");
        assertThatThrownBy(() -> withHead(HeadObjectResponse.builder().build()).requireUploaded("k", 100))
                .isInstanceOf(InvalidRequestException.class).extracting("field").isEqualTo("objectKey");
        assertThat(withHead(HeadObjectResponse.builder().contentLength(100L).build()).requireUploaded("k", 100)).isEqualTo(100);
    }

    @Test
    @SuppressWarnings("unchecked")
    void missingIs400ButDeniedIsThrown() {
        S3Client fake = mock(S3Client.class);
        ObjectStorage withFake = new ObjectStorage(mock(S3Presigner.class), fake, "b");
        // HeadObject 404는 본문이 없어 NoSuchKeyException이 아닌 S3Exception으로 올 수 있다
        when(fake.headObject(any(Consumer.class))).thenThrow(S3Exception.builder().statusCode(404).build());
        assertThatThrownBy(() -> withFake.requireUploaded("k", 100))
                .isInstanceOf(InvalidRequestException.class).extracting("field").isEqualTo("objectKey");

        S3Exception denied = (S3Exception) S3Exception.builder().statusCode(403).build();
        when(fake.headObject(any(Consumer.class))).thenThrow(denied);
        assertThatThrownBy(() -> withFake.requireUploaded("k", 100)).isSameAs(denied);
    }

    @SuppressWarnings("unchecked")
    private static ObjectStorage withHead(HeadObjectResponse response) {
        S3Client fake = mock(S3Client.class);
        when(fake.headObject(any(Consumer.class))).thenReturn(response);
        return new ObjectStorage(mock(S3Presigner.class), fake, "b");
    }
}
