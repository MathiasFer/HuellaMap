package org.huellamap.reports.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.net.http.HttpClient;
import java.time.Duration;

@Configuration
@EnableConfigurationProperties(ImageAnalysisPolicy.class)
public class GroqConfig {
    @Bean(destroyMethod = "shutdownNow")
    HttpClient groqHttpClient(@Value("${huellamap.ai.groq.connect-timeout}") Duration connectTimeout) {
        return HttpClient.newBuilder().connectTimeout(connectTimeout)
                .followRedirects(HttpClient.Redirect.NEVER).build();
    }
}
