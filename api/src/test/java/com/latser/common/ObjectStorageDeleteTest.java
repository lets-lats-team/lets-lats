package com.latser.common;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.io.ByteArrayInputStream;
import java.net.URI;
import java.util.List;
import java.util.concurrent.ForkJoinPool;
import java.util.function.Consumer;
import java.util.stream.IntStream;

import com.latser.TestcontainersConfiguration;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.wait.strategy.Wait;

import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.core.ResponseInputStream;
import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.model.DeleteObjectsRequest;
import software.amazon.awssdk.services.s3.model.DeleteObjectsResponse;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Request;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Response;
import software.amazon.awssdk.services.s3.model.S3Error;
import software.amazon.awssdk.services.s3.model.S3Object;
import software.amazon.awssdk.services.s3.paginators.ListObjectsV2Iterable;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;

/** A16의 S3 삭제. 로컬 Compose와 같은 MinIO 이미지에 실제로 올리고 지운다. 부분 실패만 가짜 S3Client로 본다. */
class ObjectStorageDeleteTest {

    static final String BUCKET = TestcontainersConfiguration.BUCKET;

    @SuppressWarnings("resource")
    static final GenericContainer<?> MINIO = new GenericContainer<>(TestcontainersConfiguration.MINIO_IMAGE)
            .withCommand("server", "/data")
            .withEnv("MINIO_ROOT_USER", TestcontainersConfiguration.MINIO_USER)
            .withEnv("MINIO_ROOT_PASSWORD", TestcontainersConfiguration.MINIO_KEY)
            .withExposedPorts(9000)
            .waitingFor(Wait.forHttp("/minio/health/ready").forPort(9000));

    static ObjectStorage storage;
    static S3Client s3;

    @BeforeAll
    static void start() {
        MINIO.start();
        String endpoint = "http://" + MINIO.getHost() + ":" + MINIO.getMappedPort(9000);
        storage = new ObjectStorage(BUCKET, "us-east-1", endpoint, endpoint, "test-access", "test-secret-key");
        s3 = S3Client.builder().region(Region.US_EAST_1).forcePathStyle(true).endpointOverride(URI.create(endpoint))
                .credentialsProvider(StaticCredentialsProvider.create(AwsBasicCredentials.create("test-access", "test-secret-key")))
                .build();
        s3.createBucket(b -> b.bucket(BUCKET));
    }

    @AfterAll
    static void stop() {
        storage.close();
        s3.close();
        MINIO.stop();
    }

    @Test
    void deletesEveryObjectUnderPrefixesAcrossPagesAndBatches() {
        // 목록 한 쪽(1000개)과 DeleteObjects 한 번(1000개)을 모두 넘긴다
        List<String> many = IntStream.range(0, 1001).mapToObj(i -> "projects/p1/uploads/f%04d.dxf".formatted(i)).toList();
        ForkJoinPool pool = new ForkJoinPool(16);
        pool.submit(() -> many.parallelStream().forEach(ObjectStorageDeleteTest::put)).join();
        pool.shutdown();
        List.of("analyses/a1/background.json", "exports/e1.shd", "exports/e1/lats-checks/s.png",
                "projects/p2/uploads/keep.dxf", "projects/p10/uploads/keep.dxf", "backups/latser-x.dump",
                "exports/e10.shd").forEach(ObjectStorageDeleteTest::put);

        storage.deletePrefixes(List.of("projects/p1/", "analyses/a1/", "exports/e1"));

        assertThat(keys("projects/p1/")).isEmpty();
        assertThat(keys("analyses/")).isEmpty();
        // exports/e1 접두어는 exports/e10.shd도 덮는다. 실제 ID는 같은 길이의 UUID라 겹치지 않는다
        assertThat(keys("exports/")).isEmpty();
        assertThat(keys("")).containsExactlyInAnyOrder("projects/p2/uploads/keep.dxf", "projects/p10/uploads/keep.dxf", "backups/latser-x.dump");
    }

    @Test
    void emptyPrefixIsFine() {
        storage.deletePrefixes(List.of("projects/none/"));
    }

