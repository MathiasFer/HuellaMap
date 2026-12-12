FROM maven:3.9.9-eclipse-temurin-21-alpine AS build
WORKDIR /workspace
COPY pom.xml .
COPY src ./src
RUN mvn -B -DskipTests package

FROM eclipse-temurin:21.0.8_9-jre-alpine
RUN addgroup -S app && adduser -S -G app -u 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /workspace/target/search-service.jar /app/search-service.jar
USER app
EXPOSE 8080
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=60 -XX:InitialRAMPercentage=25"
# The same image runs the API/consumer (default) and the one-off rebuild job
# (SPRING_PROFILES_ACTIVE=<env>,rebuild); health is probed by the orchestrator, not here.
ENTRYPOINT ["java", "-jar", "/app/search-service.jar"]
