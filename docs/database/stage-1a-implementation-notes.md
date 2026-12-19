# Stage 1a implementation notes

Where the migrations in `db/migrations/` implement the approved [physical spec v0.2](stage-1a-physical-spec-v0.2.md) in a way the spec did not spell out. Each item is stricter than, or equivalent to, the spec. None changes an approved decision.

| # | Spec | Implementation | Why |
|---|---|---|---|
| 1 | §2.1: `mdms_ingest` has INSERT on the three evidence tables | `mdms_ingest` has **no** table privileges. It calls `ingest.record_delivery(...)`, which takes the organization from the integration row and writes the delivery, raw messages and gateway receptions in one transaction. | The organization can't be supplied by the adapter, and a delivery can't be stored half-written. |
| 2 | §2.4: `observation.supersede_resolution` | Signature `(old_resolution, new_resolution jsonb) → new id`. It supersedes the derived observations, marks the old resolution and inserts the replacement in one transaction. `message_resolution.superseded_by` is a DEFERRABLE foreign key. | Only one current resolution per raw message is allowed (partial unique index), so the replacement can only be inserted after the old one is superseded. |
| 3 | §4.2: `content_sha256` computed by the definer function | Computed by a BEFORE INSERT/UPDATE trigger on `decoder_version` from `document::text`. Any caller-supplied value is overwritten. | Holds for every write path, not only one function. |
| 4 | §4.3: refusal message on duplicate registration | `register_meter` **returns** `{"outcome": "refused", ...}` instead of raising. | A raised error would roll back the audit entry and support alert that S-01 requires. |
| 5 | §4.7: superseded observations | When a resolution is superseded, its observations get `superseded_by` = the reserved all-zero UUID ("superseded without a replacement yet"). The worker then creates replacements from the new resolution. | The replacement rows don't exist at that moment. |
| 6 | §2.2: session token | 244 random bits (two `gen_random_uuid()` values) from the server's cryptographic generator. Only the SHA-256 is stored. Lifetime is capped at 24 hours. | Built-in only, no pgcrypto (PS-P6). |
| 7 | §5: partition operations | `ops.ensure_monthly_partitions`, `ops.partition_health` and `ops.recover_default_partition` (R-08) are run as the migration owner. The initial run creates months from January 2025 (sample history) to three months ahead. | |

## Running locally

```
docker run -d --name pg18 -e POSTGRES_PASSWORD=dev -p 55432:5432 postgres:18
pip install -e ".[test]"
MDMS_TEST_ADMIN_DSN=postgresql://postgres:dev@127.0.0.1:55432/postgres pytest -q
```

Apply the migrations to a database: `python -m mdms.db.migrate postgresql://...`.
