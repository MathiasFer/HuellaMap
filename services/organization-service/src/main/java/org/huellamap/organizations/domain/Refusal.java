package org.huellamap.organizations.domain;

/** A request that is understood and not done. The code is part of the API. */
public class Refusal extends RuntimeException {
    private final Code code;

    public Refusal(Code code) {
        super(code.name(), null, false, false);
        this.code = code;
    }

    public Code code() {
        return code;
    }

    public enum Code {
        ROLE_REQUIRED(403, "Tu cuenta no tiene el rol de organización."),
        NOT_A_MEMBER(403, "No perteneces a esta organización."),
        OWNER_REQUIRED(403, "Solo un responsable de la organización puede hacerlo."),
        ORGANIZATION_NOT_APPROVED(403, "La organización no está aprobada."),
        NOT_FOUND(404, "No existe."),
        INVITATION_INVALID(404, "La invitación no existe, ya se usó o venció."),
        APPLICATION_PENDING(409, "Ya tienes una solicitud pendiente."),
        NAME_TAKEN(409, "Ya existe una organización con ese nombre."),
        NAME_LOCKED(409, "El nombre y el tipo solo se pueden cambiar antes de la aprobación."),
        DECISION_NOT_ALLOWED(409, "Esa decisión no es posible en el estado actual."),
        LAST_OWNER(409, "La organización necesita al menos un responsable."),
        TOO_MANY_INVITATIONS(409, "Hay demasiadas invitaciones pendientes."),
        BATCH_CONFLICT(409, "Ese identificador ya se usó con otro archivo."),
        DUPLICATE_FILE(409, "Este archivo ya se envió en otro lote."),
        EXPORT_NOT_READY(409, "La exportación todavía no está lista."),
        EXPORT_EXPIRED(410, "La exportación venció. Pide otra."),
        FILE_EMPTY(400, "El archivo no tiene reportes."),
        FILE_ENCODING(400, "El archivo debe estar en UTF-8."),
        FILE_FORMAT(400, "El archivo no es un CSV válido."),
        FILE_HEADER(400, "Las columnas no son las esperadas."),
        FILE_TOO_MANY_ROWS(400, "El archivo supera las 500 filas."),
        DATE_ORDER(400, "La fecha inicial no puede ser posterior a la final."),
        WEBHOOK_URL(400, "La dirección debe ser HTTPS, pública y sin credenciales."),
        QUOTA_EXCEEDED(429, "Se alcanzó el límite diario de la organización."),
        BATCHES_UNAVAILABLE(503, "La carga por lotes todavía no está disponible."),
        WEBHOOKS_UNAVAILABLE(503, "Los avisos no están disponibles.");

        private final int status;
        private final String detail;

        Code(int status, String detail) {
            this.status = status;
            this.detail = detail;
        }

        public int status() {
            return status;
        }

        public String detail() {
            return detail;
        }
    }
}
