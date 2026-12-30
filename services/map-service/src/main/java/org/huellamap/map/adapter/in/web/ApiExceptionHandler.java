package org.huellamap.map.adapter.in.web;

import org.huellamap.map.domain.GridArea;
import org.huellamap.map.domain.InvalidMapQueryException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.transaction.TransactionException;
import org.springframework.validation.BindException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(InvalidMapQueryException.class)
    ProblemDetail invalidQuery(InvalidMapQueryException exception) {
        return problem(HttpStatus.BAD_REQUEST, exception.reason().name(), "Consulta no válida",
                switch (exception.reason()) {
                    case BOUNDS -> "El área debe tener límites válidos: west < east y south < north, en grados.";
                    case ZOOM -> "El zoom debe estar entre " + GridArea.MIN_ZOOM + " y " + GridArea.MAX_ZOOM + ".";
                    case AREA_TOO_LARGE -> "El área es demasiado grande para ese zoom. Acerca el mapa o reduce el zoom.";
                    case DATE_ORDER -> "La fecha 'publishedFrom' no puede ser posterior a 'publishedTo'.";
                    case SOURCE_UNAVAILABLE -> "El filtro por origen todavía no está disponible.";
                });
    }

    @ExceptionHandler(BindException.class)
    ProblemDetail invalidParameter(BindException exception) {
        String field = exception.getFieldError() == null ? "" : " '" + exception.getFieldError().getField() + "'";
        return problem(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "Parámetro no válido",
                "Revisa el parámetro" + field + ": falta o su valor no es admitido.");
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    ProblemDetail unavailable(RuntimeException exception) {
        LOGGER.warn("Map database unavailable: {}", exception.getClass().getSimpleName());
        return problem(HttpStatus.SERVICE_UNAVAILABLE, "MAP_UNAVAILABLE", "Servicio no disponible",
                "El mapa no está disponible en este momento. Intenta de nuevo más tarde.");
    }

    private static ProblemDetail problem(HttpStatus status, String code, String title, String detail) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(status, detail);
        problem.setTitle(title);
        problem.setProperty("code", code);
        return problem;
    }
}
