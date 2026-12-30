# SPDX-License-Identifier: EUPL-1.2
import unicodedata, re

def key(s):
    return ' '.join(unicodedata.normalize('NFKC',s or '').casefold().split())

def classify(local, spotify):
    a,t,b=map(key,local); x,y,z=map(key,spotify)
    if not a or not t or (a,t)!=(x,y): return 'NO_MATCH'
    if b and z and b==z: return 'METADATA_MATCH'
    if b and z: return 'VERSION_REVIEW'
    return 'POSSIBLE_MATCH'
