# API 이미지. 빌드 단계에서 bootJar를 만들고 실행 단계에는 JRE와 jar만 둔다
FROM eclipse-temurin:25-jdk-noble@sha256:92587adbac1fd834b99eec8f7730ea84cd31e950f298655c43097f156a5583ca AS build
WORKDIR /src
# 의존성 층을 먼저 받아 두면 소스만 바뀌었을 때 다시 받지 않는다
# Windows에서 커밋한 gradlew는 Git 모드가 644라 Linux 체크아웃에서 실행 권한이 없다
COPY --chmod=755 gradlew ./
COPY settings.gradle build.gradle ./
COPY gradle gradle
RUN ./gradlew --no-daemon --console=plain dependencies > /dev/null
COPY src src
# build.gradle의 ../catalog. 저장소 루트에 있어 이름 붙인 빌드 컨텍스트로 받는다
COPY --from=catalog . /catalog
RUN ./gradlew --no-daemon --console=plain bootJar

FROM eclipse-temurin:25-jre-noble@sha256:e7c82c0971967388515e64f063e4dd5a162c5250991ba514a3f33d2146037185
WORKDIR /app
COPY --from=build /src/build/libs/latser-0.0.1-SNAPSHOT.jar app.jar
EXPOSE 8080
# JRE 이미지에 curl이 없어 bash로 포트 연결만 본다
HEALTHCHECK --interval=5s --timeout=3s --retries=30 CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8080"]
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