    @Test
    void blankPrefixIsRefused() {
        assertThatThrownBy(() -> storage.deletePrefixes(List.of(""))).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    @SuppressWarnings("unchecked")
    void partialFailureThrows() {
        S3Client fake = mock(S3Client.class);
        ListObjectsV2Iterable pages = new ListObjectsV2Iterable(fake, ListObjectsV2Request.builder().bucket(BUCKET).prefix("projects/p/").build());
        when(fake.listObjectsV2Paginator(any(Consumer.class))).thenReturn(pages);
        when(fake.listObjectsV2(any(ListObjectsV2Request.class))).thenReturn(ListObjectsV2Response.builder()
                .contents(S3Object.builder().key("projects/p/a").build(), S3Object.builder().key("projects/p/b").build()).build());
        when(fake.deleteObjects(any(Consumer.class))).thenReturn(DeleteObjectsResponse.builder()
                .errors(S3Error.builder().key("projects/p/b").code("AccessDenied").build()).build());
        ObjectStorage withFake = new ObjectStorage(mock(S3Presigner.class), fake, BUCKET);

        assertThatThrownBy(() -> withFake.deletePrefixes(List.of("projects/p/")))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("projects/p/b");
    }

    @Test
    @SuppressWarnings("unchecked")
    void nothingListedMeansNoDeleteCall() {
        S3Client fake = mock(S3Client.class);
        ListObjectsV2Iterable pages = new ListObjectsV2Iterable(fake, ListObjectsV2Request.builder().bucket(BUCKET).prefix("projects/p/").build());
        when(fake.listObjectsV2Paginator(any(Consumer.class))).thenReturn(pages);
        when(fake.listObjectsV2(any(ListObjectsV2Request.class))).thenReturn(ListObjectsV2Response.builder().build());
        new ObjectStorage(mock(S3Presigner.class), fake, BUCKET).deletePrefixes(List.of("projects/p/"));
        verify(fake, never()).deleteObjects(any(DeleteObjectsRequest.class));
        verify(fake, never()).deleteObjects(any(Consumer.class));
    }

    @Test
    void readIfSmallReadsUnderLimitAndRefusesOverLimit() {
        s3.putObject(b -> b.bucket(BUCKET).key("read/small"), RequestBody.fromString("12345"));
        assertThat(storage.readIfSmall("read/small", 5)).hasValueSatisfying(data -> assertThat(data).hasSize(5));
        assertThatThrownBy(() -> storage.readIfSmall("read/small", 4)).isInstanceOf(IllegalStateException.class);
        assertThat(storage.readIfSmall("read/none", 5)).isEmpty();
        assertThatThrownBy(() -> storage.readIfSmall("read/small", 0)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> storage.readIfSmall("read/small", Integer.MAX_VALUE)).isInstanceOf(IllegalArgumentException.class);
        s3.deleteObject(b -> b.bucket(BUCKET).key("read/small"));       // 다른 시험이 버킷 전체 목록을 본다
    }

    @Test
    @SuppressWarnings("unchecked")
    void readIfSmallDoesNotTrustSizeCheckAndStopsAtLimit() {
        S3Client fake = mock(S3Client.class);
        byte[] big = new byte[10_000];
        when(fake.getObject(any(Consumer.class))).thenReturn(new ResponseInputStream<>(GetObjectResponse.builder().build(), new ByteArrayInputStream(big)));
        var withFake = new ObjectStorage(mock(S3Presigner.class), fake, BUCKET);
        assertThatThrownBy(() -> withFake.readIfSmall("k", 100)).isInstanceOf(IllegalStateException.class);
        verify(fake, never()).headObject(any(Consumer.class));
    }

    private static void put(String key) {
        s3.putObject(b -> b.bucket(BUCKET).key(key), RequestBody.fromString("x"));
    }

    private static List<String> keys(String prefix) {
        return s3.listObjectsV2Paginator(b -> b.bucket(BUCKET).prefix(prefix)).contents().stream().map(S3Object::key).toList();
    }
}
