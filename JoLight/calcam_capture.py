"""Original CalCam live preview and explicitly requested measurement controls.

Uses the existing finite HTTP/JPEG reader; no network access at import, no
automatic provisioning, restart, camera discovery or lighting command.
"""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address
import json
import threading
from urllib.parse import urlsplit, urlencode, parse_qsl

from .calcam_http import CalCamReader, CalCamError, MAX_STATUS
from .jocam_protocol import _unique_pairs, _invalid_constant, _finite_float
from .camera_capture import local_camera_identity, LatestFrame, decode_jpeg, camera_available

_NUMERIC = {"quality": (0,63), "aec": (0,1), "agc": (0,1), "awb": (0,1),
            "awb_gain": (0,1), "aec_value": (0,1200), "exposure": (0,1200),
            "agc_gain": (0,30), "gain": (0,30)}
_AUTOMATIC = ("aec","agc","awb","awb_gain")


def _control_value(var, value):
    if var == "mode" and type(value) is str and value in ("preview", "research"):
        return value
    if var == "framesize" and type(value) is str and value in ("VGA", "SVGA"):
        return value
    if type(var) is str and var in _NUMERIC and type(value) is int:
        lo, hi = _NUMERIC[var]
        if lo <= value <= hi:
            return value
    raise ValueError("unsupported CalCam control or value")


def _control_path(var, value):
    return "/api/v1/control?" + urlencode({"var": var, "val": _control_value(var,value)})


def _control_route(method, path):
    if method == "POST" and path in ("/api/v1/calbox/lock","/api/v1/calbox/auto"):
        return
    if method == "GET" and type(path) is str and path.startswith("/api/v1/control?"):
        try:
            fields = parse_qsl(path.split("?",1)[1], strict_parsing=True)
            if len(fields) == 2 and fields[0][0] == "var" and fields[1][0] == "val":
                var, value = fields[0][1], fields[1][1]
                if var in _NUMERIC:
                    value = int(value)
                if _control_path(var,value) == path:
                    return
        except (ValueError,TypeError):
            pass
    raise ValueError("unsupported CalCam control route")


def _same_numeric(status, key, expected):
    return type(status.get(key)) is int and status[key] == expected


def _check_effective(status, var, value):
    if var in ("mode","framesize"):
        mode = value if var=="mode" else ("research" if value=="SVGA" else "preview")
        width,height = (800,600) if mode=="research" else (640,480)
        return (status.get("mode")==mode and _same_numeric(status,"width",width)
                and _same_numeric(status,"height",height))
    if var in ("aec_value","exposure"):
        return all(_same_numeric(status,k,value) for k in ("aec_value","exposure"))
    if var in ("agc_gain","gain"):
        return all(_same_numeric(status,k,value) for k in ("agc_gain","gain"))
    return _same_numeric(status, "jpeg_quality" if var=="quality" else var, value)


class CalCamController(CalCamReader):
    """Fixed local camera routes and exact readback. Explicit calls only."""
    def _control_json(self, method, path):
        _control_route(method,path)
        conn = HTTPConnection(self._host,self._status_port,timeout=self._timeout)
        try:
            conn.request(method,path,headers={"Connection":"close"},
                         body=b"" if method=="POST" else None)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise CalCamError("CalCam control rejected or unconfirmed")
                raw=b"".join(self._chunks(response,MAX_STATUS,finite=True))
            result=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs,
                              parse_constant=_invalid_constant,parse_float=_finite_float)
            if type(result) is not dict:
                raise CalCamError("invalid CalCam control reply")
            return result
        except (OSError,HTTPException,ValueError,RecursionError):
            raise CalCamError("CalCam control outcome unconfirmed") from None
        finally:
            conn.close()

    def _apply(self,method,path):
        result=self._control_json(method,path)
        if type(result) is not dict or result.get("ok") is not True:
            raise CalCamError("CalCam did not confirm the requested control")
        return self.read_status()

    def set_control(self,var,value):
        path=_control_path(var,value)
        status=self._apply("GET",path)
        if not _check_effective(status,var,value):
            raise CalCamError("CalCam control readback differs")
        return {**status,"ok":True}

    def _set_automatic(self, enabled):
        status=self._apply("POST","/api/v1/calbox/auto" if enabled else "/api/v1/calbox/lock")
        if not all(_same_numeric(status,k,int(enabled)) for k in _AUTOMATIC):
            raise CalCamError("CalCam automatic-state readback differs")
        if not enabled and (status.get("camera_ready") is not True
                            or status.get("fresh_lock_required") is not False):
            raise CalCamError("CalCam measurement lock is not ready")
        return {**status,"ok":True}

    def lock_measurement(self):
        return self._set_automatic(False)

    def enable_auto(self):
        return self._set_automatic(True)


def _calcam_route(value):
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("explicit local CalCam IPv4 required")
    if "://" not in value:
        return str(IPv4Address(value)),80
    if any(ord(c)<=32 or ord(c)>=127 for c in value) or "\\" in value:
        raise ValueError("invalid CalCam address")
    u=urlsplit(value)
    if (u.scheme!="http" or u.username is not None or u.password is not None
            or u.query or u.fragment or u.path not in ("","/","/api/v1/status")
            or u.netloc.endswith(":")):
        raise ValueError("explicit local HTTP CalCam status address required")
    return str(IPv4Address(u.hostname)),u.port if u.port is not None else 80


def make_controller(value,timeout=2.0):
    host,port=_calcam_route(value)
    return CalCamController(host,status_port=port,timeout=timeout)


