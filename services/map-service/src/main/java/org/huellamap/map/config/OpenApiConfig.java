package org.huellamap.map.config;

import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class OpenApiConfig {
    @Bean
    OpenAPI mapOpenApi() {
        return new OpenAPI().info(new Info().title("HuellaMap Map Service").version("v1")
                .description("Geographic exploration of the published reports that are active now. Locations are "
                        + "approximate. For text search use the Search Service; for statistics, Analytics."));
    }
}
