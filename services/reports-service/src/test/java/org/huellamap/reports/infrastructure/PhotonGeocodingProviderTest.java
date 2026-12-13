package org.huellamap.reports.infrastructure;

import org.huellamap.reports.api.GeocodingSuggestion;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Optional;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.startsWith;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class PhotonGeocodingProviderTest {
    private static final String RESPONSE = """
            {
              "type": "FeatureCollection",
              "features": [
                {
                  "type": "Feature",
                  "geometry": {"type": "Point", "coordinates": [-78.512345, -0.220123]},
                  "properties": {
                    "name": "Avenida Amazonas",
                    "street": "Avenida Amazonas",
                    "housenumber": "123",
                    "postcode": "170102",
                    "city": "Quito",
                    "district": "Centro",
                    "state": "Pichincha",
                    "country": "Ecuador",
                    "type": "street",
                    "osm_value": "residential"
                  }
                }
              ]
            }
            """;

    @Test
    void searchesWithEcuadorBiasAndParsesPhotonSuggestions() {
        RestClient.Builder builder = RestClient.builder().baseUrl("https://photon.example");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        PhotonGeocodingProvider provider = new PhotonGeocodingProvider(
                builder.build(), "", "HuellaMap/Test");

        server.expect(requestTo(startsWith("https://photon.example/api?")))
                .andExpect(header("User-Agent", "HuellaMap/Test"))
                .andExpect(request -> {
                    String query = request.getURI().getQuery();
                    assertTrue(query.contains("q=") && query.contains("Amazonas"));
                    assertFalse(query.contains("lang="));
                    assertTrue(query.contains("lat=-1.8312"));
                    assertTrue(query.contains("lon=-78.1834"));
                    assertTrue(query.contains("limit=5"));
                })
                .andRespond(withSuccess(RESPONSE, MediaType.APPLICATION_JSON));

        List<GeocodingSuggestion> suggestions = provider.search("Av. Amazonas", 5);

        assertEquals(1, suggestions.size());
        GeocodingSuggestion suggestion = suggestions.getFirst();
        assertEquals(-0.220123, suggestion.latitude(), 0.0000001);
        assertEquals(-78.512345, suggestion.longitude(), 0.0000001);
        assertTrue(suggestion.label().contains("Quito"));
        assertTrue(suggestion.label().contains("Ecuador"));
        assertEquals("street", suggestion.type());
        server.verify();
    }

    @Test
    void reverseGeocodesTheClosestAddress() {
        RestClient.Builder builder = RestClient.builder().baseUrl("https://photon.example");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        PhotonGeocodingProvider provider = new PhotonGeocodingProvider(
                builder.build(), "", "HuellaMap/Test");

        server.expect(requestTo(startsWith("https://photon.example/reverse?")))
                .andExpect(request -> {
                    String query = request.getURI().getQuery();
                    assertTrue(query.contains("lat=-0.220123"));
                    assertTrue(query.contains("lon=-78.512345"));
                })
                .andRespond(withSuccess(RESPONSE, MediaType.APPLICATION_JSON));

        Optional<GeocodingSuggestion> suggestion = provider.reverse(-0.220123, -78.512345);

        assertTrue(suggestion.isPresent());
        assertTrue(suggestion.get().label().contains("Quito"));
        server.verify();
    }

    @Test
    void mapsProviderFailuresToServiceUnavailable() {
        RestClient.Builder builder = RestClient.builder().baseUrl("https://photon.example");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        PhotonGeocodingProvider provider = new PhotonGeocodingProvider(
                builder.build(), "", "HuellaMap/Test");

        server.expect(requestTo(containsString("/api?"))).andRespond(withServerError());

        ResponseStatusException failure = assertThrows(ResponseStatusException.class,
                () -> provider.search("Quito", 5));
        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, failure.getStatusCode());
    }
}
