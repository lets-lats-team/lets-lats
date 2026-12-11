package com.latser.common;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Optional;

import jakarta.annotation.PreDestroy;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider;
import software.amazon.awssdk.auth.credentials.DefaultCredentialsProvider;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.ObjectIdentifier;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.model.S3Exception;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import software.amazon.awssdk.services.s3.presigner.model.GetObjectPresignRequest;
import software.amazon.awssdk.services.s3.presigner.model.PutObjectPresignRequest;

/**
 * 브라우저가 S3(로컬은 MinIO)에 직접 올리고 받는 서명 주소를 만든다. API가 S3에 직접 접속하는 것은 업로드를 확인할 때(A02)와 프로젝트를 지울 때(A16)다.
 * 로컬은 S3_PUBLIC_ENDPOINT(브라우저 기준 주소), S3_ENDPOINT(컨테이너 안 주소)와 고정 키, AWS는 주소를 비우고 EC2 역할 자격 증명을 쓴다.
 */
@Component
public class ObjectStorage {

    static final Duration TTL = Duration.ofMinutes(15);

    /** DeleteObjects 한 번에 지울 수 있는 최대 개수 */
    static final int DELETE_BATCH = 1000;

    private final S3Presigner presigner;
    private final S3Client s3;
    private final String bucket;

    @Autowired
    ObjectStorage(@Value("${s3.bucket}") String bucket,
                  @Value("${s3.region}") String region,
                  @Value("${s3.public-endpoint:}") String publicEndpoint,
                  @Value("${s3.endpoint:}") String endpoint,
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
        var client = S3Client.builder()
                .region(Region.of(region))
                .credentialsProvider(credentials)
                .forcePathStyle(!endpoint.isBlank())
                // 삭제는 DB 잠금을 쥔 채 부르므로 오래 매달리지 않는다
                .overrideConfiguration(o -> o.apiCallTimeout(Duration.ofSeconds(30)).apiCallAttemptTimeout(Duration.ofSeconds(10)));
        if (!endpoint.isBlank()) {
            client.endpointOverride(URI.create(endpoint));
        }
        this.s3 = client.build();
    }

    /** 시험에서 가짜 S3Client를 넣는다 */
    ObjectStorage(S3Presigner presigner, S3Client s3, String bucket) {
        this.presigner = presigner;
        this.s3 = s3;
        this.bucket = bucket;
    }

    public record SignedUrl(String url, Instant expiresAt) {
    }

    /** 서명에 Content-Type과 Content-Length를 넣으므로 클라이언트는 같은 형식과 같은 크기로만 올릴 수 있다 */
    public SignedUrl presignPut(String key, String contentType, long contentLength) {
        var put = PutObjectRequest.builder().bucket(bucket).key(key).contentType(contentType).contentLength(contentLength).build();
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

    /**
     * 올라온 객체의 크기를 돌려준다. 없거나 비었거나 maxBytes를 넘으면 400(objectKey)이다.
     * 없는 키는 예외 종류가 SDK와 저장소마다 달라 상태 코드 404로 판정한다. 권한(403)이나 시간 초과는 설정 문제라 그대로 던진다
     */
    public long requireUploaded(String key, long maxBytes) {
        Long size;
        try {
            size = s3.headObject(b -> b.bucket(bucket).key(key)).contentLength();
        } catch (S3Exception e) {
            if (e.statusCode() == 404) {
                throw new InvalidRequestException("objectKey", "업로드한 파일이 없습니다. A02A로 받은 주소에 파일을 올린 뒤 등록해 주세요.");
            }
            throw e;
        }
        if (size == null || size <= 0) {
            throw new InvalidRequestException("objectKey", "업로드한 파일이 비어 있습니다.");
        }
        if (size > maxBytes) {
            throw new InvalidRequestException("objectKey", "업로드한 파일이 %d바이트를 넘습니다.".formatted(maxBytes));
        }
        return size;
    }

    /**
     * 서버가 만든 작은 객체를 읽는다. 없으면 빈 값이다(404 판정은 requireUploaded와 같다).
     * 크기 확인과 읽기 사이에 객체가 바뀔 수 있어 확인 요청을 믿지 않고 읽는 양에 직접 한도를 둔다.
     * maxBytes를 넘으면 더 읽지 않고 예외를 던진다. 권한(403)이나 시간 초과도 그대로 던진다
     */
    public Optional<byte[]> readIfSmall(String key, long maxBytes) {
        if (maxBytes <= 0 || maxBytes >= Integer.MAX_VALUE) {
            throw new IllegalArgumentException("maxBytes는 1 이상 %d 미만이어야 합니다.".formatted(Integer.MAX_VALUE));
        }
        try (var in = s3.getObject(b -> b.bucket(bucket).key(key))) {
            byte[] data = in.readNBytes((int) maxBytes + 1);
            if (data.length > maxBytes) {
                in.abort();
                throw new IllegalStateException("S3 객체가 %d바이트를 넘음(%s)".formatted(maxBytes, key));
            }
            return Optional.of(data);
        } catch (S3Exception e) {
            if (e.statusCode() == 404) {
                return Optional.empty();
            }
            throw e;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    /**
     * 접두어마다 목록을 끝까지 읽고 1000개씩 지운다. 하나라도 지우지 못하면 예외를 던진다(호출한 쪽이 DB를 되돌린다).
     * 접두어가 비어 있으면 버킷 전체가 대상이 되므로 막는다.
     */
    public void deletePrefixes(Collection<String> prefixes) {
        List<ObjectIdentifier> keys = new ArrayList<>();
        for (String prefix : prefixes) {
            if (prefix == null || prefix.isBlank()) {
                throw new IllegalArgumentException("빈 접두어로는 지우지 않는다");
            }
            s3.listObjectsV2Paginator(b -> b.bucket(bucket).prefix(prefix)).contents()
                    .forEach(o -> keys.add(ObjectIdentifier.builder().key(o.key()).build()));
        }
        for (int from = 0; from < keys.size(); from += DELETE_BATCH) {
            List<ObjectIdentifier> batch = keys.subList(from, Math.min(from + DELETE_BATCH, keys.size()));
            var response = s3.deleteObjects(b -> b.bucket(bucket).delete(d -> d.objects(batch).quiet(true)));
            if (response.hasErrors() && !response.errors().isEmpty()) {
                var first = response.errors().getFirst();
                throw new IllegalStateException("S3 삭제 실패 %d건(첫 키 %s, %s)".formatted(response.errors().size(), first.key(), first.code()));
            }
        }
    }

    @PreDestroy
    void close() {
        presigner.close();
        s3.close();
    }
}
