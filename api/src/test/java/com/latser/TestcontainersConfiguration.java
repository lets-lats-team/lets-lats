package com.latser;

import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.context.annotation.Bean;
import org.springframework.test.context.DynamicPropertyRegistrar;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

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

    /** 서명 주소만 만들고 S3에는 접속하지 않으므로 가짜 자격 증명으로 충분하다. */
    @Bean
    DynamicPropertyRegistrar s3Properties() {
        return registry -> {
            registry.add("s3.bucket", () -> "latser-test");
            registry.add("s3.region", () -> "us-east-1");
            registry.add("s3.public-endpoint", () -> "http://localhost:9000");
            registry.add("s3.access-key", () -> "test-access");
            registry.add("s3.secret-key", () -> "test-secret");
        };
    }
}
