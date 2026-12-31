package org.huellamap.organizations.domain;

public enum OrganizationStatus {
    PENDING, APPROVED, REJECTED, SUSPENDED;

    /** Decisions of an administrator. A rejection is final; the applicant can send another application. */
    public boolean canBecome(OrganizationStatus next) {
        return switch (this) {
            case PENDING -> next == APPROVED || next == REJECTED;
            case APPROVED -> next == SUSPENDED;
            case SUSPENDED -> next == APPROVED;
            case REJECTED -> false;
        };
    }
}
