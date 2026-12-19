"""Local development only: one organization, a 'dev' identity provider and an administrator.

    python scripts/dev_seed.py postgresql://postgres:dev@127.0.0.1:55432/mdms_dev

Run as the database owner after migrations. Then start the API with MDMS_DEV_LOGIN=true and sign in on
the development sign-in form with identity provider "dev" and subject "admin". Never run against a real
deployment: it creates a user with every permission.
"""

import sys

import psycopg


def seed(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as c:
        if c.execute("SELECT 1 FROM tenancy.organization WHERE name = 'Demo Water'").fetchone():
            print("already seeded")
            return
        party = c.execute("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company','Demo Water') RETURNING id").fetchone()[0]
        org = c.execute("INSERT INTO tenancy.organization (party_id, name, default_time_zone) "
                        "VALUES (%s,'Demo Water','Africa/Gaborone') RETURNING id", (party,)).fetchone()[0]
        c.execute("INSERT INTO tenancy.organization_identity_provider (organization_id, provider_key, protocol, issuer, display_name) "
                  "VALUES (%s,'dev','oidc','https://dev.invalid','Development sign-in')", (org,))
        role = c.execute("INSERT INTO tenancy.role (code, name) VALUES ('administrator','Administrator') "
                         "ON CONFLICT DO NOTHING RETURNING id").fetchone()
        role = role[0] if role else c.execute("SELECT id FROM tenancy.role WHERE code = 'administrator' AND organization_id IS NULL").fetchone()[0]
        c.execute("INSERT INTO tenancy.role_permission SELECT %s, id FROM tenancy.permission ON CONFLICT DO NOTHING", (role,))
        for code, name, perms in (("viewer", "Viewer", ["client.view"]),
                                  ("decoder_author", "Decoder author", ["decoder.author"])):
            r = c.execute("INSERT INTO tenancy.role (code, name) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING id", (code, name)).fetchone()
            if r:
                for p in perms:
                    c.execute("INSERT INTO tenancy.role_permission SELECT %s, id FROM tenancy.permission WHERE code = %s", (r[0], p))
        user = c.execute("INSERT INTO tenancy.app_user (identity_provider, identity_provider_subject, email, display_name, status) "
                         "VALUES ('dev','admin','admin@demo.invalid','Demo Administrator','active') RETURNING id").fetchone()[0]
        m = c.execute("INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during) "
                      "VALUES (%s,%s,'active',tstzrange(now(), NULL)) RETURNING id", (org, user)).fetchone()[0]
        c.execute("INSERT INTO tenancy.membership_role VALUES (%s,%s,%s)", (org, m, role))
    print("seeded: sign in with identity provider 'dev', subject 'admin'")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    seed(sys.argv[1])
