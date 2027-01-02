FROM maven:3.9.9-eclipse-temurin-21-alpine AS build
WORKDIR /workspace
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B -DskipTests package

# Opt in for RDS artifacts. The reviewed digest pins the AWS region's trust bundle.
ARG RDS_CA_SHA256=""
ARG RDS_CA_REGION="us-east-1"
RUN mkdir -p /workspace/rds && if [ -n "$RDS_CA_SHA256" ]; then \
      wget -q "https://truststore.pki.rds.amazonaws.com/$RDS_CA_REGION/$RDS_CA_REGION-bundle.pem" -O /workspace/rds/bundle.pem && \
      echo "$RDS_CA_SHA256  /workspace/rds/bundle.pem" | sha256sum -c -; \
    fi

FROM eclipse-temurin:21.0.13.1_2-jre-alpine
RUN addgroup -S app && adduser -S -G app -u 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /workspace/target/organization-service.jar /app/organization-service.jar
COPY --from=build --chown=app:app /workspace/rds/ /app/rds/
USER app
EXPOSE 8080
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=60 -XX:InitialRAMPercentage=25"
# Health is probed by the orchestrator (/actuator/health/readiness), not by the image.
ENTRYPOINT ["java", "-jar", "/app/organization-service.jar"]
