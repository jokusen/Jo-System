# SPDX-License-Identifier: EUPL-1.2
"""Local candidate reconciliation from two explicitly selected closed SQLite copies.

Original filename, metadata and expanded matching paths in one bounded-batch
candidate table. No audio read, provider call, tag edit, or deletion action.
"""
import argparse
from collections import defaultdict, Counter
from contextlib import closing
import itertools
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata


def norm(s):
    return ' '.join(re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',s).casefold()))


def stem(s):
    return norm(re.sub(r'^\s*\d{1,3}[ ._\-]+','',Path(s.replace('\\','/')).stem))


def fold(s):
    return norm(''.join(c for c in unicodedata.normalize('NFKD',s) if not unicodedata.combining(c)))


def pairs(body):
    lines=list(dict.fromkeys(fold(x) for x in body.splitlines()[:4] if fold(x)))
    return itertools.permutations(lines,2)


def candidates(body, lookup):
    # JoData runtime/jodata.py stores ffprobe default=nw=1:nk=1:
    # no field names, missing values omitted, container-dependent order.
    # The first two nonblank values are only a search heuristic.
    lines=[norm(x) for x in body.splitlines() if norm(x)]
    return lookup.get((lines[1],lines[0]),set()) if len(lines)>=2 else set()


def scope_states(db):
    return dict(db.execute("""SELECT CASE WHEN s.root IS NULL THEN 'unknown'
             WHEN f.generation=s.generation THEN coalesce(s.state,'unknown')
             ELSE 'older_generation' END,count(*)
             FROM files f LEFT JOIN scopes s ON f.root=s.root
             WHERE f.category='Musik' GROUP BY 1"""))


def _main_file_identity(db):
    for _,name,path in db.execute('pragma database_list'):
        if name=='main' and path:
            info=Path(path).stat()
            return info.st_dev,info.st_ino
    return None


def reconcile(index, reference, output):
    """Use read-only input connections, a distinct fresh private output DB."""
    if len({id(index),id(reference),id(output)})!=3:
        raise ValueError('DISTINCT_CONNECTIONS_REQUIRED')
    out_identity=_main_file_identity(output)
    for db in (index,reference):
        if out_identity is not None and _main_file_identity(db)==out_identity:
            raise ValueError('DISTINCT_DATABASE_FILES_REQUIRED')
        if db.execute('pragma query_only').fetchone()[0]!=1:
            raise ValueError('READ_ONLY_INPUT_REQUIRED')
    names=defaultdict(set);folded_names=defaultdict(set)
    tags=defaultdict(set);folded_tags=defaultdict(set)
    reference_count=0
    for uri,artist,title in reference.execute('SELECT uri,artist,title FROM tracks'):
        if not all(type(v) is str and v.strip() for v in (uri,artist,title)):continue
        a,t=norm(artist),norm(title)
        if not a or not t:continue
        reference_count+=1
        names[a+' '+t].add(uri);tags[a,t].add(uri)
        x,y=fold(artist),fold(title)
        if x and y:
            folded_tags[x,y].add(uri)
            folded_names[x+' '+y].add(uri)
            folded_names[y+' '+x].add(uri)
    state="""CASE WHEN f.generation=s.generation THEN coalesce(s.state,'STALE_OR_UNKNOWN')
              ELSE 'STALE_OR_UNKNOWN' END"""
    batch=[]
    counts=Counter()
    def flush():
        if batch:
            output.executemany('INSERT OR IGNORE INTO candidates VALUES(?,?,?,?)',batch)
            batch.clear()
    def add(path,hits,method,scope):
        for uri in sorted(hits):
            batch.append((path,uri,method,scope))
            if len(batch)>=5000:flush()
    with output:
        output.execute('BEGIN IMMEDIATE')
        # A previous result must never silently become part of this snapshot.
        output.execute("""CREATE TABLE candidates(path TEXT NOT NULL,uri TEXT NOT NULL,
            method TEXT NOT NULL,scope_state TEXT NOT NULL,PRIMARY KEY(path,uri,method))""")
        for path,scope in index.execute(f"""SELECT f.path,{state} FROM files f
                LEFT JOIN scopes s ON f.root=s.root WHERE f.category='Musik'"""):
            if type(path) is not str:raise ValueError('INVALID_SOURCE_PATH')
            counts['scanned']+=1
            base=stem(path)
            add(path,names.get(base,()),'filename_exact',scope)
            add(path,folded_names.get(fold(base),()),'filename_fold_or_reverse',scope)
        for path,body,scope in index.execute(f"""SELECT a.path,a.body,{state}
                FROM dauer_content d JOIN dauer_fts a ON a.rowid=d.rowid
                JOIN files f ON f.path=d.path LEFT JOIN scopes s ON f.root=s.root
                WHERE d.status='OK' AND d.method LIKE 'Audio-%' AND f.category='Musik'
                AND d.size=f.size AND d.mtime_ns=f.mtime_ns AND a.path=d.path"""):
            if type(body) is not str:continue
            add(path,candidates(body,tags),'first_two_unlabelled_tag_candidate',scope)
            hits=set()
            for pair in pairs(body):hits.update(folded_tags.get(pair,()))
            add(path,hits,'unordered_tag_fold',scope)
        flush()
        stats=dict(zip(('candidate_files','reference_uris','candidate_pairs'),output.execute("""
            SELECT count(DISTINCT path),count(DISTINCT uri),count(*)
            FROM (SELECT DISTINCT path,uri FROM candidates)""").fetchone()))
        stats['ambiguous_files']=output.execute("""SELECT count(*) FROM (
            SELECT path FROM candidates GROUP BY path HAVING count(DISTINCT uri)>1)""").fetchone()[0]
        stats['methods']=dict(output.execute('SELECT method,count(*) FROM candidates GROUP BY method'))
        stats['scope_states']=scope_states(index)
        stats['reference_tracks']=reference_count
        stats['scanned']=counts['scanned']
        stats.update(metadata_tag_roles_verified=False,recording_identity_proven=False,quality_proven=False,deletion_authorized=False)
    return stats


def connect_ro(path):
    path=Path(path).resolve(strict=True)
    if not path.is_file():raise ValueError('SNAPSHOT_FILE_REQUIRED')
    # Only for a caller-provided stable closed copy, never a live database.
    if any(Path(str(path)+suffix).exists() for suffix in ('-wal','-shm','-journal')):
        raise ValueError('STANDALONE_SNAPSHOT_REQUIRED')
    db=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)
    db.execute('pragma query_only=ON')
    return db


def reconcile_files(index_path,reference_path,output_path):
    """Create a new private SQLite file, never overwrite a previous result."""
    output_path=Path(output_path).absolute()
    with closing(connect_ro(index_path)) as index, closing(connect_ro(reference_path)) as reference:
        fd=os.open(output_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        os.close(fd)
        # A failed run rolls back its result table; keep the new file private.
        with closing(sqlite3.connect(output_path.as_uri()+'?mode=rw',uri=True)) as output:
            return reconcile(index,reference,output)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index',type=Path,help='closed local inventory copy')
    parser.add_argument('reference',type=Path,help='closed reference metadata copy')
    parser.add_argument('output',type=Path,help='new private candidate SQLite path')
    args=parser.parse_args(argv)
    try:result=reconcile_files(args.index,args.reference,args.output)
    except (OSError,ValueError,sqlite3.Error):
        parser.exit(2,'Catalog reconciliation failed; inputs were not intentionally changed.\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
