# SPDX-License-Identifier: EUPL-1.2
"""Private persistent lookup cache; one MusicBrainz request per bounded tick."""
import json, sqlite3, time, math
from urllib.error import HTTPError, URLError
from email.utils import parsedate_to_datetime
from .music_identity import init, mb_request, mb_candidates, fetch

INTERVAL=1.2
LEASE=60
def setup(db):
    init(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS mb_cache(
      artist_key TEXT,title_key TEXT,candidates TEXT NOT NULL,fetched REAL NOT NULL,
      PRIMARY KEY(artist_key,title_key));
    CREATE TABLE IF NOT EXISTS mb_attempts(
      artist_key TEXT,title_key TEXT,attempts INTEGER NOT NULL,next_due REAL NOT NULL,
      reason TEXT,PRIMARY KEY(artist_key,title_key));
    CREATE TABLE IF NOT EXISTS provider_gate(
      provider TEXT PRIMARY KEY,next_due REAL NOT NULL);
    """)
    db.commit()

def reserve(db, now):
    db.execute("BEGIN IMMEDIATE")
    try:
        g=db.execute("SELECT next_due FROM provider_gate WHERE provider='musicbrainz'").fetchone()
        if g and g[0]>now:
            db.commit();return None
        row=db.execute("""SELECT q.artist_key,q.title_key,q.artist,q.title,coalesce(a.attempts,0)
          FROM lookup_queue q LEFT JOIN mb_cache c USING(artist_key,title_key)
          LEFT JOIN mb_attempts a USING(artist_key,title_key)
          WHERE c.artist_key IS NULL AND (a.next_due IS NULL OR a.next_due<=?)
          ORDER BY coalesce(a.attempts,0),q.artist_key,q.title_key LIMIT 1""",(now,)).fetchone()
        if row:
            a,t,_,_,n=row
            db.execute("INSERT INTO mb_attempts VALUES(?,?,?,?,?) ON CONFLICT(artist_key,title_key) DO UPDATE SET attempts=excluded.attempts,next_due=excluded.next_due,reason=excluded.reason",(a,t,n+1,now+LEASE,"IN_FLIGHT"))
            gate(db,now+LEASE)
        db.commit();return row
    except BaseException:
        db.rollback();raise

def gate(db,due):
    db.execute("INSERT INTO provider_gate VALUES('musicbrainz',?) ON CONFLICT(provider) DO UPDATE SET next_due=excluded.next_due",(due,))

def retry_after(exc,now):
    if not isinstance(exc,HTTPError) or not exc.headers:return 0
    value=exc.headers.get('Retry-After','')
    try:
        delay=float(value)
        return max(0,delay) if math.isfinite(delay) else 0
    except (ValueError,TypeError):
        try:return max(0,parsedate_to_datetime(value).timestamp()-now)
        except (ValueError,TypeError,OverflowError):return 0

def _claim_current(db,a,t,n,reserved_at,now):
    lease_end=reserved_at+LEASE
    if not now<lease_end:return False
    current=db.execute("SELECT attempts,next_due,reason FROM mb_attempts WHERE artist_key=? AND title_key=?",(a,t)).fetchone()
    provider=db.execute("SELECT next_due FROM provider_gate WHERE provider='musicbrainz'").fetchone()
    return current==(n+1,lease_end,"IN_FLIGHT") and provider==(lease_end,)


def tick(db,contact,*,enabled=False,lookup=fetch,clock=time.time):
    if enabled is not True:return "DISABLED"
    if not contact or not contact.strip():return "WAIT_CONTACT"
    setup(db)
    reserved_at=clock()
    row=reserve(db,reserved_at)
    if not row:return "WAIT_OR_COMPLETE"
    a,t,artist,title,n=row
    try:
        data=lookup(mb_request(artist,title,contact),enabled=True)
        if not isinstance(data,dict) or not isinstance(data.get('recordings'),list):
            raise ValueError('INVALID_RESPONSE')
        candidates=mb_candidates(data,artist,title)
    except (HTTPError,URLError,TimeoutError,OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
        now=clock()
        delay=max(60,min(86400,60*2**min(n,10)),retry_after(exc,now))
        reason=('HTTP_'+str(exc.code)) if isinstance(exc,HTTPError) else type(exc).__name__
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not _claim_current(db,a,t,n,reserved_at,now):return "STALE_RESULT"
            db.execute("UPDATE mb_attempts SET next_due=?,reason=? WHERE artist_key=? AND title_key=?",(now+delay,reason,a,t))
            gate(db,now+delay)
        return "WAIT_RETRY"
    now=clock()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not _claim_current(db,a,t,n,reserved_at,now):return "STALE_RESULT"
        db.execute("INSERT INTO mb_cache VALUES(?,?,?,?)",(a,t,json.dumps(candidates,ensure_ascii=False),now))
        db.execute("UPDATE lookup_queue SET state=? WHERE artist_key=? AND title_key=?",("CANDIDATES" if candidates else "NO_EXACT_CANDIDATE",a,t))
        db.execute("DELETE FROM mb_attempts WHERE artist_key=? AND title_key=?",(a,t))
        gate(db,now+INTERVAL)
    return "CACHED"
