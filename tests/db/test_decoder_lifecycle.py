"""Decoder version lifecycle, approval evidence and newest-suite qualification (S-04 r2)."""

import json

import psycopg
import pytest

from .conftest import as_app

DOC = {"format_version": "1.0", "definition": {"key": "example"}, "version": "1.0.0", "frames": []}


@pytest.fixture()
def decoder(world, admin):
    """A tenant-A decoder definition with one frozen suite and a draft version authored by A's author."""
    key = f"def-{admin.execute('SELECT uuidv7() AS u').fetchone()['u']}"
    with as_app(world, world.a.tokens["author"]) as c:
        d = c.execute("INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key) "
                      "VALUES (%s,%s,'Example',%s,'example') RETURNING id",
                      (world.a.org_id, key, world.platform["manufacturer"])).fetchone()["id"]
        case = c.execute("INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind, status) "
                         "VALUES (%s,'v1',1,'{}','constructed','frozen') RETURNING id", (d,)).fetchone()["id"]
        suite = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,1) RETURNING id",
                          (d,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (suite, case))
        c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (suite,))
        v = c.execute("INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by) "
                      "VALUES (%s,'1.0.0',%s,%s) RETURNING id, content_sha256",
                      (d, json.dumps(DOC), world.a.author_user)).fetchone()
    return {"definition": d, "suite": suite, "case": case, "version": v["id"], "sha": v["content_sha256"]}


def run(world, decoder, outcome="passed", suite=None, rev=1):
    with as_app(world, world.a.tokens["author"]) as c:
        return c.execute("INSERT INTO catalog.decoder_test_run (decoder_version_id, content_sha256, suite_id, suite_revision, "
                         "engine_version, outcome) VALUES (%s,%s,%s,%s,'engine-test',%s) RETURNING id",
                         (decoder["version"], decoder["sha"], suite or decoder["suite"], rev, outcome)).fetchone()["id"]


def transition(world, who, version, to, run_id=None):
    with as_app(world, world.a.tokens[who]) as c:
        c.execute("SELECT catalog.transition_version(%s,%s,%s,NULL)", (version, to, run_id))


def assign(world, version, who="admin"):
    with as_app(world, world.a.tokens[who]) as c:
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, selector_key, decoder_version_id, valid_during) "
                  "VALUES ('tenant',%s,%s,%s,tstzrange(now(),NULL))", (world.a.org_id, f"fport:{version}", version))


def test_content_hash_computed_by_database(decoder, admin):
    row = admin.execute("SELECT content_sha256 = sha256(convert_to(document::text,'UTF8')) AS ok FROM catalog.decoder_version "
                        "WHERE id = %s", (decoder["version"],)).fetchone()
    assert row["ok"]


def test_cannot_skip_to_approved(world, decoder):
    r = run(world, decoder)
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        transition(world, "approver", decoder["version"], "approved", r)


def test_tested_requires_passing_run_of_newest_suite(world, decoder):
    run(world, decoder, outcome="failed")
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        transition(world, "author", decoder["version"], "tested")
    run(world, decoder)
    transition(world, "author", decoder["version"], "tested")


def test_content_frozen_from_tested(world, decoder, admin):
    run(world, decoder)
    transition(world, "author", decoder["version"], "tested")
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("UPDATE catalog.decoder_version SET document = '{}' WHERE id = %s", (decoder["version"],))


def test_tested_cannot_return_to_draft(world, decoder, admin):
    run(world, decoder)
    transition(world, "author", decoder["version"], "tested")
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("UPDATE catalog.decoder_version SET status = 'draft' WHERE id = %s", (decoder["version"],))


