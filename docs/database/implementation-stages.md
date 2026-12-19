# Staged Implementation Plan (revised for model v0.3.1)

The whole of [relational-model.md](relational-model.md) is design scope. Implementation is staged. Logical approval of v0.3.1 authorizes only the **Stage 1a physical database specification**, not migrations, implementation or deployment (D-24).

## Stage 1a: Controlled registration and first message end to end

**Purpose:** register meters and communication devices under control, then receive, correlate, resolve and decode real payloads into readings with full evidence, with no procurement or stock functionality.

**Builds**

| Area | Tables |
|---|---|
| Tenancy and audit | organization, party (minimal), app_user, membership, role, permission, role_permission, membership_role, audit_log; RLS, ingestion router role |
| Catalog | manufacturer, meter_model (with serial normalization), meter_model_register, capability, meter_model_capability, communication_device_model, identity_namespace, measurement_type, policy, policy_version |
| Registry | meter, meter_register, communication_device, communication_device_firmware, device_identity, meter_custody |
| Tenant links | meter_communication_link |
| Ingestion | integration, integration_registration, import_file, import_record, integration_delivery, raw_message, gateway_reception, physical_transmission, transmission_observation, message_resolution |
| Decoding | decoder_definition, decoder_version, decoder_frame, decoder_frame_output, decoder_test_case, decoder_test_suite, decoder_test_suite_case, decoder_test_run, decoder_test_result, decoder_assignment, decoded_message |
| Observations | meter_reading (electronic only in 1a), measurement, meter_event, measurement_repeat |

**Controlled registration** (no delivery, stock or warehouse needed):
- A meter is registered one at a time or from a registration file (`import_file` / `import_record`, every line accounted for).
- Required: meter model, serial as printed, the registering tenant and a meter number (custody). Optional: legal owner (U-07).
- Serial normalized by the model's rule; registration refused if (model, normalized serial) already exists, with the existing record shown.
- For models with an integrated module, the communication device, its identities and a `factory_integrated` link are created in the same transaction. Identity conflicts within a namespace are refused.
- `registered_via`, `registration_reference`, `registered_by_organization_id` and `audit_log` record provenance. Later changes are corrections or effective-dated rows, also audited.

**Acceptance criteria**
1. A meter and its integrated module can be registered manually and from a file. A second registration of the same serial or the same DevEUI is refused with a clear reason. Every file line ends accepted or rejected with its error.
2. Real sample payloads from at least two manufacturers are received through at least one integration and kept exactly as delivered, with gateway receptions.
3. Each raw message is resolved to a meter through own links at its event time, or left ambiguous or unresolved with the reason.
4. Each resolved message is decoded by a published decoder selected by the precedence rules, with evidence (offsets, raw hex, transformations). Ambiguous selection is reported, not guessed.
5. Readings and measurements appear as history per meter and register, with measured, received and recorded times.
6. Duplicates delivered by two integrations or redelivered by one are correlated with evidence and produce one set of readings; legitimate identical payloads are not suppressed (scenario E).
7. A late message after a device reassignment between two meters of one tenant is not attributed to the new meter (scenario B).
8. A decoder correction reprocesses history into new decoded messages and readings without changing earlier ones.
9. No manufacturer-specific code exists: adding the second manufacturer needs only catalog and decoder data.
10. Tenant isolation holds: a second test tenant can't see the first tenant's evidence through the API or SQL as the application role.

**Must not depend on:** meter_delivery, meter_delivery_item, stock_location, inventory_movement, meter_status_history, site, measurement_point, meter_position, meter_installation, reading_attribution, service points, customers, consumption periods, estimates, releases, meter_ownership (optional), meter_transfer, data_access_grant, evidence_share, network graph. In 1a readings tie to the meter and register only; attribution to places starts in 1b.

**Decisions needed first:** answered 2026-12-19 (D-29..D-38).

## Next stage after 1a: Client view and reconciliation (D-43)

Ordered immediately after Stage 1a. It is a distinct stage, built on 1a's evidence. Its content comes from:
- operational requirements OR-02..OR-08;
- decisions D-39..D-42: staff users, utility figures from bill / manual / photo, rolling 24 h online status, today and month-to-date usage, and the any-depth feeds hierarchy.

It needs parts of 1b and 1c (sites, measurement points, installations, customers). **Re-sequencing 1b to 1d around it is a proposal still to be drafted and approved.**

## Stage 1b: Assets and deployment

party_role, meter_ownership, meter_delivery, meter_delivery_item, stock_location, inventory_movement, meter_status_history; site, measurement_point, meter_position, meter_installation (bounds and corrections), installation_register_value; reading_attribution, reading_attribution_candidate; manual_reading_submission and manual readings; projections.

**Done when:** scenario A passes, including uncertain removal and installation and a later correction. Decisions needed: U-05.

## Stage 1c: Service, estimation and monthly release

service_point, service_point_measurement, customer, service_account, service_agreement; data_quality_result; consumption_period, estimation_request, consumption_estimate, consumption_estimate_input, consumption_release, consumption_release_item, consumption_release_item_source, release_impact; release policies.

**Done when:** scenario C passes. Decisions needed: U-03, U-04.

## Stage 1d: Multi-tenant operations

meter_transfer (envelope), data_access_grant, evidence_share, support_access_grant, `tenant_handover` integration type; zones, DMA memberships, dma_boundary_measurement; consumption_interval.

**Done when:** scenario D passes. Decisions needed: U-02, U-10.

## Later

Hydraulic network graph, alarms, prepaid, commands, tariffs, cross-tenant correlation (F-05).
