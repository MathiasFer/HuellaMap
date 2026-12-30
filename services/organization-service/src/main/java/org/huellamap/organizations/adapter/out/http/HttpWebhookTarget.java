package org.huellamap.organizations.adapter.out.http;

import org.apache.hc.client5.http.DnsResolver;
import org.apache.hc.client5.http.SystemDefaultDnsResolver;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.io.SocketConfig;
import org.apache.hc.core5.http.io.entity.StringEntity;
import org.apache.hc.core5.util.Timeout;
import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.config.OrganizationProperties;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.URI;
import java.net.UnknownHostException;
import java.util.UUID;

/**
 * The address is chosen by a user, so this client cannot reach the private network: it checks the same IP to which
 * it connects, does not follow redirects, and does not read the answer.
 */
@Component
public class HttpWebhookTarget implements Ports.WebhookTarget, AutoCloseable {
    private final CloseableHttpClient http;

    public HttpWebhookTarget(OrganizationProperties properties) {
        DnsResolver resolver = properties.webhooks().allowPrivateTargets() ? SystemDefaultDnsResolver.INSTANCE : new PublicOnly();
        Timeout limit = Timeout.ofSeconds(5);
        http = org.apache.hc.client5.http.impl.classic.HttpClients.custom()
                .setConnectionManager(PoolingHttpClientConnectionManagerBuilder.create().setDnsResolver(resolver)
                        .setDefaultConnectionConfig(ConnectionConfig.custom().setConnectTimeout(limit).setSocketTimeout(limit).build())
                        .setDefaultSocketConfig(SocketConfig.custom().setSoTimeout(limit).build()).build())
                .setDefaultRequestConfig(RequestConfig.custom().setResponseTimeout(limit).build())
                .setUserAgent("HuellaMap-Webhooks/1").disableRedirectHandling().disableAutomaticRetries()
                .disableCookieManagement().disableAuthCaching().disableContentCompression().build();
    }

    @Override
    public boolean post(URI url, UUID deliveryId, String event, String signature, String body) {
        HttpPost request = new HttpPost(url);
        request.setHeader("X-HuellaMap-Delivery", deliveryId.toString());
        request.setHeader("X-HuellaMap-Event", event);
        request.setHeader("X-HuellaMap-Signature", signature);
        request.setEntity(new StringEntity(body, ContentType.APPLICATION_JSON));
        try (var response = http.executeOpen(null, request, null)) {
            boolean accepted = response.getCode() / 100 == 2;
            // The answer is not read, so its connection is not reused.
            request.abort();
            return accepted;
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    @Override
    public void close() throws IOException {
        http.close();
    }

    static final class PublicOnly implements DnsResolver {
        @Override
        public InetAddress[] resolve(String host) throws UnknownHostException {
            InetAddress[] addresses = SystemDefaultDnsResolver.INSTANCE.resolve(host);
            for (InetAddress address : addresses) {
                if (!isPublic(address)) {
                    throw new UnknownHostException("Not a public address");
                }
            }
            return addresses;
        }

        @Override
        public String resolveCanonicalHostname(String host) {
            return host;
        }
    }

    static boolean isPublic(InetAddress address) {
        if (address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isSiteLocalAddress() || address.isMulticastAddress()) {
            return false;
        }
        byte[] bytes = address.getAddress();
        int first = bytes[0] & 0xff;
        int second = bytes[1] & 0xff;
        if (address instanceof Inet6Address) {
            // Only global unicast (2000::/3), without the ranges that carry an IPv4 address inside (Teredo, 6to4).
            return (first & 0xe0) == 0x20 && !(first == 0x20 && second == 0x02)
                    && !(first == 0x20 && second == 0x01 && bytes[2] == 0 && bytes[3] == 0);
        }
        int third = bytes[2] & 0xff;
        return first != 0 && first < 224 && !(first == 100 && (second & 0xc0) == 64)
                && !(first == 192 && second == 0 && (third == 0 || third == 2)) && !(first == 198 && (second & 0xfe) == 18)
                && !(first == 198 && second == 51 && third == 100) && !(first == 203 && second == 0 && third == 113);
    }
}
