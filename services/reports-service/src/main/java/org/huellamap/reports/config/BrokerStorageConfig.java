package org.huellamap.reports.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.infrastructure.BrokerObjectStorage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.net.URI;
import java.nio.file.Path;

@Configuration
@ConditionalOnProperty(name = "huellamap.storage.provider", havingValue = "broker")
public class BrokerStorageConfig {
    @Bean
    ObjectStorage brokerObjectStorage(
            @Value("${REPORTS_STORAGE_BROKER_ORIGIN}") URI origin,
            @Value("${REPORTS_STORAGE_BROKER_SIGNING_HOST}") String signingHost,
            @Value("${REPORTS_STORAGE_BROKER_IDENTITY}") Path identity,
            @Value("${REPORTS_STORAGE_BROKER_TRUST}") Path trust,
            @Value("${REPORTS_STORAGE_BROKER_STORE_PASSWORD}") String password,
            ObjectMapper json) {
        return new BrokerObjectStorage(origin, signingHost, identity, trust, password.toCharArray(), json);
    }
}
