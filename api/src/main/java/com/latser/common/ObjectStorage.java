package com.latser.common;

import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;

import jakarta.annotation.PreDestroy;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider;
import software.amazon.awssdk.auth.credentials.DefaultCredentialsProvider;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import software.amazon.awssdk.services.s3.presigner.model.GetObjectPresignRequest;
import software.amazon.awssdk.services.s3.presigner.model.PutObjectPresignRequest;

/**
 * 브라우저가 S3(로컬은 MinIO)에 직접 올리고 받는 서명 주소를 만든다. API는 S3에 접속하지 않는다.
 * 로컬은 S3_PUBLIC_ENDPOINT(브라우저 기준 주소)와 고정 키, AWS는 주소를 비우고 EC2 역할 자격 증명을 쓴다.
 */
@Component
public class ObjectStorage {

    static final Duration TTL = Duration.ofMinutes(15);

    private final S3Presigner presigner;
    private final String bucket;

    ObjectStorage(@Value("${s3.bucket}") String bucket,
                  @Value("${s3.region}") String region,
                  @Value("${s3.public-endpoint:}") String publicEndpoint,
                  @Value("${s3.access-key:}") String accessKey,
                  @Value("${s3.secret-key:}") String secretKey) {
        this.bucket = bucket;
        AwsCredentialsProvider credentials = accessKey.isBlank()
                ? DefaultCredentialsProvider.builder().build()
                : StaticCredentialsProvider.create(AwsBasicCredentials.create(accessKey, secretKey));
        S3Presigner.Builder builder = S3Presigner.builder()
                .region(Region.of(region))
                .credentialsProvider(credentials)
                // MinIO 주소에 버킷 하위 도메인을 붙이면 찾지 못한다
                .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(!publicEndpoint.isBlank()).build());
        if (!publicEndpoint.isBlank()) {
            builder.endpointOverride(URI.create(publicEndpoint));
        }
        this.presigner = builder.build();
    }

    public record SignedUrl(String url, Instant expiresAt) {
    }

    /** 서명에 Content-Type을 넣으므로 클라이언트는 같은 값을 헤더로 보내야 한다 */
    public SignedUrl presignPut(String key, String contentType) {
        var put = PutObjectRequest.builder().bucket(bucket).key(key).contentType(contentType).build();
        var signed = presigner.presignPutObject(
                PutObjectPresignRequest.builder().signatureDuration(TTL).putObjectRequest(put).build());
        return new SignedUrl(signed.url().toString(), signed.expiration());
    }

    /** 받은 파일이 화면에 열리지 않고 저장되도록 attachment와 RFC 5987 파일 이름을 서명에 넣는다 */
    public SignedUrl presignGet(String key, String fileName) {
        // URLEncoder는 공백을 +로 바꾸고 *는 그대로 둔다. RFC 5987 값에서는 둘 다 퍼센트 인코딩이어야 한다
        String encoded = URLEncoder.encode(fileName, StandardCharsets.UTF_8).replace("+", "%20").replace("*", "%2A");
        var get = GetObjectRequest.builder().bucket(bucket).key(key)
                .responseContentDisposition("attachment; filename*=UTF-8''" + encoded).build();
        var signed = presigner.presignGetObject(
                GetObjectPresignRequest.builder().signatureDuration(TTL).getObjectRequest(get).build());
        return new SignedUrl(signed.url().toString(), signed.expiration());
    }

    @PreDestroy
    void close() {
        presigner.close();
    }
}
