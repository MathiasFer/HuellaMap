package org.huellamap.organizations.adapter.in.web;

import org.huellamap.organizations.application.Quotas;
import org.huellamap.organizations.domain.Refusal;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.transaction.TransactionException;
import org.springframework.validation.BindException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.multipart.support.MissingServletRequestPartException;
import software.amazon.awssdk.core.exception.SdkException;

@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(ApiExceptionHandler.class);
    private final Quotas quotas;

    public ApiExceptionHandler(Quotas quotas) {
        this.quotas = quotas;
    }

    @ExceptionHandler(Refusal.class)
    ResponseEntity<ProblemDetail> refused(Refusal refusal) {
        var response = ResponseEntity.status(refusal.code().status());
        if (refusal.code() == Refusal.Code.QUOTA_EXCEEDED) {
            response.header(HttpHeaders.RETRY_AFTER, Long.toString(quotas.reset().toSeconds() + 1));
        }
        return response.body(problem(HttpStatus.valueOf(refusal.code().status()), refusal.code().name(), refusal.code().detail()));
    }

    @ExceptionHandler(BindException.class)
    ProblemDetail invalid(BindException exception) {
        String field = exception.getFieldError() == null ? "" : " '" + exception.getFieldError().getField() + "'";
        return problem(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "Revisa el campo" + field + ": falta o su valor no es admitido.");
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, HandlerMethodValidationException.class,
            MethodArgumentTypeMismatchException.class, MissingServletRequestPartException.class})
    ProblemDetail unreadable(Exception exception) {
        return problem(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "La petición no es válida.");
    }

    @ExceptionHandler(MaxUploadSizeExceededException.class)
    ProblemDetail tooLarge(MaxUploadSizeExceededException exception) {
        return problem(HttpStatus.PAYLOAD_TOO_LARGE, "FILE_TOO_LARGE", "El archivo supera los 2 MB.");
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class, SdkException.class})
    ProblemDetail unavailable(RuntimeException exception) {
        LOGGER.warn("Storage unavailable: {}", exception.getClass().getSimpleName());
        return problem(HttpStatus.SERVICE_UNAVAILABLE, "UNAVAILABLE", "El servicio no está disponible. Intenta más tarde.");
    }

    private static ProblemDetail problem(HttpStatus status, String code, String detail) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(status, detail);
        problem.setProperty("code", code);
        return problem;
    }
}
