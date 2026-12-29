"""Original discovery/sender adapter tests. Every network operation is mocked."""
import json
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from JoLight import sony_camera as sony, calcam, network_camera as onvif, artnet, artdmx
from JoLight.lab_passive_dmx_usb import inspect_passive_dmx_usb

LOCAL="192.168.50.20"
PEER="192.168.50.30"


class Datagram:
    def __init__(self, packets=()):
        self.packets=list(packets)
        self.sent=[]
        self.bound=None
        self.options=[]
        self.closed=False

    def setsockopt(self,*args):self.options.append(args)
    def settimeout(self,*args):pass
    def setblocking(self,*args):pass
    def bind(self,value):self.bound=value
    def sendto(self,packet,address):
        self.sent.append((packet,address))
        return len(packet)
    def recvfrom(self,size):
        if not self.packets: raise socket.timeout()
        payload,peer=self.packets.pop(0)
        return payload[:size],(peer,1900)
    def close(self):self.closed=True


def sony_definition(action):
    return f"<root><X_ScalarWebAPI_Service><X_ScalarWebAPI_ServiceType>camera</X_ScalarWebAPI_ServiceType><X_ScalarWebAPI_ActionList_URL>{action}</X_ScalarWebAPI_ActionList_URL></X_ScalarWebAPI_Service></root>".encode()


def onvif_reply(endpoint,relation=None):
    ns=onvif.NS
    tag=f"<a:RelatesTo>{relation}</a:RelatesTo>" if relation else ""
    return f'<s:Envelope xmlns:s="{ns["s"]}" xmlns:a="{ns["a"]}" xmlns:d="{ns["d"]}"><s:Header>{tag}</s:Header><s:Body><d:ProbeMatches><d:ProbeMatch><d:XAddrs>{endpoint}</d:XAddrs><d:Scopes>onvif://www.onvif.org/name/Synthetic</d:Scopes></d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>'.encode()