class CalCamStream:
    """OpenCV-style preview from finite, serialized requests.

    Latest-frame publication happens in one worker only while explicitly open.
    A failed or uncertain write clears and blocks preview until an explicit
    verified measurement recovery, never a silently successful stale frame.
    """
    startup_timeout_s=8.5
    failure_limit=30

    def __init__(self,host,label=None):
        if not camera_available():
            raise CalCamError("OpenCV is required for CalCam preview")
        self._reader=make_controller(host)
        self.host=host
        self.label=label or "JoLight CalCam"
        self.status=self._reader.read_status()
        self.network_summary="CalCam • explicit local preview"
        self.camera_identity=local_camera_identity("calcam",_calcam_route(host))
        self.last_error=None
        self._frames=LatestFrame(max_age=2.0)
        self._gate=threading.Lock()
        self._operations=threading.Lock()
        self._stop=threading.Event()
        self._paused=threading.Event()
        self._counts={"transport":"unknown","valid_frames":0,
                      "malformed_jpeg_frames":0,"jpeg_decode_failures":0,"stream_reconnects":0}
        self._counts_lock=threading.Lock()
        initially_paused=self.status.get("camera_ready") is False or self.status.get("fresh_lock_required") is True
        if initially_paused:
            if self.status.get("fresh_lock_required") is not True:
                raise CalCamError("CalCam reports camera not ready")
            self._frames.pause()
            self._paused.set()
            self.last_error="fresh measurement lock required"
        self._thread=threading.Thread(target=self._worker,name="JoLight-CalCam",daemon=True)
        self._thread.start()
        if not initially_paused and not self._frames.wait_ready(4.0):
            self.release()
            raise CalCamError("CalCam did not provide a valid preview")

    def _worker(self):
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(.05)
                continue
            with self._gate:
                if self._stop.is_set() or self._paused.is_set():
                    continue
                try:
                    candidate=self._reader.capture()
                    try:
                        decoded=decode_jpeg(candidate.jpeg)
                    except (ValueError,RuntimeError):
                        with self._counts_lock:self._counts["jpeg_decode_failures"]+=1
                        raise CalCamError("CalCam JPEG decode failed") from None
                    if not self._stop.is_set() and not self._paused.is_set() and self._frames.publish(decoded):
                        with self._counts_lock:
                            self._counts["valid_frames"]+=1
                            self._counts["malformed_jpeg_frames"]+=candidate.malformed_candidates
                            self._counts["transport"]=candidate.transport
                        self.last_error=None
                except (CalCamError,OSError,ValueError,RuntimeError):
                    self._frames.pause()
                    self._paused.set()
                    self.last_error="CalCam preview unconfirmed; inspect or reopen"
            self._stop.wait(.08)

    @property
    def frame_id(self):
        return self._frames.frame_id

    def read(self):
        return self._frames.read()

    def read_fresh(self,*,after_frame_id=None,timeout=3.0):
        return self._frames.read_fresh(after_frame_id=after_frame_id,timeout=timeout)

    def isOpened(self):
        return not self._stop.is_set() and self._thread.is_alive()

    def diagnostics(self):
        with self._counts_lock:return dict(self._counts)

    def _operation(self,action,*,write,recovery=False):
        if not self._operations.acquire(timeout=4.5):
            raise CalCamError("CalCam operation busy")
        try:
            if self._stop.is_set():
                raise CalCamError("CalCam preview is closed")
            was_paused=self._paused.is_set()
            if write:
                # The buffer itself rejects any in-flight publication, even
                # before the worker releases its request gate.
                self._frames.pause()
                self._paused.set()
            if not self._gate.acquire(timeout=4.5):
                if write:self.last_error="CalCam operation unconfirmed"
                raise CalCamError("CalCam operation busy")
            try:
                if self._stop.is_set():
                    raise CalCamError("CalCam preview is closed")
                result=action()
                self.status=result
                ready=(result.get("camera_ready") is not False
                       and result.get("fresh_lock_required") is not True)
                if not ready:
                    self._frames.pause()
                    self._paused.set()
                    self.last_error="fresh measurement lock required"
                elif write:
                    self._frames.clear()
                    if not self._stop.is_set() and (recovery or not was_paused):
                        self._frames.resume()
                        self._paused.clear()
                    self.last_error=None if not self._paused.is_set() else "fresh measurement lock required"
                return result
            except (CalCamError,OSError,ValueError,RuntimeError):
                if write:
                    self._frames.pause()
                    self._paused.set()
                    self.last_error="CalCam control outcome unconfirmed"
                raise
            finally:
                self._gate.release()
        finally:
            self._operations.release()

    def device_status(self):
        return self._operation(self._reader.read_status,write=False)

    def set_control(self,var,value):
        _control_value(var,value)
        return self._operation(lambda:self._reader.set_control(var,value),write=True)

    def lock_measurement(self):
        return self._operation(self._reader.lock_measurement,write=True,recovery=True)

    def enable_auto(self):
        return self._operation(self._reader.enable_auto,write=True,recovery=True)

    def release(self):
        self._stop.set()
        self._frames.close()
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=4.5)
            if self._thread.is_alive():
                self.last_error="CalCam pending request is closing"
        return not self._thread.is_alive()


def open_calcam_camera(host,label=None):
    return CalCamStream(host,label)


def calcam_status(host,timeout=2.0):
    return make_controller(host,timeout=timeout).read_status()


def set_calcam_control(host,var,value,timeout=2.0):
    return make_controller(host,timeout=timeout).set_control(var,value)


def lock_calcam_measurement(host,timeout=4.0):
    return make_controller(host,timeout=timeout).lock_measurement()


def unlock_calcam_auto(host,timeout=3.0):
    return make_controller(host,timeout=timeout).enable_auto()
