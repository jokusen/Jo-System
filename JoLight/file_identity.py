# SPDX-License-Identifier: EUPL-1.2
"""Bind a local regular file and check it remains unchanged while open.

Windows path-stat and descriptor-stat can use different ctime semantics.
Identity and content metadata must still match; ctime is independently
checked for changes within each API rather than compared between them there.
"""
from __future__ import annotations

import os
import stat

_IS_WINDOWS=os.name=='nt'


def is_regular(info):
    return (stat.S_ISREG(info.st_mode) and
            not getattr(info,'st_file_attributes',0) & 0x400)


def _content_identity(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)


def _snapshot(info):
    return (_content_identity(info),info.st_mode,info.st_ctime_ns,
            getattr(info,'st_birthtime_ns',None))


def _bound(path_info,descriptor):
    if (not is_regular(path_info) or not is_regular(descriptor) or
            not path_info.st_ino or not descriptor.st_ino or
            _content_identity(path_info)!=_content_identity(descriptor)):
        return False
    if not _IS_WINDOWS:
        return path_info.st_ctime_ns==descriptor.st_ctime_ns
    # CPython Windows versions may return creation vs change time in st_ctime.
    # Compare creation time if both APIs actually supply it; no fallback to
    # filename, size, timestamps or a zero file identifier alone.
    birth_path=getattr(path_info,'st_birthtime_ns',None)
    birth_handle=getattr(descriptor,'st_birthtime_ns',None)
    return not (birth_path and birth_handle and birth_path!=birth_handle)


def bind_regular_file(path,before,stream):
    opened=os.fstat(stream.fileno())
    current=path.lstat()
    if not _bound(before,opened):
        fields=('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns','st_birthtime_ns')
        differences=', '.join(name for name in fields if getattr(before,name,None)!=getattr(opened,name,None))
        raise ValueError('local file identity not confirmed before read: '+(differences or 'nonregular or unavailable identity'))
    if not is_regular(current) or _snapshot(current)!=_snapshot(before):
        raise ValueError('local path changed before read')
    return opened


def unchanged_regular_file(path,before,stream,opened):
    current=path.lstat();descriptor=os.fstat(stream.fileno())
    return (_bound(current,descriptor) and _snapshot(current)==_snapshot(before) and
            _snapshot(descriptor)==_snapshot(opened))
