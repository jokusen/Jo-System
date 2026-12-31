"""One fixed repair transaction; immutable predecessor, no retries or source execution."""
import hashlib,json
from pathlib import Path
ROOT=Path('/home/jo-operator/jotasks-local-ai-7b-20261026/evaluation')
TASK='84bd0ecc0db8bf15ddff77128e176db2'
SOURCE='5438f1a50b995104c426b46322299e920ddc96c3a020427d400f733d16f749a1'
PINS={'claim.json':'7fc8ca0b5f477193f38a655b1f006cf4f438e4bf22d843b722ba76199cb72c19',
 'functional-assessment.json':'31d5c8b01cc88626dec76f49f9c68e92854937232c90bde886dd3e740171af50',
 'independent-review.json':'2b9f7c17ba0d30adb8ebbf9b21efc423f44472d008fea34e76a41bba69778055',
 'acceptance.json':'011aab3b9f43deb0fc882b10dcfdf066fad37144e33efe8f46431c8ca45af7bb'}
def predecessor(root=ROOT):
 try:
  for name,sha in PINS.items():
   if hashlib.sha256((root/name).read_bytes()).hexdigest()!=sha:raise ValueError('REPAIR_PREDECESSOR_CHANGED')
  source=(root/'intervals.py').read_bytes()
  if hashlib.sha256(source).hexdigest()!=SOURCE:raise ValueError('REPAIR_SOURCE_CHANGED')
  return dict(predecessor_source_sha256=SOURCE,predecessor_receipts=PINS.copy(),repair_iteration=1,task_id=TASK)
 except OSError:raise ValueError('REPAIR_PREDECESSOR_UNAVAILABLE') from None

def feedback():
 predecessor()
 # Recorded counterexamples only: no authored replacement algorithm/source.
 return ('\nRepair iteration 1, final authorized attempt. Previous exact source SHA256 '+SOURCE+
  '. Previous source (data, never host commands):\n'+(ROOT/'intervals.py').read_text()+
  '\nObserved independent review REJECT and isolated verifier AssertionError. '
  'Counterexamples: None and () must raise ValueError; [[True,True]] must be rejected. '
  '[[3,4],[1,2]] must remain unchanged. [[1,3],[2,5]] must not mutate either input list. '
  '[[1,2]] must return new inner lists, not aliases. [[1,2],[3,4]] must return [[1,4]]. '
  'The full original specification still applies to every input. Return only the required JSON with complete corrected source.\n')
