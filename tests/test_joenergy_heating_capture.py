# SPDX-License-Identifier: EUPL-1.2
"""Synthetic passive MBAP streams, never a socket or device."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
try:
    from JoEnergy import heating_capture as h
except ImportError:
    h=None

BASE=datetime(2020,1,1,10,tzinfo=timezone.utc)
def at(s):return BASE+timedelta(seconds=s)
def frame(tx,unit,fc,body):
    return struct.pack(">HHHBB",tx,0,len(body)+2,unit,fc)+body
def request(tx,unit,fc,addr,count):
    return frame(tx,unit,fc,struct.pack(">HH",addr,count))
def words(tx,unit,fc,*values):
    body=struct.pack(">"+"H"*len(values),*values)
    return frame(tx,unit,fc,bytes([len(body)])+body)
def bits(tx,unit,fc,body):
    return frame(tx,unit,fc,bytes([len(body)])+body)
def event(s,msg,epoch=1):return (at(s),msg,epoch)
def reg(report,unit,fc,addr):
    return next(x for x in report["registers"] if (x["unit"],x["fc"],x["address0"])==(unit,fc,addr))

class HeatingCapture(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(h,"original capture-to-register analysis not available")
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.directory=Path(self.tmp.name)
        self.path=self.directory/"rx_2020-01-01.jsonl"

    def run_frames(self,frames,now=10):
        return h.reconstruct(frames,at(now),heating_unit=7,meter_unit=8)

    def test_completes_existing_cop_from_actual_capture(self):
        meter=struct.unpack(">HH",struct.pack(">f",1500.0))
        data=[
            event(0,request(0,7,4,1,8)),event(.2,words(0,7,4,2,300,350,0,0,0,0,100)),
            event(.4,request(0,7,2,0,17)),event(.6,bits(0,7,2,b"\x08\x00\x00")),
            event(1,request(0,8,4,52,2)),event(1.2,words(0,8,4,*meter))]
        # Exercise the real input path: one fragmented request and combined replies.
        capture=[]
        for when,msg,_ in data:
            if when==at(0):
                capture.extend([(when,msg[:6]),(when,msg[6:])])
            else:capture.append((when,msg))
        self.path.write_text("".join(json.dumps({"timestamp":when.isoformat(),"hex":chunk.hex(),
          "length":len(chunk),"direction":"bus_to_jostage","connection_id":"a"*32})+"\n" for when,chunk in capture))
        r=h.analyze(self.directory,at(2),heating_unit=7,meter_unit=8)
        self.assertEqual(r["capture_quality"]["matched_responses"],3)
        self.assertEqual(reg(r,7,4,3)["value"],35)
        self.assertEqual(reg(r,8,4,52)["sample_id"],reg(r,8,4,53)["sample_id"])
        self.assertEqual(r["cop"]["cop_estimate"],2.32)
        self.assertFalse(r["control_enabled"]);self.assertFalse(r["provenance_verified"])

    def test_new_timeout_invalidates_old_word_and_late_reply(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(1,request(0,7,4,3,1)),event(3.2,words(0,7,4,390))]
        r=self.run_frames(fs,4)
        self.assertEqual(reg(r,7,4,3)["value"],35)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertEqual(reg(r,7,4,3)["capture_state"],"response_timeout")
        self.assertEqual(r["capture_quality"]["timeouts"],1)
        self.assertEqual(r["capture_quality"]["matched_responses"],1)

    def test_overlapping_same_key_never_assigns_word_to_wrong_address(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(1,request(0,7,4,3,1)),event(1.1,request(0,7,4,2,1)),
            event(1.2,words(0,7,4,390))]
        r=self.run_frames(fs,2)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertFalse(any(x["address0"]==2 for x in r["registers"]))
        self.assertEqual(r["capture_quality"]["ambiguous_requests"],1)

    def test_mismatch_and_exception_invalidate_only_affected_query(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(.2,request(1,7,4,2,1)),event(.3,words(1,7,4,300)),
            event(.4,request(0,7,4,3,1)),event(.5,words(0,7,4,350,360)),
            event(.6,request(1,7,4,2,1)),event(.7,frame(1,7,0x84,b"\x02"))]
        r=self.run_frames(fs,1)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertFalse(reg(r,7,4,2)["fresh"])
        self.assertEqual(r["capture_quality"]["exceptions"],1)
        self.assertEqual(r["capture_quality"]["matched_responses"],2)

    def test_epoch_and_future_prevent_cross_capture_pairing(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(.2,request(1,7,4,2,1)),event(.3,words(1,7,4,300),2),
            event(20,request(0,7,4,3,1),2),event(20.1,words(0,7,4,999),2)]
        r=self.run_frames(fs,10)
        self.assertEqual(reg(r,7,4,3)["value"],35)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertEqual(r["capture_quality"]["future_frames"],2)
        self.assertFalse(any(x["address0"]==2 for x in r["registers"]))

    def test_ambiguous_bit_response_and_padding_are_not_values(self):
        # The 4-byte payload is both a legal FC02 request and candidate reply.
        fs=[event(0,request(0,7,2,0,17)),event(.1,bits(0,7,2,b"\x08\x00\x01")),
            event(1,request(1,7,2,0,1)),event(1.1,bits(1,7,2,b"\x80"))]
        r=self.run_frames(fs,2)
        self.assertEqual(r["registers"],[])
        self.assertEqual(r["capture_quality"]["ambiguous_shapes"],1)
        self.assertEqual(r["capture_quality"]["invalid_bit_padding"],1)

    def test_blocked_register_and_unselected_unit_ignored(self):
        fs=[event(0,request(0,7,4,15,3)),event(.1,words(0,7,4,1,2,3)),
            event(.2,request(0,9,4,3,1)),event(.3,words(0,9,4,450))]
        r=self.run_frames(fs,1)
        self.assertEqual([(x["unit"],x["address0"]) for x in r["registers"]],[(7,15),(7,17)])
        self.assertEqual(r["capture_quality"]["blocked_registers"],1)

    def test_observed_write_is_not_executed_and_invalidates_old_unit_values(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(.2,frame(1,7,6,struct.pack(">HH",2,123)))]
        r=self.run_frames(fs,1)
        self.assertEqual(reg(r,7,4,3)["raw"],350)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertEqual(r["capture_quality"]["observed_writes"],1)

    def test_future_capture_does_not_invalidate_unrelated_historical_word(self):
        fs=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(.2,request(1,7,4,2,1)),event(20,words(1,7,4,300))]
        r=self.run_frames(fs,1)
        self.assertTrue(reg(r,7,4,3)["fresh"])
        self.assertFalse(any(x["address0"]==2 for x in r["registers"]))
        self.assertEqual(r["capture_quality"]["incomplete_requests"],1)

    def test_expired_fragment_chunk_is_not_reinterpreted_as_fresh_request(self):
        orphan=request(0,7,4,3,1)
        first=request(1,7,4,2,1)[:6]
        for gap in (3,46):
            lines=[event(0,first),event(gap,orphan),event(gap+.1,words(0,7,4,350))]
            self.path.write_text("".join(json.dumps({"timestamp":when.isoformat(),"hex":msg.hex(),"connection_id":"a"*32})+"\n"
                                             for when,msg,_ in lines))
            self.assertEqual(h.analyze(self.directory,at(gap+1),heating_unit=7,meter_unit=8)["registers"],[])

    def test_backward_clock_invalidates_all_previous_stream_values_and_accepts_new_reads(self):
        frames=[event(1,request(0,7,4,3,1)),event(1.1,words(0,7,4,350)),
            event(.5,request(1,7,4,2,1),2),event(.6,words(1,7,4,300),2)]
        r=self.run_frames(frames,2)
        self.assertFalse(reg(r,7,4,3)["fresh"])
        self.assertTrue(reg(r,7,4,2)["fresh"])
        r=self.run_frames(frames+[event(.7,request(2,7,4,3,1),2),event(.8,words(2,7,4,355),2)],2)
        self.assertEqual(reg(r,7,4,3)["raw"],355)
        self.assertTrue(reg(r,7,4,3)["fresh"])

    def test_connection_change_before_historical_cutoff_even_if_frame_completes_later(self):
        req=request(0,7,4,3,1);reply=words(0,7,4,350);new=request(1,7,4,2,1)
        for t,expected in ((.2,False),(1.2,True)):
            chunks=[(0,req,"a"),(.1,reply,"a"),(t,new[:6],"b"),(t+1,new[6:],"b")]
            self.path.write_text("".join(json.dumps({"timestamp":at(s).isoformat(),"hex":raw.hex(),
                    "connection_id":conn*32})+"\n" for s,raw,conn in chunks))
            r=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
            self.assertEqual(reg(r,7,4,3)["fresh"],expected)

    def test_consecutive_malformed_rows_after_future_timestamp_do_not_change_history(self):
        chunks=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(20,request(1,7,4,2,1))]
        original="".join(json.dumps({"timestamp":when.isoformat(),"hex":raw.hex()})+"\n"
                          for when,raw,_ in chunks)
        self.path.write_text(original)
        before=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.path.write_text(original+"{broken\n{broken\n")
        after=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.assertTrue(reg(after,7,4,3)["fresh"])
        self.assertEqual(after,before)

    def test_incomplete_frame_at_reference_is_independent_of_future_bytes(self):
        chunks=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            event(.2,request(1,7,4,2,1)[:6])]
        raw="".join(json.dumps({"timestamp":when.isoformat(),"hex":msg.hex(),
             "connection_id":"a"*32})+"\n" for when,msg,_ in chunks)
        self.path.write_text(raw)
        before=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.assertFalse(reg(before,7,4,3)["fresh"])
        self.path.write_text(raw+json.dumps({"timestamp":at(1.2).isoformat(),
            "hex":request(1,7,4,2,1)[6:].hex(),"connection_id":"a"*32})+"\n")
        after=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.assertEqual(after,before)

    def test_future_row_with_valid_timestamp_but_malformed_payload_is_not_historical(self):
        rows=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350))]
        raw="".join(json.dumps({"timestamp":when.isoformat(),"hex":msg.hex()})+"\n" for when,msg,_ in rows)
        self.path.write_text(raw)
        before=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.path.write_text(raw+json.dumps({"timestamp":at(20).isoformat(),"hex":"invalid"})+"\n{bad\n")
        after=h.analyze(self.directory,at(1),heating_unit=7,meter_unit=8)
        self.assertEqual(after,before)

    def test_long_future_region_does_not_consume_historical_event_budget(self):
        from JoEnergy import modbus_timing as mt
        chunks=[event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350)),
            *[event(2+i,request(1,7,4,2,1)) for i in range(100)]]
        self.path.write_text("".join(json.dumps({"timestamp":when.isoformat(),"hex":raw.hex()})+"\n"
                                 for when,raw,_ in chunks))
        # One coalesced out-of-window marker is sufficient to stop pairing
        # if a past timestamp appears after the future block.
        marks=list(mt.parse_messages(self.directory,with_boundaries=True,fragment_gap=2,cutoff=at(1)))
        self.assertEqual(len(marks),3)
        self.assertEqual(marks[-1][1],b"")

    def test_fragment_gap_and_malformed_tail_invalidate_continuity(self):
        req=request(0,7,4,3,1);reply=words(0,7,4,350)
        for rows in ([event(0,req[:6]),event(3,req[6:]),event(3.1,reply)],
                     [event(0,req),event(.1,reply),None]):
            lines=[]
            for row in rows:
                if row is None:lines.append("{broken\n");continue
                when,msg,_=row
                lines.append(json.dumps({"timestamp":when.isoformat(),"hex":msg.hex()})+"\n")
            self.path.write_text("".join(lines))
            r=h.analyze(self.directory,at(4),heating_unit=7,meter_unit=8)
            self.assertFalse(any(x["fresh"] for x in r["registers"]))

    def test_empty_or_unpaired_capture_is_explicitly_not_data(self):
        r=h.analyze(self.directory,at(2),heating_unit=7,meter_unit=8)
        self.assertEqual(r["capture_status"],"no_capture_frames")
        r=self.run_frames([event(0,words(0,7,4,350))],1)
        self.assertEqual(r["capture_status"],"no_matched_reads")
        self.assertIsNone(r["cop"]["cop_estimate"])

    def test_cli_writes_new_private_report_and_never_overwrites(self):
        self.path.write_text("".join(json.dumps({"timestamp":when.isoformat(),"hex":msg.hex()})+"\n"
              for when,msg,_ in [event(0,request(0,7,4,3,1)),event(.1,words(0,7,4,350))]))
        target=self.directory/"report.json"
        args=[sys.executable,"-B","-m","JoEnergy.heating_capture","--source",str(self.directory),
              "--as-of",at(2).isoformat(),"--heating-unit","7","--meter-unit","8","--output",str(target)]
        r=subprocess.run(args,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        before=target.read_bytes();self.assertEqual(reg(json.loads(before),7,4,3)["value"],35)
        r=subprocess.run(args,capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0);self.assertEqual(target.read_bytes(),before)
