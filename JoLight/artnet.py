"""Original Art-Net UDP sender; packet construction uses the public codec.

Constructing an instance is explicit; nothing is sent until send() is called.
The caller owns fixture safety, the output route and blackout procedure.
"""
from __future__ import annotations
import ipaddress
import math
import socket
import threading
from .artdmx import ARTNET_PORT, ARTNET_ID, OP_DMX, PROTOCOL_VERSION, build_packet

_LOCAL = tuple(ipaddress.IPv4Network(x) for x in ("127.0.0.0/8","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))


class ArtNetSender:
    """Original one-datagram Art-Net output backend, no automatic discovery.

    Universe is the zero-based Art-Net port-address. Loopback can be used
    with an explicitly configured QLC+ bridge. Remote destinations must be
    numeric private IPv4 addresses; broadcast requires explicit opt-in.
    """

    def __init__(self,target_ip: str="127.0.0.1",port: int=ARTNET_PORT,
                 universe: int=0,fps: float=30.0,*,allow_broadcast: bool=False):
        if not isinstance(target_ip,str) or type(allow_broadcast) is not bool:
            raise ValueError("explicit IPv4 destination required")
        address=ipaddress.IPv4Address(target_ip)
        if not any(address in net for net in _LOCAL) and not (allow_broadcast and str(address)=="255.255.255.255"):
            raise ValueError("private or explicitly enabled local broadcast destination required")
        if type(port) is not int or not 1<=port<=65535:
            raise ValueError("invalid UDP port")
        if type(fps) not in (int,float) or not math.isfinite(fps) or fps<=0:
            raise ValueError("invalid frame rate")
        build_packet(b"",universe,1)  # Validate universe without sending.
        self._target_ip=str(address)
        self._port=port
        self._universe=universe
        self.fps=float(fps)
        self._sequence=1
        self._lock=threading.Lock()
        self._sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self._closed=False
        try:
            self._sock.settimeout(1.0)
            if allow_broadcast:
                self._sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
        except OSError:
            self._sock.close()
            raise

    @property
    def target_ip(self):return self._target_ip

    @property
    def port(self):return self._port

    @property
    def universe(self):return self._universe

    build_packet=staticmethod(build_packet)

    def send(self,dmx: bytes|bytearray) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Art-Net sender closed")
            packet=self.build_packet(dmx,self.universe,self._sequence)
            if self._sock.sendto(packet,(self.target_ip,self.port))!=len(packet):
                raise OSError("incomplete Art-Net datagram")
            self._sequence=self._sequence%255+1

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed=True
                self._sock.close()
