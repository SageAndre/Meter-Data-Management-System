-- Integrations (needed before registry: identities can be integration-scoped). Spec §4.5.
-- D-34: one integration type per network-server envelope format; parsing lives in adapters, not here.

CREATE TABLE ingest.integration (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  integration_type text NOT NULL CHECK (integration_type IN ('chirpstack_v3','chirpstack_v4','mqtt_generic',
                                                              'http_webhook','file_import','manual')),
  name text NOT NULL,
  config jsonb NOT NULL DEFAULT '{}',          -- never secrets
  secret_ref text NULL,
  max_delivery_delay interval NOT NULL DEFAULT interval '2 hours',   -- D-31 default
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','retired')),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, name)
);
