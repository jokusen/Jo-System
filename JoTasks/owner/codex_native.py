"""Select the installed native target of the exact Codex0.160.1 npm launcher.

No JavaScript, model, shell, login, install, credential file or subprocess runs
here. Unknown/modified npm layouts fail closed; never retry through Node.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import stat

NPM_WRAPPER_SHA256 = '61b0194f3bb6534439c8d26a3ed57d0805f84b884588b761795323eeb92fcf70'
VERSION = '0.160.1'


def platform_target():
    machine=platform.machine().lower()
    if platform.system()!='Linux' or machine not in ('x86_64','amd64','aarch64','arm64'):
        raise ValueError('UNSUPPORTED_NATIVE_PLATFORM')
    return (('x86_64-unknown-linux-musl','codex-linux-x64') if machine in ('x86_64','amd64')
            else ('aarch64-unknown-linux-musl','codex-linux-arm64'))


def _read(path,limit):
    if path.is_symlink():
        raise ValueError('UNTRUSTED_PACKAGE_FILE')
    info=path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0,os.getuid()) or info.st_mode&0o022:
        raise ValueError('UNTRUSTED_PACKAGE_FILE')
    with path.open('rb') as stream:
        content=stream.read(limit+1)
    if len(content)>limit:
        raise ValueError('PACKAGE_FILE_LIMIT')
    return content


def _metadata(path,name,version=VERSION):
    data=json.loads(_read(path,8192))
    if type(data) is not dict or data.get('name')!=name or data.get('version')!=version:
        raise ValueError('PACKAGE_VERSION_MISMATCH')
    return data


def _elf(path):
    real=path.resolve(strict=True)
    info=real.stat()
    if (not stat.S_ISREG(info.st_mode) or not info.st_mode&0o111 or
        info.st_uid not in (0,os.getuid()) or info.st_mode&0o022):
        raise ValueError('UNTRUSTED_NATIVE_BINARY')
    with real.open('rb') as stream:
        header=stream.read(64)
    expected_machine=62 if platform_target()[1]=='codex-linux-x64' else 183
    if (len(header)!=64 or header[:6]!=b'\x7fELF\x02\x01' or
        int.from_bytes(header[18:20],'little')!=expected_machine):
        raise ValueError('INVALID_NATIVE_BINARY')
    return real


def select(cli_path):
    """Return (verified target, safe launch-kind enum); never return file text."""
    try:
        real=Path(cli_path).resolve(strict=True)
        info=real.stat()
        if (not stat.S_ISREG(info.st_mode) or not info.st_mode&0o111 or
            info.st_uid not in (0,os.getuid()) or info.st_mode&0o022):
            raise ValueError('UNTRUSTED_ENTRYPOINT')
        with real.open('rb') as stream:
            prefix=stream.read(128)
        if prefix.startswith(b'\x7fELF'):
            return _elf(real),'NATIVE_ELF'
        if real.suffix!='.js' and b'node' not in prefix.split(b'\n',1)[0]:
            # Retain the existing trusted-entrypoint contract, including offline
            # Python protocol shims. Do not guess another script's target.
            return real,'OTHER_ENTRYPOINT'
        if real.name!='codex.js' or real.parent.name!='bin':
            raise ValueError('UNRECOGNIZED_NPM_WRAPPER')
        if hashlib.sha256(_read(real,65536)).hexdigest()!=NPM_WRAPPER_SHA256:
            raise ValueError('NPM_WRAPPER_HASH_MISMATCH')
        package=real.parent.parent
        root_meta=_metadata(package/'package.json','@openai/codex')
        triple,platform_package=platform_target()
        # The dependency directory is an npm alias. Upstream publishes a
        # platform-suffixed @openai/codex package at that alias.
        platform_version=VERSION+'-'+platform_package.removeprefix('codex-')
        alias='@openai/'+platform_package
        deps=root_meta.get('optionalDependencies')
        if type(deps) is not dict or deps.get(alias)!='npm:@openai/codex@'+platform_version:
            raise ValueError('PACKAGE_ALIAS_MISMATCH')
        # createRequire(import.meta.url) starts in bin, skips node_modules
        # ancestors, then uses the official vendor fallback.
        for parent in (real.parent,package,*package.parents):
            if parent.name=='node_modules':
                continue
            optional=parent/'node_modules/@openai'/platform_package
            metadata=optional/'package.json'
            if metadata.exists() or metadata.is_symlink():
                _metadata(metadata,'@openai/codex',platform_version)
                return _elf(optional/'vendor'/triple/'bin/codex'),'NPM_NATIVE'
        return _elf(package/'vendor'/triple/'bin/codex'),'NPM_NATIVE'
    except (OSError,RuntimeError,ValueError,TypeError):
        # Stable reason, no installation paths/package content/exception text.
        raise ValueError('NATIVE_TARGET_NOT_VERIFIED') from None
