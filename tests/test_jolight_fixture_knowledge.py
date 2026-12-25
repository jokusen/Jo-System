import json
import os
from pathlib import Path
import tempfile
import unittest

from JoLight.fixture_knowledge import (
    Capability, ChannelRange, CorruptKnowledgeStore, Coverage, Evidence,
    FixtureIdentity, FixtureKnowledgeStore, KnowledgeError, KnowledgeState, SCHEMA_VERSION,
    UnsupportedSchemaVersion, migrate_document,
)


class FixtureKnowledgeTests(unittest.TestCase):
    def identity(self, instance=None):
        return FixtureIdentity("Example", "Synthetic Mover", "11ch", 11, "synthetic_11", instance)

    def evidence(self, result, confidence=.6, **kwargs):
        source_reference = kwargs.pop("source_reference", "session/sample-1")
        return Evidence("fixture_research", result, confidence, observed_at="2026-09-17T12:00:00Z",
                        source_reference=source_reference, coverage=Coverage((0, 64, 255), ((0, 255),), 256),
                        **kwargs)

    def test_round_trip_preserves_identity_state_confidence_provenance_and_coverage(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fixture-knowledge.json"
            store = FixtureKnowledgeStore(path)
            knowledge = store.create(self.identity(), profile_fingerprint="profile-a", algorithm_fingerprint="algo-a")
            fact = knowledge.record_observation("dimmer.primary", Capability.DIMMER,
                self.evidence("linear intensity", .91, visually_confirmed=True),
                location=ChannelRange(8), safe_ranges=((0, 255),))
            self.assertEqual(fact.state, KnowledgeState.CONFIRMED)
            store.save()
            loaded = FixtureKnowledgeStore.open(path)
            restored = loaded.query(self.identity(), "dimmer.primary")
            self.assertEqual(loaded.get(self.identity()).identity, self.identity())
            self.assertEqual(restored.state, KnowledgeState.CONFIRMED)
            self.assertEqual(restored.confidence, 9100)
            self.assertEqual(restored.sources, ("fixture_research",))
            self.assertEqual(restored.coverage.tested_points, (0, 64, 255))
            self.assertEqual(path.read_text(), loaded.serialize())

    def test_model_and_device_identity_scopes_are_separate(self):
        store = FixtureKnowledgeStore("unused")
        model = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        unit = store.create(self.identity("serial-7"), profile_fingerprint="p", algorithm_fingerprint="a")
        model.record_observation("pan.direction", Capability.PAN, self.evidence("left"), location=ChannelRange(1))
        unit.record_observation("pan.direction", Capability.PAN, self.evidence("right"), location=ChannelRange(1))
        self.assertEqual(len(store.records), 2)
        self.assertEqual(model.identity.scope, "model")
        self.assertEqual(unit.identity.scope, "device")
        self.assertEqual(model.query("pan.direction").asserted_result, "left")
        self.assertEqual(unit.query("pan.direction").asserted_result, "right")

    def test_confirmed_protection_and_conflict_retention(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        fact = knowledge.record_observation("color.red", Capability.COLOR_WHEEL,
            self.evidence("red", .95, visually_confirmed=True), location=ChannelRange(5, 0, 20))
        fact = knowledge.record_observation("color.red", Capability.COLOR_WHEEL,
            self.evidence("blue", .2, source_reference="session/sample-2"), location=ChannelRange(5, 0, 20))
        self.assertEqual(fact.state, KnowledgeState.CONFLICTING)
        self.assertEqual(fact.asserted_result, "red")
        self.assertCountEqual([item.observed_result for item in fact.evidence], ["red", "blue"])
        self.assertEqual(len({item.evidence_id for item in fact.evidence}), 2)

    def test_suspected_requires_explicit_strong_confirmation(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        fact = knowledge.record_observation("gobo.open", Capability.GOBO, self.evidence("open", .79),
                                            location=ChannelRange(6, 0, 10))
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        fact.record(self.evidence("open", .99, source_reference="unconfirmed-high"))
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        fact.record(self.evidence("open", .8, visually_confirmed=True, source_reference="accepted-image"))
        self.assertEqual(fact.state, KnowledgeState.CONFIRMED)

    def test_merge_is_append_only_idempotent_and_rejects_cross_scope_data(self):
        left = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        right = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        right.record_observation("movement.speed", Capability.MOVEMENT_SPEED, self.evidence("slow"),
                                 location=ChannelRange(9))
        left.merge(right).merge(right)
        self.assertEqual(len(left.query("movement.speed").evidence), 1)
        other_scope = FixtureKnowledgeStore("unused").create(self.identity("unit-1"), profile_fingerprint="p",
                                                              algorithm_fingerprint="a")
        with self.assertRaises(ValueError):
            left.merge(other_scope)

    def test_profile_algorithm_and_schema_changes_mark_stale_without_deletion(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p1", algorithm_fingerprint="a1")
        fact = knowledge.record_observation("tilt.direction", Capability.TILT,
            self.evidence("down", .9, physically_confirmed=True), location=ChannelRange(3))
        changed = knowledge.mark_stale_for_identity(profile_fingerprint="p2", algorithm_fingerprint="a2",
                                                    schema_identity=SCHEMA_VERSION + 1)
        self.assertEqual(changed, ("tilt.direction",))
        self.assertEqual(fact.state, KnowledgeState.STALE)
        self.assertEqual(len(fact.evidence), 1)
        self.assertIn("profile fingerprint changed", fact.stale_reason)
        self.assertIn("algorithm fingerprint changed", fact.stale_reason)
        self.assertIn("schema identity changed", fact.stale_reason)

    def test_v1_migration_is_deterministic_and_idempotent(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        v1 = {"schema_version": 1, "records": [knowledge.to_dict()]}
        once = migrate_document(v1)
        twice = migrate_document(once)
        self.assertEqual(once, twice)
        self.assertEqual(once["schema_version"], SCHEMA_VERSION)
        self.assertEqual(list(once["records"]), [self.identity().key])

    def test_corrupt_and_future_stores_fail_without_mutation_or_data_loss(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fixture-knowledge.json"
            original = "{ definitely broken"
            path.write_text(original)
            store = FixtureKnowledgeStore(path)
            store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
            before = dict(store.records)
            with self.assertRaises(CorruptKnowledgeStore):
                store.load()
            self.assertEqual(path.read_text(), original)
            self.assertEqual(store.records, before)
            path.write_text(json.dumps({"schema_version": SCHEMA_VERSION + 1, "records": {}}))
            with self.assertRaises(UnsupportedSchemaVersion):
                store.load()

    def test_atomic_replace_failure_preserves_source_and_cleans_temporary_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fixture-knowledge.json"
            path.write_text("original")
            store = FixtureKnowledgeStore(path)
            store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
            def fail_replace(source, destination):
                self.assertTrue(os.path.exists(source)); self.assertEqual(destination, str(path))
                raise OSError("simulated replace failure")
            with self.assertRaises(OSError):
                store.save(replace=fail_replace)
            self.assertEqual(path.read_text(), "original")
            self.assertEqual([item for item in Path(temp).iterdir()
                              if not item.name.endswith(".lock")], [path])

    def test_restricted_semantics_are_data_only_and_never_authorize_output(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        for key, capability, channel in (("auto.sound", Capability.AUTO_SOUND, 10),
                                         ("reset.service", Capability.RESET_SERVICE, 11)):
            fact = knowledge.record_observation(key, capability,
                self.evidence("manual hypothesis", .9, physically_confirmed=True), location=ChannelRange(channel))
            self.assertEqual(fact.state, KnowledgeState.CONFIRMED)
            self.assertFalse(fact.executable_authorization)

    def test_reactivation_partitions_obsolete_evidence(self):
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity(), profile_fingerprint="old", algorithm_fingerprint="a1")
        fact = knowledge.record_observation("dimmer", Capability.DIMMER,
            self.evidence("linear", .95, visually_confirmed=True), location=ChannelRange(8))
        store.create(self.identity(), profile_fingerprint="new", algorithm_fingerprint="a2")
        fact = knowledge.record_observation("dimmer", Capability.DIMMER,
            self.evidence("linear", .1, source_reference="new-run"), location=ChannelRange(8))
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        self.assertEqual(fact.confidence, 1000)
        self.assertEqual(len(fact.evidence), 2)
        self.assertEqual(len(fact.active_evidence), 1)

    def test_merge_rejects_incompatible_fingerprints_without_partial_mutation(self):
        left = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        right = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="other", algorithm_fingerprint="a")
        right.record_observation("new", Capability.GOBO, self.evidence("x"), location=ChannelRange(6))
        before = left.to_dict()
        with self.assertRaises(KnowledgeError):
            left.merge(right)
        self.assertEqual(left.to_dict(), before)

        compatible = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        compatible.record_observation("new", Capability.GOBO, self.evidence("x"), location=ChannelRange(6))
        compatible.record_observation("existing", Capability.PAN, self.evidence("x"), location=ChannelRange(1))
        left.record_observation("existing", Capability.TILT, self.evidence("x"), location=ChannelRange(3))
        before = left.to_dict()
        with self.assertRaises(KnowledgeError):
            left.merge(compatible)
        self.assertEqual(left.to_dict(), before)

    def test_safe_range_dispute_is_retained_as_conflict(self):
        left = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        right = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        left.record_observation("gobo", Capability.GOBO, self.evidence("open"),
                                location=ChannelRange(6), safe_ranges=((0, 10),))
        right.record_observation("gobo", Capability.GOBO, self.evidence("open", source_reference="other"),
                                 location=ChannelRange(6), safe_ranges=((200, 255),))
        left.merge(right)
        fact = left.query("gobo")
        self.assertEqual(fact.state, KnowledgeState.CONFLICTING)
        self.assertEqual(len(fact.evidence), 2)
        self.assertEqual(fact.safe_range_disputes[0]["safe_ranges"], [[200, 255]])

    def test_duplicate_evidence_id_requires_identical_payload(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        first = self.evidence("open", source_reference="one")
        knowledge.record_observation("gobo", Capability.GOBO, first, location=ChannelRange(6))
        changed = self.evidence("closed", source_reference="two")
        changed.evidence_id = first.evidence_id
        with self.assertRaises(KnowledgeError):
            knowledge.record_observation("gobo", Capability.GOBO, changed, location=ChannelRange(6))
        self.assertEqual(len(knowledge.query("gobo").evidence), 1)

    def test_optional_identity_whitespace_normalizes_to_absence(self):
        blank = FixtureIdentity("Example", "Synthetic Mover", "11ch", 11, "  ", "\t")
        absent = FixtureIdentity("Example", "Synthetic Mover", "11ch", 11)
        self.assertEqual(blank, absent)
        self.assertEqual(blank.key, absent.key)
        self.assertEqual(blank.scope, "model")

    def test_schema_one_requires_records_list(self):
        for document in ({"schema_version": 1}, {"schema_version": 1, "records": {}}):
            with self.subTest(document=document), self.assertRaises(CorruptKnowledgeStore):
                migrate_document(document)

    def test_load_rejects_channel_overflow_confirmation_types_and_missing_time(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        knowledge.record_observation("pan", Capability.PAN,
            self.evidence("left", .9, visually_confirmed=True), location=ChannelRange(1))
        base = FixtureKnowledgeStore("unused")
        base.records[self.identity().key] = knowledge
        document = base.to_document()
        raw_fact = document["records"][self.identity().key]["facts"]["pan"]
        mutations = (
            lambda fact: fact["location"].update(channel=12),
            lambda fact: fact["evidence"][0].update(visually_confirmed="false"),
            lambda fact: fact["evidence"][0].pop("observed_at"),
            lambda fact: (fact.update(state="confirmed"), fact.update(evidence=[])),
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            for mutate in mutations:
                candidate = json.loads(json.dumps(document))
                mutate(candidate["records"][self.identity().key]["facts"]["pan"])
                path.write_text(json.dumps(candidate))
                with self.assertRaises(CorruptKnowledgeStore):
                    FixtureKnowledgeStore.open(path)

    def test_aggregate_coverage_is_deterministically_bounded(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        first = Evidence("test", "x", .5, observed_at="2026-09-17T10:00:00Z",
                         coverage=Coverage(tuple(range(700))), source_reference="first")
        second = Evidence("test", "x", .5, observed_at="2026-09-17T11:00:00Z",
                          coverage=Coverage(tuple(range(700, 1400))), source_reference="second")
        fact = knowledge.record_observation("dimmer", Capability.DIMMER, first, location=ChannelRange(8))
        knowledge.record_observation("dimmer", Capability.DIMMER, second, location=ChannelRange(8))
        self.assertEqual(len(fact.coverage.tested_points), 1024)
        self.assertEqual(fact.coverage.tested_points[-1], 1023)

    def test_backfilled_evidence_does_not_regress_timestamps(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        newer = Evidence("test", "x", .5, observed_at="2026-09-17T12:00:00Z")
        older = Evidence("test", "x", .5, observed_at="2026-09-16T12:00:00Z")
        fact = knowledge.record_observation("dimmer", Capability.DIMMER, newer, location=ChannelRange(8))
        updated = fact.updated_at
        knowledge.record_observation("dimmer", " dimmer_intensity ", older, location=ChannelRange(8))
        self.assertEqual(fact.last_tested_at, newer.observed_at)
        self.assertEqual(fact.updated_at, updated)

    def test_stale_safe_range_dispute_reactivates_under_current_identity_only(self):
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity(), profile_fingerprint="old", algorithm_fingerprint="old-a")
        fact = knowledge.record_observation("gobo", Capability.GOBO,
            self.evidence("open", .95, visually_confirmed=True), location=ChannelRange(6), safe_ranges=((0, 10),))
        store.create(self.identity(), profile_fingerprint="new", algorithm_fingerprint="new-a")
        knowledge.record_observation("gobo", Capability.GOBO,
            self.evidence("open", .2, source_reference="new"), location=ChannelRange(6), safe_ranges=((20, 30),))
        self.assertEqual(fact.state, KnowledgeState.CONFLICTING)
        self.assertEqual((fact.profile_fingerprint, fact.algorithm_fingerprint), ("new", "new-a"))
        self.assertEqual(fact.confidence, 2000)
        self.assertEqual(len(fact.active_evidence), 1)

    def test_merging_only_obsolete_evidence_keeps_stale_fact_stale(self):
        left_store, right_store = FixtureKnowledgeStore("left"), FixtureKnowledgeStore("right")
        left = left_store.create(self.identity(), profile_fingerprint="old", algorithm_fingerprint="old-a")
        right = right_store.create(self.identity(), profile_fingerprint="old", algorithm_fingerprint="old-a")
        left.record_observation("pan", Capability.PAN, self.evidence("left", source_reference="left"), location=ChannelRange(1))
        right.record_observation("pan", Capability.PAN, self.evidence("left", source_reference="right"), location=ChannelRange(1))
        left_store.create(self.identity(), profile_fingerprint="new", algorithm_fingerprint="new-a")
        right_store.create(self.identity(), profile_fingerprint="new", algorithm_fingerprint="new-a")
        left.merge(right)
        fact = left.query("pan")
        self.assertEqual(fact.state, KnowledgeState.STALE)
        self.assertEqual(len(fact.evidence), 2)
        self.assertEqual(fact.active_evidence, ())

    def test_merge_retains_incoming_preexisting_safe_range_dispute(self):
        left = FixtureKnowledgeStore("left").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        right = FixtureKnowledgeStore("right").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        for knowledge in (left, right):
            knowledge.record_observation("gobo", Capability.GOBO, self.evidence("open"),
                                         location=ChannelRange(6), safe_ranges=((0, 10),))
        right.query("gobo").safe_range_disputes.append(
            {"safe_ranges": [[200, 255]], "evidence_ids": ["historic-evidence"]})
        left.merge(right)
        self.assertIn({"safe_ranges": [[200, 255]], "evidence_ids": ["historic-evidence"]},
                      left.query("gobo").safe_range_disputes)
        self.assertEqual(left.query("gobo").state, KnowledgeState.CONFLICTING)

    def test_load_duplicate_evidence_ids_deduplicates_identical_and_rejects_changed(self):
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        knowledge.record_observation("pan", Capability.PAN, self.evidence("left"), location=ChannelRange(1))
        document = store.to_document()
        evidence = document["records"][self.identity().key]["facts"]["pan"]["evidence"]
        evidence.append(json.loads(json.dumps(evidence[0])))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            path.write_text(json.dumps(document))
            self.assertEqual(len(FixtureKnowledgeStore.open(path).query(self.identity(), "pan").evidence), 1)
            evidence[1]["observed_result"] = "right"
            path.write_text(json.dumps(document))
            with self.assertRaises(CorruptKnowledgeStore):
                FixtureKnowledgeStore.open(path)

    def test_load_rejects_confirmed_fact_with_active_contradiction(self):
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        knowledge.record_observation("pan", Capability.PAN,
            self.evidence("left", .9, visually_confirmed=True), location=ChannelRange(1))
        document = store.to_document()
        fact = document["records"][self.identity().key]["facts"]["pan"]
        contradictory = self.evidence("right", source_reference="contradiction").to_dict()
        contradictory.update(profile_fingerprint="p", algorithm_fingerprint="a")
        fact["evidence"].append(contradictory)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            path.write_text(json.dumps(document))
            with self.assertRaises(CorruptKnowledgeStore):
                FixtureKnowledgeStore.open(path)

    def test_load_rejects_null_required_identity_and_provenance_fields(self):
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        knowledge.record_observation("pan", Capability.PAN, self.evidence("left"), location=ChannelRange(1))
        base = store.to_document()
        mutations = (
            lambda doc: doc["records"][self.identity().key]["identity"].update(manufacturer=None),
            lambda doc: doc["records"][self.identity().key]["facts"]["pan"]["evidence"][0].update(source=None),
            lambda doc: doc["records"][self.identity().key].update(profile_fingerprint=None),
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            for mutate in mutations:
                document = json.loads(json.dumps(base)); mutate(document); path.write_text(json.dumps(document))
                with self.assertRaises(CorruptKnowledgeStore):
                    FixtureKnowledgeStore.open(path)

    def test_load_rejects_duplicate_json_object_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            path.write_text('{"schema_version":2,"records":{},"records":{}}')
            with self.assertRaises(CorruptKnowledgeStore):
                FixtureKnowledgeStore.open(path)

    def test_timestamp_ordering_uses_absolute_instant_across_offsets(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        newer = Evidence("test", "x", .5, observed_at="2026-09-17T08:00:00Z", source_reference="new")
        older = Evidence("test", "x", .5, observed_at="2026-09-17T12:00:00+05:00", source_reference="old")
        fact = knowledge.record_observation("dimmer", Capability.DIMMER, newer, location=ChannelRange(8))
        knowledge.record_observation("dimmer", Capability.DIMMER, older, location=ChannelRange(8))
        self.assertEqual(fact.last_tested_at, newer.observed_at)
        self.assertEqual([item.source_reference for item in fact.evidence], ["old", "new"])

    def test_direct_record_scopes_evidence_and_round_trip_preserves_semantics(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        fact = knowledge.record_observation("pan", Capability.PAN, self.evidence("left"), location=ChannelRange(1))
        fact.record(self.evidence("left", .9, visually_confirmed=True, source_reference="direct"))
        self.assertEqual(fact.state, KnowledgeState.CONFIRMED)
        self.assertEqual(len(fact.active_evidence), 2)
        restored = type(fact).from_dict(fact.to_dict())
        self.assertEqual((restored.state, restored.confidence, len(restored.active_evidence)),
                         (fact.state, fact.confidence, len(fact.active_evidence)))

    def test_independent_stale_store_writers_merge_without_lost_fixtures(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"knowledge.json"
            left=FixtureKnowledgeStore(path); right=FixtureKnowledgeStore(path)
            left_identity=self.identity("unit-left"); right_identity=self.identity("unit-right")
            left.create(left_identity,profile_fingerprint="p",algorithm_fingerprint="a").record_observation(
                "dimmer",Capability.DIMMER,self.evidence("left"),location=ChannelRange(8))
            right.create(right_identity,profile_fingerprint="p",algorithm_fingerprint="a").record_observation(
                "dimmer",Capability.DIMMER,self.evidence("right"),location=ChannelRange(8))
            left.save(); right.save()
            restored=FixtureKnowledgeStore.open(path)
            self.assertEqual(set(restored.records),{left_identity.key,right_identity.key})

    def test_stale_advisory_lock_file_does_not_block_save(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            path.with_name(".knowledge.json.lock").write_text("abandoned")
            store = FixtureKnowledgeStore(path)
            store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
            store.save()
            self.assertTrue(path.exists())

    def test_fingerprint_upgrade_persists_old_stale_and_new_current_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            store = FixtureKnowledgeStore(path)
            old = store.create(self.identity(), profile_fingerprint="old", algorithm_fingerprint="a1")
            old.record_observation("dimmer", Capability.DIMMER, self.evidence("old"),
                                   location=ChannelRange(8))
            store.save()
            upgraded = store.create(self.identity(), profile_fingerprint="new", algorithm_fingerprint="a2")
            upgraded.record_observation("dimmer", Capability.DIMMER,
                                        self.evidence("new", source_reference="new"),
                                        location=ChannelRange(8))
            store.save()
            restored = FixtureKnowledgeStore.open(path).get(self.identity())
            self.assertEqual(restored.profile_fingerprint, "new")
            self.assertEqual(len(restored.query("dimmer").evidence), 2)
            self.assertEqual(len(restored.query("dimmer").active_evidence), 1)


    def test_different_results_at_disjoint_dmx_points_are_not_conflicting(self):
        knowledge = FixtureKnowledgeStore("unused").create(
            self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        first = Evidence("fixture_research", "off", .6, observed_at="2026-09-17T12:00:00Z",
                         source_reference="point-0", coverage=Coverage((0,), (), 256))
        second = Evidence("fixture_research", "bright", .6, observed_at="2026-09-17T12:01:00Z",
                          source_reference="point-255", coverage=Coverage((255,), (), 256))
        fact = knowledge.record_observation("dimmer", Capability.DIMMER, first, location=ChannelRange(8))
        knowledge.record_observation("dimmer", Capability.DIMMER, second, location=ChannelRange(8))
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        self.assertEqual(fact.coverage.tested_points, (0, 255))

    def test_different_results_at_overlapping_dmx_point_remain_conflicting(self):
        knowledge = FixtureKnowledgeStore("unused").create(
            self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        first = Evidence("fixture_research", "left", .6, observed_at="2026-09-17T12:00:00Z",
                         source_reference="first", coverage=Coverage((128,), (), 256))
        second = Evidence("fixture_research", "right", .6, observed_at="2026-09-17T12:01:00Z",
                          source_reference="second", coverage=Coverage((128,), (), 256))
        fact = knowledge.record_observation("pan", Capability.PAN, first, location=ChannelRange(1))
        knowledge.record_observation("pan", Capability.PAN, second, location=ChannelRange(1))
        self.assertEqual(fact.state, KnowledgeState.CONFLICTING)



    def test_historical_direct_evidence_cannot_confirm_current_fact(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="current", algorithm_fingerprint="algo")
        fact = knowledge.record_observation("pan", Capability.PAN, self.evidence("left"), location=ChannelRange(1))
        historic = self.evidence("left", .99, visually_confirmed=True, source_reference="historical",
                                 profile_fingerprint="old", algorithm_fingerprint="algo")
        fact.record(historic)
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        self.assertEqual(len(fact.evidence), 2)
        self.assertEqual(len(fact.active_evidence), 1)
        self.assertEqual(fact.confidence, 6000)
        self.assertEqual(type(fact).from_dict(fact.to_dict()).state, KnowledgeState.SUSPECTED)

    def test_historical_direct_conflict_does_not_change_current_confirmation(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="current", algorithm_fingerprint="algo")
        fact = knowledge.record_observation("pan", Capability.PAN, self.evidence("left", .9, visually_confirmed=True), location=ChannelRange(1))
        historic = self.evidence("right", .99, visually_confirmed=True, source_reference="historical",
                                 profile_fingerprint="current", algorithm_fingerprint="old")
        fact.record(historic)
        self.assertEqual(fact.state, KnowledgeState.CONFIRMED)
        self.assertEqual(len(fact.evidence), 2)
        self.assertEqual(len(fact.active_evidence), 1)
        self.assertEqual(type(fact).from_dict(fact.to_dict()).state, KnowledgeState.CONFIRMED)


    def test_return_to_asserted_result_with_overlapping_contradiction(self):
        knowledge = FixtureKnowledgeStore("unused").create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
        for value, point, strong in (("off", 0, False), ("bright", 255, False), ("off", 255, True)):
            fact = knowledge.record_observation("dimmer", Capability.DIMMER,
                Evidence("fixture_research", value, .95, visually_confirmed=strong,
                         coverage=Coverage((point,)), source_reference=f"{value}-{point}"),
                location=ChannelRange(8))
        self.assertEqual(fact.state, KnowledgeState.CONFLICTING)

    def test_disjoint_confirmed_response_curve_survives_reload(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            store = FixtureKnowledgeStore(path)
            knowledge = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
            for value, point, strong in (("off", 0, False), ("bright", 255, False), ("off", 0, True)):
                fact = knowledge.record_observation("dimmer", Capability.DIMMER,
                    Evidence("fixture_research", value, .95, visually_confirmed=strong,
                             coverage=Coverage((point,)), source_reference=f"{value}-{point}-{strong}"),
                    location=ChannelRange(8))
            self.assertEqual(fact.state, KnowledgeState.CONFIRMED)
            store.save()
            restored = FixtureKnowledgeStore.open(path).query(self.identity(), "dimmer")
            self.assertEqual(restored.state, KnowledgeState.CONFIRMED)
            self.assertEqual(len(restored.evidence), 3)
            store.save()

    def test_multiple_unsaved_identity_changes_keep_original_disk_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            store = FixtureKnowledgeStore(path)
            for profile in ("p1", "p2", "p3"):
                knowledge = store.create(self.identity(), profile_fingerprint=profile, algorithm_fingerprint="a")
                knowledge.record_observation("pan", Capability.PAN,
                    self.evidence(profile, source_reference=profile), location=ChannelRange(1))
                if profile == "p1":
                    store.save()
            store.save()
            restored = FixtureKnowledgeStore.open(path).query(self.identity(), "pan")
            self.assertEqual(restored.asserted_result, "p3")
            self.assertEqual(len(restored.evidence), 3)
            self.assertEqual(len(restored.active_evidence), 1)

    def test_retained_fact_reference_stays_live_after_save_merge(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "knowledge.json"
            store = FixtureKnowledgeStore(path)
            knowledge = store.create(self.identity(), profile_fingerprint="p", algorithm_fingerprint="a")
            fact = knowledge.record_observation("pan", Capability.PAN,
                self.evidence("left"), location=ChannelRange(1))
            store.save()
            other = FixtureKnowledgeStore.open(path)
            other.query(self.identity(), "pan").record(self.evidence("left", source_reference="other"))
            other.save()
            store.save()
            self.assertIs(fact, knowledge.query("pan"))
            self.assertEqual(len(fact.evidence), 2)
            fact.record(self.evidence("left", .95, visually_confirmed=True, source_reference="direct"))
            store.save()
            restored = FixtureKnowledgeStore.open(path).query(self.identity(), "pan")
            self.assertEqual(restored.state, KnowledgeState.CONFIRMED)
            self.assertEqual(len(restored.evidence), 3)

if __name__ == "__main__":
    unittest.main()