def test_author_cannot_approve_own_version(world, admin):
    # author holds decoder.approve via platform_catalog role, but is the author
    with as_app(world, world.a.tokens["author"]) as c:
        d = c.execute("INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key) "
                      "VALUES (%s,'self-approve','x',%s,'x') RETURNING id", (world.a.org_id, world.platform["manufacturer"])).fetchone()["id"]
        case = c.execute("INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind, status) "
                         "VALUES (%s,'v',1,'{}','constructed','frozen') RETURNING id", (d,)).fetchone()["id"]
        s = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,1) RETURNING id", (d,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (s, case))
        c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (s,))
        v = c.execute("INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by) "
                      "VALUES (%s,'1.0.0','{}',%s) RETURNING id, content_sha256", (d, world.a.author_user)).fetchone()
    dec = {"version": v["id"], "sha": v["content_sha256"], "suite": s}
    r = run(world, dec)
    transition(world, "author", v["id"], "tested")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        transition(world, "author", v["id"], "approved", r)


def test_approval_records_run_and_qualification(world, decoder, admin):
    r = run(world, decoder)
    transition(world, "author", decoder["version"], "tested")
    transition(world, "approver", decoder["version"], "approved", r)
    v = admin.execute("SELECT status, approved_run_id, approved_by FROM catalog.decoder_version WHERE id = %s",
                      (decoder["version"],)).fetchone()
    assert v["status"] == "approved" and v["approved_run_id"] == r and v["approved_by"] == world.a.approver_user
    q = admin.execute("SELECT outcome FROM catalog.decoder_version_suite_qualification WHERE decoder_version_id = %s",
                      (decoder["version"],)).fetchall()
    assert [x["outcome"] for x in q] == ["qualified"]


def test_assignment_requires_approval(world, decoder):
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        assign(world, decoder["version"])


def test_newer_suite_blocks_new_assignment_until_qualified(world, decoder, admin):
    r = run(world, decoder)
    transition(world, "author", decoder["version"], "tested")
    transition(world, "approver", decoder["version"], "approved", r)
    assign(world, decoder["version"])                      # qualified against suite 1
    with as_app(world, world.a.tokens["author"]) as c:    # freeze suite 2
        s2 = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,2) RETURNING id",
                       (decoder["definition"],)).fetchone()["id"]
        c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (s2, decoder["case"]))
        c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (s2,))
    # existing assignment untouched; a new one is refused
    assert admin.execute("SELECT count(*) AS n FROM catalog.decoder_assignment WHERE decoder_version_id = %s",
                         (decoder["version"],)).fetchone()["n"] == 1
    with as_app(world, world.a.tokens["admin"]) as c:
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, selector_key, decoder_version_id, valid_during) "
                      "VALUES ('tenant',%s,'other',%s,tstzrange(now(),NULL))", (world.a.org_id, decoder["version"]))
    r2 = run(world, decoder, suite=s2, rev=2)
    with as_app(world, world.a.tokens["approver"]) as c:
        assert c.execute("SELECT catalog.record_qualification(%s,%s) AS o", (decoder["version"], r2)).fetchone()["o"] == "qualified"
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, selector_key, decoder_version_id, valid_during) "
                  "VALUES ('tenant',%s,'other',%s,tstzrange(now(),NULL))", (world.a.org_id, decoder["version"]))
    # the original approval evidence did not change
    assert admin.execute("SELECT approved_run_id FROM catalog.decoder_version WHERE id = %s",
                         (decoder["version"],)).fetchone()["approved_run_id"] == r


def test_frozen_suite_immutable(world, decoder, admin):
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (decoder["suite"], decoder["case"]))


def test_retire_requires_assignments_closed(world, decoder, admin):
    r = run(world, decoder)
    transition(world, "author", decoder["version"], "tested")
    transition(world, "approver", decoder["version"], "approved", r)
    assign(world, decoder["version"])
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        transition(world, "approver", decoder["version"], "retired")


def test_tenant_b_cannot_see_tenant_a_decoder(world, decoder):
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM catalog.decoder_version WHERE id = %s",
                         (decoder["version"],)).fetchone()["n"] == 0
