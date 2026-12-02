package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import com.latser.common.Skeleton;
import org.springframework.boot.webmvc.test.autoconfigure.MockMvcBuilderCustomizer;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.context.annotation.Bean;
import org.springframework.test.context.DynamicPropertyRegistrar;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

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
