package org.huellamap.analytics.adapter.in.web;

import jakarta.validation.ConstraintViolationException;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.QuarantineEntryClosedException;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.QuarantineEntryNotFoundException;
import org.huellamap.analytics.application.port.out.EventLogReader;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.InvalidIndicatorQueryException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

/** RFC 7807 problem details with Spanish, user-facing messages and no internal details. */
@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(InvalidIndicatorQueryException.class)
    ProblemDetail invalidQuery(InvalidIndicatorQueryException exception) {
        return problem(HttpStatus.BAD_REQUEST, "Consulta no válida", translate(exception.reason()));
    }

    @ExceptionHandler({MethodArgumentTypeMismatchException.class, MissingServletRequestParameterException.class})
    ProblemDetail invalidParameter(Exception exception) {
        String name = exception instanceof MethodArgumentTypeMismatchException mismatch ? mismatch.getName()
                : ((MissingServletRequestParameterException) exception).getParameterName();
        return problem(HttpStatus.BAD_REQUEST, "Parámetro no válido",
                "Revisa el parámetro '" + name + "': falta o su valor no es admitido.");
    }

    @ExceptionHandler({HandlerMethodValidationException.class, ConstraintViolationException.class,
            MethodArgumentNotValidException.class, HttpMessageNotReadableException.class})
    ProblemDetail invalidRequest(Exception exception) {
        return problem(HttpStatus.BAD_REQUEST, "Solicitud no válida", "Revisa los parámetros y el cuerpo de la solicitud.");
    }

    @ExceptionHandler(QuarantineEntryNotFoundException.class)
    ProblemDetail notFound(QuarantineEntryNotFoundException exception) {
        return problem(HttpStatus.NOT_FOUND, "No encontrado", "La entrada de cuarentena no existe.");
    }

    @ExceptionHandler(QuarantineEntryClosedException.class)
    ProblemDetail closed(QuarantineEntryClosedException exception) {
        return problem(HttpStatus.CONFLICT, "Entrada cerrada", "La entrada de cuarentena ya fue resuelta.");
    }

    @ExceptionHandler(EventLogReader.LogUnavailableException.class)
    ProblemDetail logUnavailable(EventLogReader.LogUnavailableException exception) {
        LOGGER.warn("Kafka unavailable for a quarantine repair: {}", exception.getMessage());
        return problem(HttpStatus.SERVICE_UNAVAILABLE, "Servicio no disponible",
                "No se pudo leer el evento desde Kafka. Intenta de nuevo más tarde; la entrada sigue abierta.");
    }

    @ExceptionHandler(DataAccessException.class)
    ProblemDetail unavailable(DataAccessException exception) {
        LOGGER.warn("Analytics database unavailable: {}", exception.getClass().getSimpleName());
        return problem(HttpStatus.SERVICE_UNAVAILABLE, "Servicio no disponible",
                "Los indicadores no están disponibles en este momento. Intenta de nuevo más tarde.");
    }

    private static ProblemDetail problem(HttpStatus status, String title, String detail) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(status, detail);
        problem.setTitle(title);
        return problem;
    }

    /** Domain messages are English; the API speaks Spanish. */
    private static String translate(InvalidIndicatorQueryException.Reason reason) {
        return switch (reason) {
            case RANGE_ORDER -> "La fecha 'from' no puede ser posterior a 'to'.";
            case WHOLE_MONTHS -> "Las fechas deben cubrir meses completos: 'from' el primer día de un mes y 'to' el "
                    + "último día de un mes.";
            case INVALID_FILTER -> "Los filtros type, species y locality admiten un solo valor, no vacío y válido.";
            case RANGE_TOO_LONG -> "El rango de fechas admite hasta " + IndicatorQuery.MAX_RANGE_DAYS + " días.";
            case GRANULARITY_TOO_FINE -> "El rango es demasiado largo para esa granularidad; usa WEEK o MONTH.";
            case LOCALITY_TOO_LONG -> "La localidad admite hasta 100 caracteres.";
        };
    }
}
