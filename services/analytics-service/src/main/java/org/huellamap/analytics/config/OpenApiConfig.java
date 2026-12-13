package org.huellamap.analytics.config;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.security.SecurityScheme;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class OpenApiConfig {

    @Bean
    OpenAPI analyticsOpenApi() {
        return new OpenAPI()
                .info(new Info()
                        .title("HuellaMap Analytics Service")
                        .version("v1")
                        .description("Descriptive indicators of the reports collected by HuellaMap, projected from "
                                + "Reports events. Figures describe collected reports only: they are not complete "
                                + "statistics on abandonment or lost pets and make no causal claims."))
                .components(new Components().addSecuritySchemes("bearer", new SecurityScheme()
                        .type(SecurityScheme.Type.HTTP).scheme("bearer").bearerFormat("JWT")));
    }
}
