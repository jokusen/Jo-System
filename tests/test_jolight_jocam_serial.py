import base64
import json
from collections import deque
import unittest
from JoLight.jocam_serial import SSCMASerialTransport, StockKiCamTransport, JoCamTimeout
from JoLight.jocam_protocol import JoCamError, JoCamProtocolError

ID="synthetic-stock"
ROLE="kicam_left"
JPEG=b"\xff\xd8synthetic\xff\xd9"


def event(name,data,code=0,kind=0):
    return json.dumps({"type":kind,"name":name,"code":code,"data":data}).encode()+b"\n"


class Serial:
    def __init__(self):
        self.commands=[]; self.pending=deque(); self.closed=False
        self.responses={"AT+ID?":[event("ID?", ID)],
                        "AT+VER?":[event("VER?",{"hardware":"demo"})],
                        "AT+SENSORS?":[event("SENSORS?",[{"id":1}])],
                        "AT+SENSOR?":[event("SENSOR?",{"id":1})],
                        "AT+SAMPLE=1":[event("SAMPLE",{"image":base64.b64encode(JPEG).decode(),"resolution":[16,16]},kind=1)]}
    def reset_input_buffer(self): self.pending.clear()
    def write(self, data):
        command=data.decode().strip()
        self.commands.append(command)
        self.pending.extend(self.responses.get(command,[]))
        return len(data)
    def read_until(self, expected, size):
        if self.pending: return self.pending.popleft()
        return b""
    def close(self): self.closed=True


class SerialTests(unittest.TestCase):
    def setUp(self):
        self.serial=Serial()
        self.transport=SSCMASerialTransport("COM99",serial_factory=lambda **kw:self.serial,ready_timeout=0)
        self.addCleanup(self.transport.close)

    def test_exact_allowed_commands_and_fragmented_line(self):
        raw=event("ID?",ID)
        self.serial.responses["AT+ID?"]=[raw[:10],raw[10:]]
        tx=self.transport.transact("AT+ID?")
        self.assertEqual(tx.successful("ID?").data,ID)
        self.assertEqual(self.serial.commands,["AT+ID?"])
        with self.assertRaises(JoCamError): self.transport.transact("AT+RESET")
        self.assertEqual(self.serial.commands,["AT+ID?"])

    def test_timeout_disables_further_transactions(self):
        self.serial.responses["AT+ID?"]=[]
        with self.assertRaises(JoCamTimeout): self.transport.transact("AT+ID?",.1)
        with self.assertRaises(JoCamError): self.transport.transact("AT+ID?")
        self.assertEqual(self.serial.commands,["AT+ID?"])

    def test_duplicate_matching_response_rejected(self):
        self.serial.responses["AT+ID?"]=[event("ID?",ID),event("ID?",ID)]
        with self.assertRaises(JoCamProtocolError): self.transport.transact("AT+ID?")

    def test_error_from_command_during_drain_rejected(self):
        self.serial.responses["AT+SAMPLE=1"].append(event("SAMPLE",{},code=5))
        with self.assertRaises(JoCamProtocolError): self.transport.transact("AT+SAMPLE=1")

    def test_closed_transport_not_used(self):
        self.transport.close()
        with self.assertRaises(JoCamError): self.transport.transact("AT+ID?")
        self.assertEqual(self.serial.commands,[])

    def test_validated_stock_frame_bracketed(self):
        camera=StockKiCamTransport(self.transport,ID,ROLE)
        frame=camera.snapshot()
        self.assertEqual(self.serial.commands,["AT+ID?","AT+SAMPLE=1","AT+ID?"])
        self.assertEqual(frame.jpeg,JPEG)
        self.assertFalse(frame.device_authenticated)
        self.assertFalse(frame.frame_identity_reported)

    def test_wrong_identity_no_capture(self):
        self.serial.responses["AT+ID?"]=[event("ID?","wrong")]
        camera=StockKiCamTransport(self.transport,ID,ROLE)
        with self.assertRaises(JoCamProtocolError): camera.snapshot()
        self.assertEqual(self.serial.commands,["AT+ID?"])

    def test_identity_change_after_frame_rejected(self):
        original=self.serial.write
        def changed(data):
            n=original(data)
            if data.startswith(b"AT+SAMPLE"):
                self.serial.responses["AT+ID?"]=[event("ID?","wrong")]
            return n
        self.serial.write=changed
        camera=StockKiCamTransport(self.transport,ID,ROLE)
        with self.assertRaises(JoCamProtocolError): camera.snapshot()
        self.assertEqual(self.serial.commands,["AT+ID?","AT+SAMPLE=1","AT+ID?"])

    def test_invalid_frame_resolution_rejected(self):
        self.serial.responses["AT+SAMPLE=1"]=[event("SAMPLE",{"image":base64.b64encode(JPEG).decode(),"resolution":[True,16]},kind=1)]
        with self.assertRaises(JoCamProtocolError): StockKiCamTransport(self.transport,ID,ROLE).snapshot()

    def test_capability_report_is_private_and_bracketed(self):
        result=StockKiCamTransport(self.transport,ID,ROLE).capabilities()
        self.assertEqual(result["device_id"],ID)
        self.assertEqual(result["version"]["hardware"],"demo")
        self.assertEqual(self.serial.commands,["AT+ID?","AT+VER?","AT+SENSORS?","AT+SENSOR?","AT+ID?"])

    def test_invalid_port_or_timeout_rejected_before_io(self):
        for port in ("http://example.org","socket://localhost:123","/tmp/file"):
            with self.assertRaises(ValueError):
                SSCMASerialTransport(port,serial_factory=lambda **kw:self.fail("opened"))
        with self.assertRaises(ValueError): self.transport.transact("AT+ID?",float("nan"))
        self.assertEqual(self.serial.commands,[])

    def test_short_write_rejected(self):
        self.serial.write=lambda data:len(data)-1
        with self.assertRaises(JoCamError): self.transport.transact("AT+ID?")


class PseudoTerminalTests(unittest.TestCase):
    def test_pyserial_roundtrip_on_local_pseudoterminal(self):
        import importlib.util
        import os
        import select
        import threading
        if not hasattr(os, "openpty") or importlib.util.find_spec("serial") is None:
            self.skipTest("local pseudo-terminal or optional pyserial unavailable")
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        received = []
        stop = threading.Event()

        def mock_camera():
            buffer = b""
            while not stop.is_set():
                ready, _, _ = select.select([master], [], [], .1)
                if not ready:
                    continue
                buffer += os.read(master, 4096)
                if b"\n" in buffer:
                    received.append(buffer)
                    os.write(master, event("ID?", ID))
                    return

        worker = threading.Thread(target=mock_camera,daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(stop.set)
        with_transport = SSCMASerialTransport(os.ttyname(slave),ready_timeout=0)
        self.addCleanup(with_transport.close)
        self.assertEqual(with_transport.transact("AT+ID?", 2).successful("ID?").data, ID)
        self.assertEqual(received,[b"AT+ID?\r\n"])
