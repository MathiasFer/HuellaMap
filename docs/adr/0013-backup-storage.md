# ADR 0013: Where the backups are stored

## Decision

Each backup has two forms: snapshots inside AWS for a fast reconstruction, and files encrypted with gpg (AES-256) before they leave the computer. The files are kept in the local folder and in a separate S3 bucket, outside Terraform. The owner keeps the passphrase.

## Context

QA is destroyed after each session, and an Academy account can close. Snapshots are fast but are lost with the account. A key of AWS KMS would be lost with it too.

## Consequences

- A teardown starts only after the encrypted dumps were restored in a local container and every row was compared.
- **Without the passphrase the files are useless.** It must not be stored with them.
- The three newest copies are kept. A person deletes older ones, together with their snapshots.
- Data outside AWS is not covered. Supabase needs its own backup.

Procedure: [backup and recovery](../account-replacement.md).
