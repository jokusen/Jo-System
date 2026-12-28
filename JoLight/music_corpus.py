"""Private local Music Lab corpus inventory, adapted from the existing JoLight module.

Only manifest metadata and file existence/identity are inspected. No audio
decoding, copying, download, training, publication or license verification.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import stat

from .music_lab import _reference, _unique_pairs

SUPPORTED_AUDIO = {".wav", ".flac", ".ogg", ".mp3", ".aif", ".aiff", ".m4a"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM","LPT") for i in "123456789¹²³"}
_TEXT = ("title", "artist", "source_url", "license", "license_url", "genre", "notes")
_MAX_MANIFEST = 4*1024*1024
_MAX_TRACKS = 10000


def _text(value):
    if (type(value) is not str or len(value)>4096
            or any(ord(c)<32 or ord(c)==127 for c in value)):
        raise ValueError("invalid text field")
    return value.strip()


def _filename(name):
    if (type(name) is not str or not 1<=len(name)<=240
            or name in (".","..") or name != name.strip()
            or any(c in '<>:"/\\|?*' or ord(c)<32 or ord(c)==127 for c in name)
            or name.split(".",1)[0].rstrip(" ").upper() in _RESERVED
            or Path(name).suffix.lower() not in SUPPORTED_AUDIO):
        raise ValueError("invalid audio filename")
    return name


@dataclass(frozen=True)
class CorpusTrack:
    id: str
    title: str
    artist: str
    source_url: str
    license: str
    license_url: str = ""
    genre: str = ""
    expected_mode: str = "Auto"
    expected_bpm: float | None = None
    filename: str = ""
    redistribute_with_jolight: bool = False
    use_for_training: bool = False
    training_weight: float = 1.0
    expected_sections: tuple[str, ...] = ()
    notes: str = ""

    @classmethod
    def from_dict(cls, raw):
        if type(raw) is not dict or set(raw)-set(cls.__dataclass_fields__):
            raise ValueError("invalid track fields")
        track_id=raw.get("id")
        if type(track_id) is not str or not _ID.fullmatch(track_id):
            raise ValueError("invalid track id")
        text={key:_text(raw.get(key,"unknown" if key=="license" else "")) for key in _TEXT}
        training=raw.get("use_for_training")
        redistribute=raw.get("redistribute_with_jolight",False)
        if type(training) is not bool or type(redistribute) is not bool:
            raise ValueError("explicit boolean split required; redistribution flag must be boolean")
        name=raw.get("filename","")
        name=_filename(name if name!="" else f"{track_id}.wav")
        mode=raw.get("expected_mode","Auto")
        bpm=raw.get("expected_bpm")
        sections=raw.get("expected_sections",[])
        # Reuse the scoring contract; never silently coerce strings or bools.
        _reference(dict(expected_mode=mode,expected_bpm=bpm,expected_sections=sections,
                        use_for_training=training))
        normalized=tuple(s.strip().lower() for s in sections)
        if len(set(normalized))!=len(normalized):
            raise ValueError("duplicate expected section")
        weight=raw.get("training_weight",1.0)
        if type(weight) not in (int,float) or not .05<=weight<=1000 or not math.isfinite(weight):
            raise ValueError("invalid training weight")
        return cls(id=track_id,**text,expected_mode=mode,expected_bpm=bpm,
                   filename=name,redistribute_with_jolight=redistribute,
                   use_for_training=training,training_weight=float(weight),
                   expected_sections=normalized)

    def reference(self):
        return dict(expected_mode=self.expected_mode,expected_bpm=self.expected_bpm,
                    expected_sections=list(self.expected_sections),
                    use_for_training=self.use_for_training)

    def local_path(self, root):
        return _corpus_directory(root)/"audio"/_filename(self.filename or f"{self.id}.wav")


def _corpus_directory(root):
    root=Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("corpus root must be a directory")
    base=root/"training_music"
    if not stat.S_ISDIR(base.lstat().st_mode):
        raise ValueError("regular corpus directory required")
    return base


def load_manifest(root):
    path=_corpus_directory(root)/"manifest.json"
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular manifest file required")
    with path.open("rb") as stream:
        raw=stream.read(_MAX_MANIFEST+1)
    if len(raw)>_MAX_MANIFEST:
        raise ValueError("manifest too large")
    def invalid_constant(_):
        raise ValueError("nonfinite JSON constant")
    data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=invalid_constant)
    if type(data) is dict:
        if set(data)!={"tracks"}:
            raise ValueError("invalid manifest fields")
        data=data["tracks"]
    if type(data) is not list or len(data)>_MAX_TRACKS:
        raise ValueError("invalid manifest list")
    tracks=[CorpusTrack.from_dict(item) for item in data]
    if (len({t.id.casefold() for t in tracks})!=len(tracks)
            or len({t.filename.casefold() for t in tracks})!=len(tracks)):
        raise ValueError("duplicate track id or filename")
    return tracks


def corpus_status(root):
    """Report only metadata for named files, with no audio reads or recursive scan."""
    return _inspect_tracks(root,load_manifest(root))


def _inspect_tracks(root,tracks):
    """Inspect one already-validated manifest snapshot, including both splits."""
    base=_corpus_directory(root)
    audio=base/"audio"
    try:
        info=audio.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("audio directory must not be a symlink or special file")
    except FileNotFoundError:
        pass
    results=[]
    identities={}
    for t in tracks:
        row=dict(id=t.id,status="missing",reference=t.reference(),
                 training_weight=t.training_weight,
                 redistribution_declared=t.redistribute_with_jolight)
        try:
            info=(audio/t.filename).lstat()
            if not stat.S_ISREG(info.st_mode):
                row["status"]="not_regular"
            elif info.st_size<=0:
                row["status"]="empty"
            else:
                row.update(status="present_unverified",size_bytes=info.st_size)
                # Same inode only, not audio/recording equivalence.
                if info.st_ino:
                    identities.setdefault((info.st_dev,info.st_ino),[]).append(row)
        except FileNotFoundError:
            pass
        except OSError:
            row["status"]="unavailable"
        results.append(row)
    for aliases in identities.values():
        if len(aliases)>1:
            for row in aliases:
                row["status"]="shared_file_identity"
    return dict(schema="jolight-music-corpus-status/v1", tracks=results,
                training=sum(t.use_for_training for t in tracks),
                comparison=sum(not t.use_for_training for t in tracks),
                all_files_present=bool(results) and all(t["status"]=="present_unverified" for t in results),
                audio_verified=False,independent_validation=False,rights_verified=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="Local directory containing training_music")
    args=parser.parse_args()
    try:
        print(json.dumps(corpus_status(args.root),ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Music corpus manifest rejected or unavailable\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
