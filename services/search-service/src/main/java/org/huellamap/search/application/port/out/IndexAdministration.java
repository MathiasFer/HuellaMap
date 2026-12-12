package org.huellamap.search.application.port.out;

import org.huellamap.search.application.ProjectionTarget;

import java.util.Optional;

/** Physical index generations and the read alias that searches use. */
public interface IndexAdministration {

    /** Creates an empty generation with the current mapping unless it already exists. */
    void createGeneration(ProjectionTarget target);

    /** Atomically moves the read alias to {@code target}. Idempotent. */
    void pointReadAliasTo(ProjectionTarget target);

    /** The generation the read alias points to, if the alias exists. */
    Optional<ProjectionTarget> readTarget();
}
