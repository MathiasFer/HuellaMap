package org.huellamap.organizations.adapter.out.http;

import org.huellamap.organizations.config.OrganizationProperties;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.io.UncheckedIOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.URI;
import java.net.UnknownHostException;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class HttpWebhookTargetTest {
    @ParameterizedTest
    @ValueSource(strings = {"127.0.0.1", "0.0.0.0", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
            "198.18.0.1", "224.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fd00:ec2::254", "::ffff:10.0.0.1",
            "64:ff9b::a00:1", "2002:a00:1::", "2001::1"})
    void refusesInternalAddresses(String address) throws Exception {
        assertThat(HttpWebhookTarget.isPublic(InetAddress.getByName(address))).isFalse();
    }

    @ParameterizedTest
    @ValueSource(strings = {"8.8.8.8", "100.128.0.1", "172.32.0.1", "2606:4700::1111"})
    void acceptsPublicAddresses(String address) throws Exception {
        assertThat(HttpWebhookTarget.isPublic(InetAddress.getByName(address))).isTrue();
    }

    /** The check belongs to the connection, so it also covers names and literal addresses. */
    @ParameterizedTest
    @ValueSource(strings = {"localhost", "127.0.0.1", "[::1]"})
    void neverConnectsToTheLocalNetwork(String host) throws Exception {
        try (ServerSocket server = new ServerSocket(0); var target = new HttpWebhookTarget(properties())) {
            server.setSoTimeout(300);
            URI url = URI.create("http://" + host + ":" + server.getLocalPort() + "/");
            assertThatThrownBy(() -> target.post(url, UUID.randomUUID(), "batch.finished", "t=1,v1=0", "{}"))
                    .isInstanceOf(UncheckedIOException.class).hasRootCauseInstanceOf(UnknownHostException.class);
            assertThatThrownBy(server::accept).isInstanceOf(java.net.SocketTimeoutException.class);
        }
    }

    private static OrganizationProperties properties() {
        return new OrganizationProperties(null, null, null, null, null, null, null,
                new OrganizationProperties.Webhooks("", false), null, null, null);
    }

    @Test
    void theMasterKeyIsNotPrinted() {
        assertThat(new OrganizationProperties.Webhooks("hidden", false).toString()).doesNotContain("hidden");
    }
}
