import json
from pathlib import Path
import tempfile
import unittest
from JoLight.fixture_knowledge import Capability, ChannelRange, Coverage, Evidence, FixtureIdentity, FixtureKnowledge, KnowledgeState
from JoLight.knowledge_review import audit_knowledge, main

def knowledge():
    return FixtureKnowledge(FixtureIdentity("Synthetic","Fixture","4ch",4),"profile-v1","algorithm-v1")

def observation(confidence=9000, points=(10,), result=True):
    return Evidence("synthetic",result,confidence,visually_confirmed=True,coverage=Coverage(tested_points=points))

def fact(k,key,cap,channel=None,confidence=9000,points=(10,),result=True):
    return k.record_observation(key,cap,observation(confidence,points,result),
                                location=ChannelRange(channel) if channel else None)

class KnowledgeReviewTests(unittest.TestCase):
    def test_priority_and_distinct_locations(self):
        k=knowledge()
        fact(k,"good",Capability.DIMMER,1)
        fact(k,"suspected",Capability.DIMMER,2,confidence=3000)
        fact(k,"old",Capability.RGB,3).mark_stale("synthetic")
        r=audit_knowledge(k,expected=(Capability.PAN,))
        self.assertEqual([(x["capability"],x["reason"]) for x in r["gaps"]],
                         [(Capability.RGB.value,"stale_revalidation"),(Capability.DIMMER.value,"targeted_confirmation"),
                          (Capability.PAN.value,"unknown_capability")])
        self.assertEqual(r["covered_target_count"],1)
        self.assertFalse(r["hardware_execution_authorized"])
    def test_coverage_from_different_result_does_not_confirm(self):
        k=knowledge();f=fact(k,"dim",Capability.DIMMER,1,points=())
        # Preserve a stored assertion with disjoint evidence for another result.
        other=observation(points=(20,),result=False)
        other.profile_fingerprint=k.profile_fingerprint;other.algorithm_fingerprint=k.algorithm_fingerprint
        f.evidence.append(other)
        r=audit_knowledge(k)
        self.assertEqual(r["gaps"][0]["reason"],"coverage_confirmation")
    def test_parent_fingerprint_mismatch_is_stale(self):
        k=knowledge();fact(k,"good",Capability.DIMMER,1)
        k.profile_fingerprint="profile-v2"
        r=audit_knowledge(k)
        self.assertEqual(r["gaps"][0]["reason"],"stale_revalidation")
    def test_expected_current_fingerprints(self):
        k=knowledge();fact(k,"good",Capability.DIMMER,1)
        r=audit_knowledge(k,current_profile_fingerprint="profile-v2",current_algorithm_fingerprint="algorithm-v1")
        self.assertEqual(r["gaps"][0]["reason"],"stale_revalidation")
        self.assertFalse(r["record_matches_supplied_fingerprints"])
        with self.assertRaises(ValueError):audit_knowledge(k,current_profile_fingerprint="profile-v2")
    def test_restricted_capabilities_never_become_priorities(self):
        k=knowledge()
        r=audit_knowledge(k,expected=(Capability.AUTO_SOUND,Capability.SHUTTER_STROBE,Capability.MOVEMENT_SPEED,Capability.RESET_SERVICE))
        self.assertEqual(r["gaps"],[]);self.assertEqual(len(r["restricted"]),4)
        self.assertFalse(r["hardware_execution_authorized"])
    def test_conflict_precedes_unknown(self):
        k=knowledge();f=fact(k,"color",Capability.RGB,1)
        f.state=KnowledgeState.CONFLICTING
        r=audit_knowledge(k,expected=(Capability.DIMMER,))
        self.assertEqual(r["gaps"][0]["reason"],"conflict_retest")
    def test_threshold_cannot_be_boolean_or_fractional(self):
        for value in (True,.9,-1,10001):
            with self.assertRaises(ValueError):audit_knowledge(knowledge(),confirmation_threshold=value)
    def test_non_mutating_cli(self):
        k=knowledge();fact(k,"synthetic-private-key",Capability.EMITTER,1)
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json";p.write_text(json.dumps(k.to_dict()));data=p.read_bytes()
            self.assertEqual(main([str(p),"--expected","pan"]),0)
            self.assertEqual(data,p.read_bytes())
            self.assertNotIn("synthetic-private-key",json.dumps(audit_knowledge(k)))
            p.write_text('{"facts":{},"facts":{}}')
            self.assertEqual(main([str(p)]),2)

if __name__=="__main__":unittest.main()
