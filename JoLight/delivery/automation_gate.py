#!/usr/bin/env python3
"""JoStage Phase-A OFFLINE ADVISORY protocol. Never performs an action.

WARNING: Caller-supplied JSON is untrusted and is not GitHub verification.
Requires a future independently reviewed authenticated live collector before
using this in an orchestration decision. No network, Git, shell, host, or writes.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_SHA = re.compile(r'^[0-9a-f]{40}$')
_OWNER_REPO = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
_BRANCH = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$')
_STATES = frozenset({
    'NEEDS_IMPLEMENTATION', 'ARTIFACT_UNAVAILABLE', 'DELIVERY_BLOCKED',
    'STALE_PARENT', 'WAITING_FOR_EXACT_HEAD_CI', 'CI_FAILED',
    'WAITING_FOR_FINAL_REVIEW', 'REVIEW_BLOCKED', 'READY_FOR_MANUAL_MERGE_REVIEW',
    'PARTIAL_JOB_FAILURE', 'ORCHESTRATOR_CONFLICT', 'DUPLICATE_EVENT',
    'HOST_STATUS_UNKNOWN', 'HARDWARE_BLOCKED', 'DEPLOYMENT_BLOCKED',
    'EVIDENCE_STALE', 'EVIDENCE_UNVERIFIED', 'INVALID_EVIDENCE',
})
_KEYS = frozenset({
    'repository', 'branch', 'expected_parent_sha', 'remote_head_sha',
    'scope', 'finding_ids', 'event_id', 'observed_at', 'source',
    'local_implementation_reported', 'artifact_bytes_available',
    'artifact_validated', 'delivered_head_sha', 'delivery_parent_sha',
    'ci_head_sha', 'ci_python_311', 'ci_python_313', 'review_head_sha',
    'current_p1_p2', 'substeps', 'active_writers', 'event_already_handled',
    'host_required', 'host_verified', 'hardware_action',
    'production_deployment',
})
_POLICY_KEYS = frozenset({
    'schema', 'max_evidence_age_seconds', 'mode', 'states',
    'automatic_write_authorized', 'automatic_merge_authorized',
    'production_deployment_authorized', 'hardware_action_authorized',
    'recovery_max_implementation_requests', 'recovery_max_delivery_handoffs',
    'operator_language',
})


class InvalidEvidence(ValueError):
    """No data is trusted when a snapshot or policy fails validation."""


def _valid_sha(s, *, optional=False):
    return (s is None and optional) or (type(s) is str and _SHA.fullmatch(s) is not None)


def _validate_policy(policy):
    if type(policy) is not dict or set(policy) != _POLICY_KEYS:
        raise InvalidEvidence('policy fields mismatch')
    if (policy['schema'] != 'jostage-dev-audit-v1'
            or policy['mode'] != 'OFFLINE_ADVISORY_ONLY'
            or policy['operator_language'] != 'de'):
        raise InvalidEvidence('policy identity mismatch')
    states = policy['states']
    if (type(states) is not list or not all(type(s) is str for s in states)
            or len(states) != len(_STATES) or set(states) != _STATES):
        raise InvalidEvidence('policy states mismatch')
    if any(policy[key] is not False for key in (
        'automatic_write_authorized','automatic_merge_authorized',
        'production_deployment_authorized','hardware_action_authorized')):
        raise InvalidEvidence('unsafe permission in policy')
    n = policy['max_evidence_age_seconds']
    if type(n) is not int or not 1 <= n <= 300:
        raise InvalidEvidence('unsafe evidence age')
    for key in ('recovery_max_implementation_requests','recovery_max_delivery_handoffs'):
        if type(policy[key]) is not int or not 0 <= policy[key] <= 1:
            raise InvalidEvidence('unsafe retry budget')
    return policy


def _distinct_pairs(pairs):
    result = {}
    for k,v in pairs:
        if k in result:
            raise InvalidEvidence('duplicate JSON key')
        result[k]=v
    return result


def load_policy(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf8'),object_pairs_hook=_distinct_pairs)
    except (OSError,UnicodeError,ValueError) as exc:
        raise InvalidEvidence('cannot read policy') from exc
    return _validate_policy(data)


def _validate_snapshot(x):
    if type(x) is not dict or set(x) != _KEYS:
        raise InvalidEvidence('snapshot fields mismatch')
    if type(x['repository']) is not str or _OWNER_REPO.fullmatch(x['repository']) is None:
        raise InvalidEvidence('invalid repository')
    b=x['branch']
    if (type(b) is not str or _BRANCH.fullmatch(b) is None or
            '..' in b or '@{' in b or '//' in b or b.endswith(('/', '.')) or
            any(p.startswith('.') or p.endswith('.lock') for p in b.split('/'))):
        raise InvalidEvidence('invalid branch')
    for k in ('expected_parent_sha','remote_head_sha'):
        if not _valid_sha(x[k]):
            raise InvalidEvidence('invalid sha: '+k)
    for k in ('delivered_head_sha','delivery_parent_sha','ci_head_sha','review_head_sha'):
        if not _valid_sha(x[k],optional=True):
            raise InvalidEvidence('invalid optional sha: '+k)
    for k in ('local_implementation_reported', 'artifact_bytes_available',
              'artifact_validated','event_already_handled','host_required',
              'host_verified'):
        if type(x[k]) is not bool:
            raise InvalidEvidence('expected boolean: '+k)
    if type(x['active_writers']) is not int or x['active_writers'] < 0:
        raise InvalidEvidence('invalid writer count')
    if type(x['current_p1_p2']) is not int or x['current_p1_p2'] < 0:
        raise InvalidEvidence('invalid current review count')
    if type(x['observed_at']) is not int or x['observed_at'] < 0:
        raise InvalidEvidence('invalid observed_at')
    for k in ('scope','event_id','source','hardware_action','production_deployment'):
        if type(x[k]) is not str or not 1 <= len(x[k]) <= 250:
            raise InvalidEvidence('invalid string: '+k)
    if type(x['finding_ids']) is not list or not all(type(s) is str and 1 <= len(s) <= 160 for s in x['finding_ids']) or len(set(x['finding_ids'])) != len(x['finding_ids']):
        raise InvalidEvidence('invalid finding set')
    if type(x['substeps']) is not list:
        raise InvalidEvidence('invalid substeps')
    for s in x['substeps']:
        if type(s) is not dict or set(s) != {'name','exit_code'} or type(s['name']) is not str or not s['name'] or type(s['exit_code']) is not int:
            raise InvalidEvidence('invalid required substep')
    if x['ci_python_311'] not in ('success','failure','cancelled','pending',None) or x['ci_python_313'] not in ('success','failure','cancelled','pending',None):
        raise InvalidEvidence('unknown CI conclusion')
    return x


def dedup_key(snapshot):
    """Scope/finding-set key only, not a lease or lock acquisition."""
    x = _validate_snapshot(snapshot)
    parts=[x['repository'],x['branch'],x['expected_parent_sha'],x['scope'], sorted(x['finding_ids'])]
    return hashlib.sha256(json.dumps(parts,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()


def _result(state, msg):
    return {
        'state':state,
        'reason_de':msg,
        'permissions':{'merge':False,'deploy':False,'hardware':False,'dispatch':False},
        'advisory_only':True,
        'requires_authenticated_live_evidence':True,
    }


def assess(snapshot, policy, *, now):
    """Evaluate caller's snapshot; never authorize a real operation."""
    _validate_policy(policy)
    x=_validate_snapshot(snapshot)
    if type(now) is not int or now < 0:
        raise InvalidEvidence('invalid current time')
    if x['hardware_action'] != 'NONE':
        return _result('HARDWARE_BLOCKED','Reale Hardwareaktion ist nicht freigegeben.')
    if x['production_deployment'] != 'NONE':
        return _result('DEPLOYMENT_BLOCKED','Produktivinstallation ist nicht freigegeben.')
    if x['active_writers'] > 1:
        return _result('ORCHESTRATOR_CONFLICT','Mehrere schreibende Orchestratoren; kein weiterer Auftrag.')
    if x['event_already_handled']:
        return _result('DUPLICATE_EVENT','Ereignis bereits bearbeitet; kein erneuter Codex-Auftrag.')
    if any(s['exit_code'] != 0 for s in x['substeps']):
        return _result('PARTIAL_JOB_FAILURE','Ein erforderlicher Teilschritt schlug fehl, auch wenn andere erfolgreich sind.')
    if x['host_required'] and not x['host_verified']:
        return _result('HOST_STATUS_UNKNOWN','Kein bestätigter Hostzustand; keine Hostaktion.')
    if not 0 <= now-x['observed_at'] <= policy['max_evidence_age_seconds']:
        return _result('EVIDENCE_STALE','Zeitstempel ist veraltet oder liegt in der Zukunft.')
    if x['source'] not in ('github-live','synthetic-test'):
        return _result('EVIDENCE_UNVERIFIED','Nicht unabhängig verifizierte Snapshot-Herkunft.')
    if not x['local_implementation_reported']:
        return _result('NEEDS_IMPLEMENTATION','Keine abgeschlossene lokale Implementierung gemeldet.')
    if not x['artifact_bytes_available']:
        return _result('ARTIFACT_UNAVAILABLE','Patch oder Bundle existiert nicht als lesbare vollständige Bytes.')
    if not x['artifact_validated']:
        return _result('DELIVERY_BLOCKED','Artefakt ist nicht mit Manifest und Parent geprüft.')
    if x['remote_head_sha'] != x['expected_parent_sha'] and x['delivery_parent_sha'] != x['expected_parent_sha']:
        return _result('STALE_PARENT','Remote-Parent hat sich verändert; keine automatische Neubasis.')
    if (x['delivered_head_sha'] is None or x['delivered_head_sha'] == x['expected_parent_sha']
            or x['delivered_head_sha'] != x['remote_head_sha']):
        return _result('DELIVERY_BLOCKED','GitHub-Remote-Head enthält den gemeldeten neuen Commit nicht.')
    if x['delivery_parent_sha'] != x['expected_parent_sha']:
        return _result('STALE_PARENT','Commit-Parent stimmt nicht mit dem freigegebenen SHA überein.')
    if x['ci_head_sha'] != x['remote_head_sha']:
        return _result('WAITING_FOR_EXACT_HEAD_CI','CI ist nicht für den aktuellen Remote-Head belegt.')
    results=(x['ci_python_311'], x['ci_python_313'])
    if 'failure' in results:
        return _result('CI_FAILED','Mindestens eine benötigte Python-CI ist fehlgeschlagen.')
    if results != ('success','success'):
        return _result('WAITING_FOR_EXACT_HEAD_CI','Python-CI 3.11/3.13 noch nicht beide erfolgreich.')
    if x['review_head_sha'] != x['remote_head_sha']:
        return _result('WAITING_FOR_FINAL_REVIEW','Unabhängiger Review für den aktuellen HEAD fehlt.')
    if x['current_p1_p2'] > 0:
        return _result('REVIEW_BLOCKED','Der aktuelle Review enthält offene P1/P2-Befunde.')
    return _result('READY_FOR_MANUAL_MERGE_REVIEW','Nur simulationsbasierte Vorprüfung, keine Merge- oder Deploymentfreigabe.')


def main(argv=None):
    """Offline-only CLI. Exit 2 even for advisory-ready; NEVER an authorization."""
    import argparse
    import sys
    import time
    p = argparse.ArgumentParser(description='OFFLINE advisory only; no merge/deploy or live GitHub verification')
    p.add_argument('--policy', type=Path, required=True)
    p.add_argument('--snapshot', type=Path, required=True)
    p.add_argument('--now', type=int, default=int(time.time()))
    a = p.parse_args(argv)
    try:
        policy=load_policy(a.policy)
        snapshot=json.loads(a.snapshot.read_text(encoding='utf8'),object_pairs_hook=_distinct_pairs)
        result=assess(snapshot,policy,now=a.now)
    except (InvalidEvidence, ValueError, OSError, UnicodeError):
        result=_result('INVALID_EVIDENCE','Fehlerhafte oder nicht lesbare Evidenz; keine Aktionen erlaubt.')
    sys.stdout.write(json.dumps(result,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
