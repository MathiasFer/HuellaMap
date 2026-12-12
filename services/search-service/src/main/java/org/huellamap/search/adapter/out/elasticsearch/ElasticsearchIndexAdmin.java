package org.huellamap.search.adapter.out.elasticsearch;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.elasticsearch._types.ElasticsearchException;
import co.elastic.clients.elasticsearch.indices.update_aliases.Action;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.out.IndexAdministration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/**
 * Physical index generations and the read alias. Which generation receives writes is decided by
 * the generation registry in PostgreSQL, not by an alias, so writers never act on a cached or
 * half-switched alias.
 */
public class ElasticsearchIndexAdmin implements IndexAdministration {
    static final String DEFINITION = "/elasticsearch/reports-index.json";
    private static final Logger LOGGER = LoggerFactory.getLogger(ElasticsearchIndexAdmin.class);

    private final ElasticsearchClient client;
    private final String readAlias;

    public ElasticsearchIndexAdmin(ElasticsearchClient client, String readAlias) {
        this.client = client;
        this.readAlias = readAlias;
    }

    @Override
    public void createGeneration(ProjectionTarget target) {
        try {
            if (client.indices().exists(e -> e.index(target.indexName())).value()) {
                return;
            }
            try (InputStream definition = ElasticsearchIndexAdmin.class.getResourceAsStream(DEFINITION)) {
                if (definition == null) {
                    throw new IllegalStateException("Missing index definition " + DEFINITION);
                }
                client.indices().create(create -> create.index(target.indexName()).withJson(definition));
            }
            LOGGER.info("Created search index generation {}.", target.indexName());
        } catch (ElasticsearchException exception) {
            if (!"resource_already_exists_exception".equals(exception.error().type())) {
                throw exception;
            }
        } catch (IOException exception) {
            throw new UncheckedIOException("Could not create index " + target.indexName(), exception);
        }
    }

    @Override
    public void pointReadAliasTo(ProjectionTarget target) {
        try {
            Set<String> current = indicesFor(readAlias);
            if (current.equals(Set.of(target.indexName()))) {
                return;
            }
            List<Action> actions = new ArrayList<>();
            for (String index : current) {
                if (!index.equals(target.indexName())) {
                    actions.add(Action.of(a -> a.remove(remove -> remove.index(index).alias(readAlias))));
                }
            }
            actions.add(Action.of(a -> a.add(add -> add.index(target.indexName()).alias(readAlias))));
            if (!client.indices().updateAliases(update -> update.actions(actions)).acknowledged()
                    || !readTarget().equals(Optional.of(target))) {
                throw new IllegalStateException("Search read alias switch was not confirmed.");
            }
            LOGGER.info("Read alias {} now points to {}.", readAlias, target.indexName());
        } catch (IOException exception) {
            throw new UncheckedIOException("Could not move the read alias.", exception);
        }
    }

    @Override
    public Optional<ProjectionTarget> readTarget() {
        Set<String> indices = indicesFor(readAlias);
        if (indices.size() > 1) {
            throw new IllegalStateException("The read alias points to " + indices.size() + " indices.");
        }
        return indices.stream().findFirst().map(ProjectionTarget::new);
    }

    public Set<String> indicesFor(String alias) {
        try {
            if (!client.indices().existsAlias(e -> e.name(alias)).value()) {
                return Set.of();
            }
            return Set.copyOf(client.indices().getAlias(get -> get.name(alias)).result().keySet());
        } catch (IOException exception) {
            throw new UncheckedIOException("Could not read alias " + alias, exception);
        }
    }
}
