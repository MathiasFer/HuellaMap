package org.huellamap.organizations.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore.Item;
import org.huellamap.organizations.config.OrganizationProperties;
import org.huellamap.organizations.domain.Caller;
import org.huellamap.organizations.domain.Organization;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.transaction.support.TransactionTemplate;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/**
 * One signed message when a batch or an export finishes. The secret of each organization is derived from a master
 * key and never stored. A retry repeats the identifier, so the receiver can ignore what it already has.
 */
public class WebhookService {
    private static final Logger LOGGER = LoggerFactory.getLogger(WebhookService.class);
    private final Access access;
    private final OrganizationStore organizations;
    private final JobStore jobs;
    private final WorkStore work;
    private final Ports.WebhookTarget target;
    private final TransactionTemplate transaction;
    private final OrganizationProperties properties;
    private final ObjectMapper json;
    private final byte[] masterKey;

    public WebhookService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work,
                          Ports.WebhookTarget target, TransactionTemplate transaction,
                          OrganizationProperties properties, ObjectMapper json) {
        this.access = access;
        this.organizations = organizations;
        this.jobs = jobs;
        this.work = work;
        this.target = target;
        this.transaction = transaction;
        this.properties = properties;
        this.json = json;
        String key = properties.webhooks().masterKey();
        this.masterKey = key == null || key.isBlank() ? null : Base64.getDecoder().decode(key);
        if (masterKey != null && masterKey.length < 32) {
            throw new IllegalArgumentException("WEBHOOK_MASTER_KEY needs at least 32 bytes.");
        }
    }

    /** Returns the secret. It is shown only here, and saving the address again changes it. */
    public String configure(UUID organization, String url, Caller caller) {
        access.operatingOwner(organization, caller);
        if (masterKey == null) {
            throw new Refusal(Code.WEBHOOKS_UNAVAILABLE);
        }
        requireValid(url);
        return secret(organization, organizations.setWebhook(organization, url));
    }

    public void remove(UUID organization, Caller caller) {
        access.owner(organization, caller);
        organizations.setWebhook(organization, null);
    }

    private void requireValid(String url) {
        boolean open = properties.webhooks().allowPrivateTargets();
        try {
            URI uri = new URI(url);
            boolean valid = uri.getHost() != null && uri.getUserInfo() == null && uri.getFragment() == null
                    && ("https".equals(uri.getScheme()) && (uri.getPort() == -1 || uri.getPort() == 443) || open);
            if (valid) {
                return;
            }
        } catch (URISyntaxException exception) {
            // Refused below.
        }
        throw new Refusal(Code.WEBHOOK_URL);
    }

    /** Inside the transaction that finishes the work: one message for each finished batch or export. */
    void enqueue(UUID organizationId, String event, Map<String, Object> summary) {
        Organization organization = organizations.find(organizationId).orElseThrow();
        if (masterKey == null || organization.webhookUrl() == null || organization.status() != OrganizationStatus.APPROVED) {
            return;
        }
        UUID id = UUID.randomUUID();
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("id", id);
        body.put("event", event);
        body.put("occurredAt", Instant.now().toString());
        body.put("organizationId", organizationId);
        body.put("data", summary);
        try {
            jobs.insertDelivery(id, organizationId, event, json.writeValueAsString(body));
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException(exception);
        }
        work.add(WorkStore.Kind.WEBHOOK, organizationId, id);
    }

    public void process(Item item) {
        JobStore.Delivery delivery = jobs.delivery(item.targetId()).orElse(null);
        Organization organization = organizations.find(item.organizationId()).orElseThrow();
        if (delivery == null || masterKey == null || organization.webhookUrl() == null
                || organization.status() != OrganizationStatus.APPROVED) {
            finish(item, "CANCELLED");
            return;
        }
        boolean delivered = false;
        try {
            String signature = sign(secret(organization.id(), organization.webhookSecretVersion()),
                    Instant.now().getEpochSecond(), delivery.body());
            delivered = target.post(URI.create(organization.webhookUrl()), delivery.id(), delivery.event(), signature,
                    delivery.body());
        } catch (RuntimeException exception) {
            LOGGER.warn("Webhook {} not delivered ({})", delivery.id(), exception.getClass().getSimpleName());
        }
        if (delivered) {
            finish(item, "DELIVERED");
        } else if (work.failed(item, properties.work().firstRetry()) >= properties.work().maxFailures()) {
            finish(item, "FAILED");
        }
    }

    private void finish(Item item, String status) {
        transaction.executeWithoutResult(ignored -> {
            if (work.finish(item)) {
                jobs.deliveryStatus(item.targetId(), status);
            }
        });
    }

    private String secret(UUID organization, int version) {
        return "whsec_" + Base64.getUrlEncoder().withoutPadding()
                .encodeToString(hmac(masterKey, "webhook/" + organization + "/" + version));
    }

    /** "t" is part of what is signed, so that an old message cannot be sent again as new. */
    static String sign(String secret, long seconds, String body) {
        return "t=" + seconds + ",v1="
                + HexFormat.of().formatHex(hmac(secret.getBytes(StandardCharsets.UTF_8), seconds + "." + body));
    }

    private static byte[] hmac(byte[] key, String text) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(text.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException exception) {
            throw new IllegalStateException(exception);
        }
    }
}
