package org.huellamap.organizations.adapter.out.http;

import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.config.OrganizationProperties;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.util.UriComponentsBuilder;

import java.util.List;
import java.util.Objects;

/** The public Search API, without a token. The description and the photos of its answer are not even read. */
@Component
public class HttpPublicReports implements Ports.PublicReports {
    private static final int SIZE = 50;
    private final RestClient http = HttpClients.rest();
    private final String url;

    public HttpPublicReports(OrganizationProperties properties) {
        this.url = properties.searchUrl();
    }

    @Override
    public Page newest(List<String> types, List<String> species, String locality, int page) {
        UriComponentsBuilder uri = UriComponentsBuilder.fromUriString(url + "/api/search/reports")
                .queryParam("sort", "NEWEST").queryParam("page", page).queryParam("size", SIZE);
        types.forEach(type -> uri.queryParam("type", type));
        species.forEach(one -> uri.queryParam("species", one));
        if (locality != null) {
            uri.queryParam("locality", "{locality}");
        }
        return Objects.requireNonNull(http.get()
                .uri(locality == null ? uri.encode().build().toUri() : uri.encode().buildAndExpand(locality).toUri())
                .retrieve().body(Page.class));
    }
}
