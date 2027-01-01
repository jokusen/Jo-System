import base64
import json
import math
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
from JoTune.jotune.analyzer import analyze_response, compare_delay
from JoTune.jotune.exporter import export_result
from JoTune.jotune.frd import load_frd
from JoTune.jotune.models import FrequencyResponse, MeasurementSummary
from JoTune.jotune.rew_client import REWClient, REWError


def setup(max_filters=8, max_cut=6):
    return {"outputs": {"HIGH": {"search_band_hz": [100, 10000], "peq_limit": 8}},
            "safety": {"max_filters": max_filters, "max_cut_db": max_cut,
                       "min_peak_prominence_db": 2.5}}


def response():
    f = np.geomspace(100, 10000, 501)
    m = 80 + 12 * np.exp(-((np.log2(f/1000))/.09)**2)
    return FrequencyResponse(f, m)


def encoded(values):
    return base64.b64encode(struct.pack(">"+"f"*len(values), *values)).decode()


class JoTuneTests(unittest.TestCase):
    def test_original_decoder_vector(self):
        x = REWClient._decode_float32_be("PgAAAD6AAAA+wAAAPwAAAA==")
        self.assertEqual(list(x), [.125,.25,.375,.5])

    def test_decoder_invalid_and_nonfinite(self):
        for s in ("!!!!", "AQ==", encoded([math.nan])):
            with self.subTest(s=s), self.assertRaises(REWError):
                REWClient._decode_float32_be(s)

    def test_file_rows_atomic_malformed_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"measure.frd"
            p.write_text("100 70 0\n200 invalid 0\n300 75 5\n")
            with self.assertRaises(ValueError):
                load_frd(p)
            p.write_text("100 70 0\n200 71\n300 75 5\n")
            fr = load_frd(p)
            self.assertEqual(len(fr.frequency_hz), 3)
            self.assertIsNone(fr.phase_deg)

    def test_nonmonotonic_and_nonfinite_response_rejected(self):
        for fr in (FrequencyResponse(np.array([1,3,2]*10), np.ones(30)),
                   FrequencyResponse(np.geomspace(100,10000,30), np.array([80.0]*29+[math.nan])),
                   FrequencyResponse(np.geomspace(100,10000,30), np.ones(29))):
            with self.subTest(fr=fr), self.assertRaises(ValueError):
                analyze_response(fr, "HIGH", setup())

    def test_peq_conservative_and_zero_limit(self):
        result = analyze_response(response(), "HIGH", setup())
        self.assertTrue(result.peq)
        self.assertTrue(all(-6 <= p.gain_db < 0 and .45 <= p.q <= 10 for p in result.peq))
        self.assertEqual(analyze_response(response(), "HIGH", setup(0)).peq, [])
        with self.assertRaises(ValueError):
            analyze_response(response(), "HIGH", setup(max_cut=-1))
        with self.assertRaises(ValueError):
            analyze_response(response(), "UNKNOWN", setup())

    def test_delay_invalid(self):
        a = MeasurementSummary("A", "a", time_of_ir_peak_seconds=0.01)
        b = MeasurementSummary("B", "b", time_of_ir_peak_seconds=0.013)
        self.assertAlmostEqual(compare_delay(a,b)[0],3.0)
        b.time_of_ir_peak_seconds=math.nan
        self.assertIsNone(compare_delay(a,b)[0])

    def test_export_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"out.json"
            res=analyze_response(response(),"HIGH",setup())
            export_result(p,res,"example")
            contents=p.read_bytes()
            self.assertFalse(json.loads(contents)["pa2_write_enabled"])
            with self.assertRaises(FileExistsError):
                export_result(p,res,"different")
            self.assertEqual(contents,p.read_bytes())

    def test_gui_invalidates_previous_measurement_on_failed_load(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoTune.jotune.selection import fetch_selected
        fake = SimpleNamespace(current_fr=response(), current_result=object(),
                               current_title="old", _clear_measurement=Mock(),
                               client=Mock(), listbox=Mock(), measurements=[MeasurementSummary("new","example")])
        fake.listbox.curselection.return_value=(0,)
        fake.client.frequency_response.side_effect=REWError("failure")
        show_error = Mock()
        fetch_selected(fake, show_error)
        fake._clear_measurement.assert_called_once_with()
        show_error.assert_called_once_with("Messung laden", "failure")

    def test_remote_endpoint_rejected(self):
        for url in ("http://example.invalid:4735","http://127.0.0.1:4735/path","http://user@127.0.0.1:4735"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                REWClient(url)

    def test_uuid_duplicate_and_axes(self):
        c=REWClient()
        with patch.object(c,"_get_json",return_value=[{"uuid":"same"},{"uuid":"same"}]):
            with self.assertRaises(REWError):
                c.measurements()
        with patch.object(c,"_get_json",return_value={"startFreq":100,"ppo":96,"magnitude":encoded([1,2]),"phase":encoded([1])}):
            with self.assertRaises(REWError):
                c.frequency_response("example")
        with patch.object(c,"_get_json",return_value={"startFreq":100,"freqStep":5,"magnitude":encoded([.1,.2])}):
            f, gd = c.group_delay("example")
            self.assertEqual(list(f),[100,105])
            self.assertAlmostEqual(float(gd[1]),.2)

    def test_rew_frequency_axis_must_be_unambiguous(self):
        c = REWClient()
        base = {"startFreq": 100, "magnitude": encoded([1, 2, 3])}
        for fields in (
            {"ppo": 96, "freqStep": 5},
            {"ppo": 96, "pointsPerOctave": 48},
            {"ppo": True},
            {"freqStep": True},
            {"ppo": 96, "freqStep": -1},
            {"ppo": -1, "freqStep": 5},
            {"ppo": 96, "freqStep": math.nan},
            {"startFreq": True, "ppo": 96},
        ):
            with self.subTest(fields=fields), patch.object(
                    c, "_get_json", return_value={**base, **fields}):
                with self.assertRaises(REWError):
                    c.frequency_response("example")
                with self.assertRaises(REWError):
                    c.group_delay("example")

    def test_rew_valid_axes_and_inactive_zero_fields(self):
        c = REWClient()
        base = {"startFreq": 100, "magnitude": encoded([1, 2, 3])}
        for fields, expected in (
            ({"ppo": 96, "freqStep": 0}, [100*2**(i/96) for i in range(3)]),
            ({"ppo": 0, "freqStep": 5}, [100, 105, 110]),
            ({"pointsPerOctave": 96}, [100*2**(i/96) for i in range(3)]),
            ({"ppo": 96, "pointsPerOctave": 96}, [100*2**(i/96) for i in range(3)]),
        ):
            with self.subTest(fields=fields), patch.object(
                    c, "_get_json", return_value={**base, **fields}):
                np.testing.assert_allclose(c.frequency_response("example").frequency_hz, expected)
                np.testing.assert_allclose(c.group_delay("example")[0], expected)

    def test_real_loopback_get_only_and_redirect_refused(self):
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                seen.append(self.path)
                if self.path.startswith("/measurements/example/frequency-response"):
                    data={"startFreq":100,"ppo":96,"magnitude":encoded([1,2]),"phase":encoded([10,20])}
                elif self.path=="/measurements":
                    data=[{"uuid":"example","title":"Synthetic measurement","timeOfIRPeakSeconds":.013}]
                else:
                    self.send_response(302);self.send_header("Location","/measurements");self.end_headers();return
                raw=json.dumps(data).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            c=REWClient(f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(c.measurements()[0].title,"Synthetic measurement")
            fr=c.frequency_response("example")
            self.assertAlmostEqual(float(fr.frequency_hz[1]),100*2**(1/96))
            self.assertEqual(list(fr.phase_deg),[10,20])
            with self.assertRaises(REWError):
                c.rew_filters("example")
            self.assertEqual(len(seen),3)
        finally:
            server.shutdown();thread.join();server.server_close()
