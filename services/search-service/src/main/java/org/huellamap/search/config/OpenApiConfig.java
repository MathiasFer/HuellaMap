package org.huellamap.search.config;

import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.info.License;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class OpenApiConfig {

    @Bean
    OpenAPI searchOpenApi() {
        return new OpenAPI().info(new Info()
                .title("HuellaMap Search Service")
                .version("v1")
                .description("Public search over published HuellaMap reports. Results come from an eventually "
                        + "consistent Elasticsearch projection of Reports events, usually seconds behind Reports.")
                .license(new License().name("Proprietary")));
    }
}