class DiscoveryTests(unittest.TestCase):
    def test_windows_interface_inventory(self):
        rows=sony._parse_windows_ipconfig("Ethernet-Adapter Test:\n IPv4-Adresse . . . : 192.168.50.20\n IPv4-Adresse . . . : 127.0.0.1\n")
        self.assertEqual([x.ipv4 for x in rows],[LOCAL])

    def test_linux_interface_inventory_no_dns(self):
        response=SimpleNamespace(returncode=0,stdout=json.dumps([{"ifname":"synthetic","addr_info":[{"family":"inet","local":LOCAL},{"family":"inet","local":"8.8.8.8"}]}]))
        with patch.object(sony.os,"name","posix"),patch.object(sony.subprocess,"run",return_value=response) as run,patch.object(sony.socket,"getaddrinfo",side_effect=AssertionError):
            self.assertEqual(sony.list_local_ipv4_interfaces()[0].ipv4,LOCAL)
        self.assertEqual(run.call_args.args[0],["ip","-j","address","show"])

    def test_sony_manual_action_base(self):
        self.assertEqual(sony.manual_endpoint_candidates(f"http://{PEER}:8080/sony/"),[f"http://{PEER}:8080/sony/camera"])

    def test_sony_peer_mismatch_no_http(self):
        with patch.object(sony.http.client,"HTTPConnection",side_effect=AssertionError):
            result=sony._camera_service_from_definition("http://8.8.8.8/evil",peer=PEER)
        self.assertIsNone(result)

    def test_sony_definition_cannot_redirect(self):
        self.assertIsNone(sony._service_endpoint(sony_definition("http://192.168.50.31:8080/sony"),PEER))
        self.assertIsNone(sony._service_endpoint(b"<!DOCTYPE root>"+sony_definition(f"http://{PEER}:8080/sony"),PEER))
        self.assertEqual(sony._service_endpoint(sony_definition(f"http://{PEER}:8080/sony"),PEER),f"http://{PEER}:8080/sony/camera")

    def test_sony_rejects_ambiguous_ssdp_location(self):
        self.assertIsNone(sony._location_from_ssdp(b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.50.30/a\r\nLOCATION: http://192.168.50.30/b\r\n\r\n"))

    def test_sony_discovery_bound_to_adapter_and_peer(self):
        reply=f"HTTP/1.1 200 OK\r\nLOCATION: http://{PEER}:8080/desc.xml\r\n\r\n".encode()
        sock=Datagram([(reply,PEER)])
        response=MagicMock(status=200)
        response.read1.side_effect=[sony_definition(f"http://{PEER}:8080/sony"),b""]
        conn=MagicMock()
        conn.getresponse.return_value=response
        with patch.object(sony,"list_local_ipv4_interfaces",return_value=[sony.NetworkInterface("synthetic",LOCAL)]),patch.object(sony.socket,"socket",return_value=sock),patch.object(sony.select,"select",return_value=([sock],[],[])),patch.object(sony.http.client,"HTTPConnection",return_value=conn) as http:
            result=sony.discover_sony_camera_details()
        self.assertEqual(result.endpoint,f"http://{PEER}:8080/sony/camera")
        self.assertEqual(result.interface_ip,LOCAL)
        self.assertEqual(sock.bound,(LOCAL,0))
        self.assertTrue(sock.closed)
        self.assertEqual(http.call_args.args[:2],(PEER,8080))
        self.assertEqual(conn.request.call_args.args[:2],("GET","/desc.xml"))

    def test_calcam_reply_cannot_select_another_address(self):
        valid=json.dumps({"protocol":"jolight-calcam-v1","ip":PEER,"name":"Virtual camera"}).encode()
        self.assertEqual(calcam._parse_discovery_reply(valid,PEER,LOCAL).host,PEER)
        bad=[b"[]",b'{"protocol":"jolight-calcam-v1","ip":"8.8.8.8"}',b'{"protocol":"bad","protocol":"jolight-calcam-v1"}']
        for raw in bad:
            self.assertIsNone(calcam._parse_discovery_reply(raw,PEER,LOCAL))

    def test_calcam_actual_discovery_flow_uses_fake_socket(self):
        reply=json.dumps({"protocol":"jolight-calcam-v1","ip":PEER}).encode()
        sock=Datagram([(reply,PEER)])
        with patch.object(calcam.socket,"socket",return_value=sock):
            devices=calcam.discover_calcams(interface_ips=[LOCAL])
        self.assertEqual([d.host for d in devices],[PEER])
        self.assertEqual(sock.bound,(LOCAL,0))
        self.assertEqual(sock.sent,[(calcam.DISCOVERY_REQUEST,("255.255.255.255",38741))])
        self.assertTrue(sock.closed)

    def test_calcam_same_ip_on_distinct_adapters_stays_distinct(self):
        reply=json.dumps({"protocol":"jolight-calcam-v1","ip":PEER}).encode()
        sockets=[Datagram([(reply,PEER)]),Datagram([(reply,PEER)])]
        with patch.object(calcam.socket,"socket",side_effect=sockets):
            devices=calcam.discover_calcams(interface_ips=[LOCAL,"192.168.51.20"])
        self.assertEqual({d.interface_ip for d in devices},{LOCAL,"192.168.51.20"})
        self.assertEqual(len(devices),2)

    def test_onvif_probe_uses_ws_discovery_addressing(self):
        import xml.etree.ElementTree as ET
        tree=ET.fromstring(onvif._probe_message("uuid:synthetic"))
        header=tree.find("{"+onvif.NS["s"]+"}Header")
        for field in ("MessageID","To","Action"):
            self.assertIsNotNone(header.find("{"+onvif.NS["wsadis"]+"}"+field))
            self.assertIsNone(header.find("{"+onvif.NS["a"]+"}"+field))

    def test_onvif_discovery_ignores_foreign_address_and_wrong_relation(self):
        endpoint=f"http://{PEER}/onvif/device_service"
        result=onvif._parse_probe_response(onvif_reply(endpoint,"uuid:same"),LOCAL,peer=PEER,expected_message_id="uuid:same")
        self.assertEqual(result[0].device_service,endpoint)
        self.assertEqual(result[0].interface_ip,LOCAL)
        self.assertEqual(onvif._parse_probe_response(onvif_reply(endpoint,"uuid:different"),LOCAL,peer=PEER,expected_message_id="uuid:same"),[])
        self.assertEqual(onvif._parse_probe_response(onvif_reply(endpoint),LOCAL,peer=PEER,expected_message_id="uuid:same"),[])
        self.assertEqual(onvif._parse_probe_response(onvif_reply("http://8.8.8.8/onvif"),LOCAL,peer=PEER),[])
        self.assertEqual(onvif._parse_probe_response(onvif_reply("http://username:secret@192.168.50.30/onvif"),LOCAL,peer=PEER),[])

    def test_onvif_bound_discovery(self):
        endpoint=f"http://{PEER}/onvif/device_service"
        sock=Datagram([(onvif_reply(endpoint,"uuid:synthetic"),PEER)])
        with patch.object(onvif.socket,"socket",return_value=sock),patch.object(onvif.uuid,"uuid4",return_value="synthetic"):
            devices=onvif.discover_onvif_devices(interface_ips=[LOCAL])
        self.assertEqual(devices[0].device_service,endpoint)
        self.assertEqual(sock.bound,(LOCAL,0))
        self.assertEqual(sock.sent[0][1],(onvif.WS_DISCOVERY_ADDR,onvif.WS_DISCOVERY_PORT))
        self.assertTrue(sock.closed)

    def test_onvif_same_ip_on_distinct_adapters_stays_distinct(self):
        endpoint=f"http://{PEER}/onvif/device_service"
        sockets=[Datagram([(onvif_reply(endpoint,"uuid:one"),PEER)]),Datagram([(onvif_reply(endpoint,"uuid:two"),PEER)])]
        with patch.object(onvif.socket,"socket",side_effect=sockets),patch.object(onvif.uuid,"uuid4",side_effect=["one","two"]):
            devices=onvif.discover_onvif_devices(interface_ips=[LOCAL,"192.168.51.20"])
        self.assertEqual({d.interface_ip for d in devices},{LOCAL,"192.168.51.20"})
        self.assertEqual(len(devices),2)

    def test_no_wildcard_or_invalid_timeout(self):
        with patch.object(calcam.socket,"socket",side_effect=AssertionError):
            self.assertEqual(calcam.discover_calcams(interface_ips=[]),[])
            self.assertEqual(onvif.discover_onvif_devices(interface_ips=["8.8.8.8"]),[])
            with self.assertRaises(ValueError):
                calcam.discover_calcams(timeout=float("inf"))
            with self.assertRaises(ValueError):
                sony.discover_sony_camera_details(timeout=True)


class ArtNetAndUsbTests(unittest.TestCase):
    def test_artnet_sender_uses_exact_codec_and_sequence_wrap(self):
        fake=Datagram()
        with patch.object(artnet.socket,"socket",return_value=fake):
            sender=artnet.ArtNetSender(LOCAL,universe=3)
            sender._sequence=255
            sender.send(bytes([1,2,3]))
            sender.send(b"hi")
            sender.close()
            sender.close()
        self.assertEqual(fake.sent[0],(artdmx.build_packet(bytes([1,2,3]),3,255),(LOCAL,6454)))
        self.assertEqual(artdmx.decode_packet(fake.sent[1][0]).sequence,1)
        self.assertTrue(fake.closed)
        with self.assertRaises(RuntimeError):sender.send(b"hi")

    def test_invalid_destination_or_frame_fails_without_send(self):
        fake=Datagram()
        with patch.object(artnet.socket,"socket",return_value=fake) as factory:
            for dest in ("example.invalid","8.8.8.8","255.255.255.255"):
                with self.assertRaises(ValueError):artnet.ArtNetSender(dest)
            factory.assert_not_called()
            sender=artnet.ArtNetSender(LOCAL)
            with self.assertRaises(ValueError):sender.send(bytes(513))
            self.assertEqual(fake.sent,[])
            sender.close()

    def test_sender_route_cannot_be_changed_after_validation(self):
        fake=Datagram()
        with patch.object(artnet.socket,"socket",return_value=fake):
            sender=artnet.ArtNetSender(LOCAL,universe=3)
            for name,value in (("target_ip","8.8.8.8"),("port",0),("universe",32768)):
                with self.assertRaises(AttributeError):
                    setattr(sender,name,value)
            sender.close()

    def test_failed_send_does_not_consume_sequence(self):
        fake=MagicMock()
        fake.sendto.return_value=0
        with patch.object(artnet.socket,"socket",return_value=fake):
            sender=artnet.ArtNetSender(LOCAL)
            with self.assertRaises(OSError):sender.send(b"hi")
            self.assertEqual(sender._sequence,1)
            sender.close()

    def test_passive_usb_only_matching_unique_descriptor(self):
        port=SimpleNamespace(vid=0x0403,pid=0x6001,serial_number="synthetic",device="virtual")
        result=inspect_passive_dmx_usb("synthetic",ports_provider=lambda:[port])
        self.assertTrue(result.ready)
        self.assertFalse(result.details["serial_port_opened"])
        self.assertFalse(result.details["dmx_bridge_proven"])
        self.assertFalse(inspect_passive_dmx_usb("synthetic",ports_provider=lambda:[port,port]).ready)
