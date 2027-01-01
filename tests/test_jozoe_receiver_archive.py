# SPDX-License-Identifier: EUPL-1.2
import csv
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, HTTPServer
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"JoZoe-RDKS"))
try:
    import receiver_archive as a
except ImportError:
    a=None
finally:
    sys.path.pop(0)

def status(count=1,uptime=100):
    return {"name":"JoZoe-RDKS","uptime_seconds":uptime,"rx_decoded_total":count,
            "ota_test_id":"synthetic","private_address":"not exported"}
def rx(count=1,ring=None):
    return {"decoded_messages_total":count,"tpms_messages":ring if ring is not None else
            [{"model":"Renault-0435R","id":"010101","pressure_kPa":220,"temperature_C":21}]}
def signal(count=1):
    return {"kind":"passive_rf_pattern_diagnostics","accepted_trains_total":count,"recent":[],"groups":[]}
def fetcher(st,rr,ss):
    return {"/status":st,"/rx":rr,"/signals":ss}.__getitem__

class ReceiverArchive(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(a,"original receiver archive workflow missing")
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_change_only_and_reset(self):
        c=a.Collector()
        first=c.poll(fetcher(status(),rx(),signal()),"2020-01-01T00:00:00+00:00")
        self.assertEqual([x["kind"] for x in first],["status_snapshot","rx_snapshot","signal_snapshot"])
        self.assertNotIn("private_address",first[0]["data"])
        self.assertEqual(c.poll(fetcher(status(),rx(),signal()),"2020-01-01T00:00:01+00:00"),[])
        rows=c.poll(fetcher(status(8),rx(8),signal()),"2020-01-01T00:00:02+00:00")
        rec=next(x for x in rows if x["kind"]=="rx_snapshot")["data"]
        self.assertEqual(rec["new_decodes_since_last_poll"],7)
        self.assertTrue(rec["ring_may_have_rolled_over"])
        rows=c.poll(fetcher(status(9,1),rx(9),signal()),"2020-01-01T00:00:03+00:00")
        rec=next(x for x in rows if x["kind"]=="rx_snapshot")["data"]
        self.assertIsNone(rec["new_decodes_since_last_poll"])

    def test_status_counter_reset_invalidates_delta_even_when_rx_grew(self):
        c=a.Collector()
        c.poll(fetcher(status(80),rx(80),signal()),"2020-01-01T00:00:00+00:00")
        rows=c.poll(fetcher(status(1),rx(81),signal()),"2020-01-01T00:00:03+00:00")
        self.assertIsNone(next(x for x in rows if x["kind"]=="rx_snapshot")["data"]["new_decodes_since_last_poll"])

    def test_quiet_receiver_diagnostic_changes_are_preserved(self):
        c=a.Collector()
        first_status=status() | {"rx_queue_drops":0,"flightlog_write_errors":0}
        first_rx=rx(ring=[]) | {"raw_signal_count_window":10,
            "unparsed_signal_count_window":3,"queue_drops":0}
        c.poll(fetcher(first_status,first_rx,signal()),"2020-01-01T00:00:00+00:00")
        # No decoded messages, but real firmware window and error counters move.
        new_status=first_status | {"rx_queue_drops":1,"flightlog_write_errors":2}
        new_rx=first_rx | {"raw_signal_count_window":20,
            "unparsed_signal_count_window":8,"queue_drops":1}
        rows=c.poll(fetcher(new_status,new_rx,signal()),"2020-01-01T00:00:02+00:00")
        self.assertEqual([r["kind"] for r in rows],["status_snapshot","rx_diagnostic_snapshot"])
        self.assertEqual(rows[0]["data"]["flightlog_write_errors"],2)
        self.assertEqual(rows[1]["data"]["raw_signal_count_window"],20)
        self.assertEqual(rows[1]["data"]["unparsed_signal_count_window"],8)
        self.assertNotIn("tpms_messages",rows[1]["data"])
        self.assertEqual(c.poll(fetcher(new_status,new_rx,signal()),"2020-01-01T00:00:04+00:00"),[])
        # These window counters reset after batches; a window reset is not
        # itself a receiver reboot or loss of the decoded-counter baseline.
        reset_rx=new_rx | {"raw_signal_count_window":0,"unparsed_signal_count_window":0}
        rows=c.poll(fetcher(new_status,reset_rx,signal()),"2020-01-01T00:00:06+00:00")
        self.assertEqual(rows[0]["kind"],"rx_diagnostic_snapshot")
        self.assertEqual(rows[0]["data"]["raw_signal_count_window"],0)
        rows=c.poll(fetcher(status(2),rx(2),signal()),"2020-01-01T00:00:08+00:00")
        record=next(r for r in rows if r["kind"]=="rx_snapshot")
        self.assertEqual(record["data"]["new_decodes_since_last_poll"],1)

    def test_diagnostic_only_rows_do_not_duplicate_sensor_observations(self):
        c=a.Collector()
        initial=rx() | {"raw_signal_count_window":0}
        records=c.poll(fetcher(status(),initial,signal()),"2020-01-01T00:00:00+00:00")
        records+=c.poll(fetcher(status(),initial | {"raw_signal_count_window":2},signal()),
                        "2020-01-01T00:00:02+00:00")
        self.assertEqual(records[-1]["kind"],"rx_diagnostic_snapshot")
        p=self.root/"quiet.jsonl"
        p.write_text("\n".join(map(json.dumps,records))+"\n")
        report=a.analyze([p])
        self.assertEqual(report["snapshots"],1)
        self.assertEqual(report["ring_appearances"],1)

    def test_receiver_ring_bound_and_boolean_counts(self):
        c=a.Collector()
        for bad in (rx(True),rx(1,[{}]*6)):
            with self.assertRaises(ValueError):
                c.poll(fetcher(status(),bad,signal()),"2020-01-01T00:00:00+00:00")
        with self.assertRaises(ValueError):a._json(b'{"x":1e999}')
        with self.assertRaises(ValueError):a._json(b'{"x":1,"x":2}')

    def test_invalid_identity_is_rejected_before_other_reads(self):
        c=a.Collector();calls=[]
        def fetch(path):
            calls.append(path);return {"name":"different"}
        with self.assertRaises(ValueError):c.poll(fetch,"2020-01-01T00:00:00+00:00")
        self.assertEqual(calls,["/status"])

    def test_incomplete_round_clears_delta_on_next_success(self):
        c=a.Collector()
        c.poll(fetcher(status(),rx(),signal()),"2020-01-01T00:00:00+00:00")
        def broken(path):
            if path=="/signals":raise OSError("private")
            return fetcher(status(3),rx(3),signal())(path)
        with self.assertRaises(OSError):c.poll(broken,"2020-01-01T00:00:01+00:00")
        rows=c.poll(fetcher(status(5),rx(5),signal()),"2020-01-01T00:00:02+00:00")
        self.assertIsNone(next(x for x in rows if x["kind"]=="rx_snapshot")["data"]["new_decodes_since_last_poll"])

    def test_all_models_and_ring_observations_not_transmissions(self):
        path=self.root/"one.jsonl"; copy=self.root/"same.jsonl"
        row={"observed_at":"2020-01-01T00:00:02+00:00","kind":"rx_snapshot","data":{"receiver":rx(ring=[
            {"model":"Renault-0435R","id":"010101","pressure_kPa":220,"temperature_C":21},
            {"model":"Renault-0435R","id":"010101","pressure_kPa":221,"temperature_C":21},
            {"model":"Truck","id":"=FORMULA","pressure_kPa":50},
            {"model":"BMW","id":"synthetic","pressure_kPa":True}])}}
        other={"observed_at":"2020-01-01T00:00:01+00:00","kind":"rx_snapshot","data":{"receiver":rx(ring=[
            {"model":"Renault-0435R","id":"010101","pressure_kPa":210}])}}
        path.write_text("\n".join(map(json.dumps,[row,other]))+"\n")
        copy.write_bytes(path.read_bytes())
        report=a.analyze([path,copy]);self.assertEqual(report["snapshots"],2)
        self.assertFalse(report["unique_rf_transmissions_verified"])
        records={r["protocol"]:r for r in report["sensors"]}
        ren=records["Renault-0435R"]
        self.assertEqual((ren["ring_appearances"],ren["snapshots_seen"]),(3,2))
        self.assertEqual(ren["pressure_kPa"],221)
        self.assertIn("407000435R",ren["protocol_family"])
        self.assertIn("auffällig",records["Truck"]["plausibility"])
        self.assertEqual(records["BMW"]["plausibility"],"nicht prüfbar")
        target=self.root/"report.csv";a.write_csv(report,target)
        with target.open(encoding="utf-8-sig",newline="") as f: rows=list(csv.DictReader(f,delimiter=";"))
        self.assertEqual(next(r for r in rows if r["protocol"]=="Truck")["sensor_id"],"'=FORMULA")
        with self.assertRaises(FileExistsError):a.write_csv(report,target)

    def test_numeric_decoder_ids_and_zero_are_not_lost(self):
        rows=[{"model":"BMW","id":123,"pressure_kPa":250},{"model":"Toyota","id":0,"pressure_kPa":230},
              {"model":"Ford","id":True,"sensor_id":"valid","pressure_kPa":220}]
        self.assertEqual(a.classify(rows)["Toyota"]["ids_in_ring"],["0"])
        p=self.root/"numeric.jsonl"
        p.write_text(json.dumps({"observed_at":"2020-01-01T00:00:00+00:00","kind":"rx_snapshot",
            "data":{"receiver":rx(ring=rows)}})+"\n")
        self.assertEqual({r["sensor_id"] for r in a.analyze([p])["sensors"]},{"123","0","valid"})

    def test_strict_archive_input(self):
        p=self.root/"bad.jsonl";p.write_text('{"kind":"rx_snapshot","kind":"other"}\n')
        with self.assertRaises(ValueError):a.analyze([p])
        p.write_text('{"kind":"rx_snapshot","observed_at":"2020-01-01","data":{}}\n')
        with self.assertRaises(ValueError):a.analyze([p])

    def test_real_loopback_capture_and_exclusive_output(self):
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                result=fetcher(status(),rx(),signal())(self.path)
                raw=json.dumps(result).encode();self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
            def log_message(self,*args):pass
        server=HTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(thread.join,2);self.addCleanup(server.shutdown)
        target=self.root/"archive.jsonl";url=f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(a.capture(url,target)["successful_polls"],1)
        self.assertEqual(calls,["/status","/rx","/signals"])
        self.assertEqual(a.analyze([target])["snapshots"],1)
        before=target.read_bytes()
        with self.assertRaises(FileExistsError):a.capture(url,target)
        self.assertEqual(target.read_bytes(),before)
        self.assertEqual(len(calls),3)
        with self.assertRaises(ValueError):a.capture("http://user:pass@127.0.0.1",self.root/"another.jsonl")
