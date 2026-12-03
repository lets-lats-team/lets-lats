package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import com.latser.common.Skeleton;
import org.springframework.boot.webmvc.test.autoconfigure.MockMvcBuilderCustomizer;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.context.annotation.Bean;
import org.springframework.test.context.DynamicPropertyRegistrar;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.wait.strategy.Wait;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;

import java.net.URI;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

/**
 * 시험용 PostgreSQL. 로컬 Compose(deploy/docker-compose.yml)와 같은 이미지 digest를 쓴다.
 * 같은 설정을 가져오는 시험은 스프링 문맥을 공유하므로 실행당 컨테이너가 하나만 뜬다.
 */
@TestConfiguration(proxyBeanMethods = false)
public class TestcontainersConfiguration {

    static final DockerImageName POSTGRES = DockerImageName
            .parse("postgres:17.12@sha256:87c8b42f423b45d5247e6aa8fdb2e7762fec164c68a50fe3eb07e7bfcaf4dbcf")
            .asCompatibleSubstituteFor("postgres");

    @Bean
    @ServiceConnection
    PostgreSQLContainer postgres() {
        return new PostgreSQLContainer(POSTGRES);
    }

    /** 로컬 Compose와 같은 MinIO 이미지 */
    public static final String MINIO_IMAGE =
            "cgr.dev/chainguard/minio@sha256:f6243be11aaaa2fe654d260558e2b3fcef50135e78a3abfd0db802b13444f059";
    public static final String BUCKET = "latser-test";
    /** 시험 컨테이너에만 쓰는 고정 값. 운영 키가 아니다 */
    public static final String MINIO_USER = "test-access";
    public static final String MINIO_KEY = "test-secret-key";

    /** A02가 HeadObject로 업로드를 확인하므로 시험도 실제 MinIO에 올린다. 버킷은 여기서 만든다 */
    @Bean
    GenericContainer<?> minio() {
        GenericContainer<?> minio = new GenericContainer<>(MINIO_IMAGE)
                .withCommand("server", "/data")
                .withEnv("MINIO_ROOT_USER", MINIO_USER)
                .withEnv("MINIO_ROOT_PASSWORD", MINIO_KEY)
                .withExposedPorts(9000)
                .waitingFor(Wait.forHttp("/minio/health/ready").forPort(9000));
        minio.start();
        try (S3Client s3 = s3Client(endpoint(minio))) {
            s3.createBucket(b -> b.bucket(BUCKET));
        }
        return minio;
    }

    @Bean
    DynamicPropertyRegistrar s3Properties(GenericContainer<?> minio) {
        String endpoint = endpoint(minio);
        return registry -> {
            registry.add("s3.bucket", () -> BUCKET);
            registry.add("s3.region", () -> "us-east-1");
            registry.add("s3.public-endpoint", () -> endpoint);
            registry.add("s3.endpoint", () -> endpoint);
            registry.add("s3.access-key", () -> MINIO_USER);
            registry.add("s3.secret-key", () -> MINIO_KEY);
        };
    }

    public static String endpoint(GenericContainer<?> minio) {
        return "http://" + minio.getHost() + ":" + minio.getMappedPort(9000);
    }

    /** 시험에서 서명 없이 객체를 직접 넣고 읽는다 */
    public static S3Client s3Client(String endpoint) {
        return S3Client.builder().region(Region.US_EAST_1).forcePathStyle(true).endpointOverride(URI.create(endpoint))
                .credentialsProvider(StaticCredentialsProvider.create(AwsBasicCredentials.create(MINIO_USER, MINIO_KEY)))
                .build();
    }

    /** V2가 넣은 시드 사용자. 비밀번호가 없어 A13으로는 로그인할 수 없고 시험에서만 세션을 꾸며 쓴다 */
    public static final LoginUser SEED_LOGIN = new LoginUser(Skeleton.SEED_USER, "seed-user", "", Role.USER);

    /**
     * MockMvc 요청은 기본으로 시드 사용자로 로그인하고 CSRF 토큰을 X-XSRF-TOKEN 헤더로 붙인다(서버는 헤더만 받는다). 다른 사용자, 검증 담당, 로그인하지 않은 요청은
     * 시험에서 요청마다 덮어쓴다. 쿠키와 세션 자체는 AuthTest가 실제 포트로 본다.
     */
    @Bean
    MockMvcBuilderCustomizer loggedInByDefault() {
        return builder -> builder.defaultRequest(get("/").with(authentication(SEED_LOGIN.authentication())).with(csrf().asHeader()));
    }
}
