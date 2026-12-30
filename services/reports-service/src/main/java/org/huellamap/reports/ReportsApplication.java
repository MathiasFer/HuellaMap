package org.huellamap.reports;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
@org.springframework.boot.context.properties.ConfigurationPropertiesScan
public class ReportsApplication {
    public static void main(String[] args) {
        if (ReportsMigration.requested()) {
            int status;
            try {
                status = ReportsMigration.run();
            } catch (RuntimeException error) {
                System.err.println("Reports migration failed: " + error.getMessage());
                status = 1;
            }
            System.exit(status);
        }
        SpringApplication.run(ReportsApplication.class, args);
    }
}
