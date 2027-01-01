import base64
import binascii
import json
import math
import re
from urllib.parse import quote, urlsplit
import requests
import numpy as np

from .models import MeasurementSummary, FrequencyResponse, validate_response


class REWError(RuntimeError):
    pass


class REWClient:
    def __init__(self, base_url="http://127.0.0.1:4735", timeout=5):
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname != "127.0.0.1"
                or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment
                or url.port is None or not 1 <= url.port <= 65535
                or not math.isfinite(timeout) or not 0 < timeout <= 10):
            raise ValueError("Nur expliziter lokaler REW-HTTP-Endpunkt erlaubt")
        self.base_url = f"http://127.0.0.1:{url.port}"
        self.timeout = timeout

    def _get_json(self, path):
        # Only the fixed read endpoints constructed below; no redirects/proxies.
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.get(self.base_url + path, timeout=self.timeout,
                                 allow_redirects=False, stream=True) as r:
                    if r.status_code != 200:
                        raise REWError("REW-Leseantwort nicht erfolgreich")
                    raw = bytearray()
                    for chunk in r.iter_content(16384):
                        raw.extend(chunk)
                        if len(raw) > 2 * 1024 * 1024:
                            raise REWError("REW-Antwort zu groß")
            return json.loads(raw)
        except (requests.RequestException, ValueError, UnicodeError) as e:
            raise REWError("REW-Leseantwort nicht verfügbar oder ungültig") from e

    def ping(self):
        self.measurements()
        return True

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value) or value.isdigit():
            raise REWError("Ungültige oder fehlende stabile Mess-ID")
        return quote(value, safe="")

    def measurements(self):
        data = self._get_json("/measurements")
        if isinstance(data, dict):
            for key in ("measurements", "items", "data"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                if all(k.isdigit() and isinstance(v, dict) for k,v in data.items()):
                    data = [v for k,v in sorted(data.items(), key=lambda entry: int(entry[0]))]
        if not isinstance(data, list) or len(data) > 1000:
            raise REWError("Unerwartete Messlisten-Antwort")
        out = []
        seen = set()
        try:
            for m in data:
                if not isinstance(m, dict):
                    raise REWError("Ungültige Messliste")
                uid = self._id(m.get("uuid"))
                if uid in seen:
                    raise REWError("Mehrdeutige Mess-ID")
                seen.add(uid)
                out.append(MeasurementSummary(
                    title=str(m.get("title", "Unbenannte Messung")),
                    uuid=uid,
                    start_freq=float(m.get("startFreq", 0) or 0),
                    end_freq=float(m.get("endFreq", 0) or 0),
                    sample_rate=float(m.get("sampleRate", 0) or 0),
                    time_of_ir_peak_seconds=m.get("timeOfIRPeakSeconds"),
                    inverted=bool(m.get("inverted", False)),
                    notes=str(m.get("notes", "") or ""),
                ))
        except (ValueError, TypeError, OverflowError) as exc:
            raise REWError("Ungültige Messmetadaten") from exc
        return out

    @staticmethod
    def _decode_float32_be(value):
        if value is None:
            return None
        if not isinstance(value, str) or len(value) > 64000:
            raise REWError("Ungültiges oder zu großes Float32-Array")
        try:
            raw = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise REWError("Ungültiges Base64-Array") from exc
        if not raw or len(raw) % 4:
            raise REWError("Base64-Array hat keine gültige Float32-Länge")
        result = np.frombuffer(raw, dtype=">f4").astype(float)
        if not np.all(np.isfinite(result)):
            raise REWError("Nicht-endliche Float32-Daten")
        return result

    @staticmethod
    def _frequency_data(data):
        if not isinstance(data, dict):
            raise REWError("Ungültige Frequenzgangantwort")
        magnitude = data.get("magnitude", data.get("magnitudes"))
        phase = data.get("phase", data.get("phases"))
        mag = REWClient._decode_float32_be(magnitude)
        if mag is None:
            raise REWError("REW lieferte keinen Frequenzgang")
        try:
            def axis_number(value):
                if isinstance(value, bool):
                    raise ValueError("Ungültige Frequenzachsenangabe")
                number = float(value)
                if not math.isfinite(number) or number < 0:
                    raise ValueError("Ungültige Frequenzachsenangabe")
                return number

            start = axis_number(data.get("startFreq"))
            # REW specifies either a logarithmic PPO or a linear frequency
            # step. Zero/absent fields are inactive; a conflicting or invalid
            # declaration must not silently change the measurement axis.
            ppo_values = [axis_number(data[key])
                          for key in ("ppo", "pointsPerOctave")
                          if data.get(key) is not None]
            if len(set(ppo_values)) > 1:
                raise ValueError("Widersprüchliche PPO-Angaben")
            ppo_value = ppo_values[0] if ppo_values else 0
            step = axis_number(data["freqStep"]) if data.get("freqStep") is not None else 0
            if (ppo_value > 0) == (step > 0):
                raise ValueError("Frequenzachse fehlt oder ist mehrdeutig")
            idx = np.arange(len(mag), dtype=float)
            with np.errstate(over="ignore", invalid="ignore"):
                if ppo_value:
                    freq = start * np.exp(idx * np.log(2.0) / ppo_value)
                else:
                    freq = start + idx * step
            decoded = FrequencyResponse(freq, mag, REWClient._decode_float32_be(phase), data.get("smoothing"))
            validate_response(decoded)
            return decoded
        except (ValueError, TypeError, OverflowError) as exc:
            raise REWError("Ungültige Frequenzgangachse oder Datenlänge") from exc

    def _response(self, uuid, endpoint, ppo, smoothing):
        if type(ppo) is not int or not 1 <= ppo <= 192:
            raise REWError("Ungültiges PPO")
        path = f"/measurements/{self._id(uuid)}/{endpoint}?ppo={ppo}"
        if smoothing:
            path += "&smoothing=" + quote(str(smoothing), safe="")
        return self._frequency_data(self._get_json(path))

    def frequency_response(self, uuid, ppo=96, smoothing="1/12"):
        return self._response(uuid, "frequency-response", ppo, smoothing)

    def group_delay(self, uuid, ppo=96, smoothing="1/12"):
        fr = self._response(uuid, "group-delay", ppo, smoothing)
        return fr.frequency_hz, fr.magnitude_db

    def rew_filters(self, uuid):
        return self._get_json(f"/measurements/{self._id(uuid)}/filters")
