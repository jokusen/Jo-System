#!/usr/bin/env python3
"""Conservative source/config scan; never contacts a device or network."""
import pathlib
import re
import sys

root = pathlib.Path(__file__).parents[1]
files = [
    p for p in (root / "main").rglob("*")
    if p.is_file() and p.suffix in {".c", ".h", ".cpp", ".hpp", ".yml"}
]
# Security state can also be enabled through ESP-IDF defaults, so this file is
# part of the v0.1 safety boundary just like the C sources.
sdkconfig_defaults = root / "sdkconfig.defaults"
if sdkconfig_defaults.is_file():
    files.append(sdkconfig_defaults)

text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in files)
lowered = text.lower()

# Construct some terms so this checker does not accidentally flag its own
# implementation if the scan scope is broadened later. For CalCam v0.1 these
# operations/settings are forbidden: no eFuse/security-state changes and no
# silent NVS partition erase as an automatic recovery path.
forbidden = [
    "esp_" + "efuse",
    "burn_" + "efuse",
    "esp_secure_" + "boot",
    "flash_" + "encryption",
    "flash_" + "encrypt",
    "nvs_flash_" + "erase",
    "config_secure_" + "boot",
    "config_secure_flash_enc_" + "enabled",
    "config_secure_flash_encryption_" + "mode",
]
errors = [f"prohibited API/config text: {term}" for term in forbidden if term in lowered]

credential_patterns = [
    r'(?i)\.sta\.ssid\s*=\s*"[^"{]+',
    r'(?i)\.sta\.password\s*=\s*"[^"{]+',
    r'(?i)(wifi_ssid|wifi_password)\s*=\s*".+"',
    # Password material must never be included in an ESP log call. This is
    # deliberately conservative; diagnostic code should log only outcomes.
    r'(?i)ESP_LOG[A-Z]*\s*\([^;\n]*password',
]
errors += [
    f"possible committed/logged credential matching {pattern}"
    for pattern in credential_patterns
    if re.search(pattern, text)
]

if errors:
    print("\n".join(errors), file=sys.stderr)
    raise SystemExit(1)
print(f"CalCam static check passed ({len(files)} files scanned)")
