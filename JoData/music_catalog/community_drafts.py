# SPDX-License-Identifier: EUPL-1.2
"""Private release drafts; explicit review, never automatic publication."""
import hashlib, html, json, sqlite3, time, re, ipaddress
from datetime import date
from urllib.parse import urlsplit
from uuid import UUID

def fields(obj, required, optional=()):
    if not isinstance(obj,dict) or not set(required)<=set(obj)<=set(required)|set(optional):
        raise ValueError('SCHEMA')
def string(s):
    if not isinstance(s,str) or not s.strip() or len(s)>500 or any(ord(c)<32 for c in s):
        raise ValueError('TEXT')
    return s.strip()
def mbid(s):return str(UUID(s))
def credits(items,prefix,out):
    if not isinstance(items,list) or not 1<=len(items)<=30:raise ValueError('CREDITS')
    for i,c in enumerate(items):
        fields(c,('name',),('mbid','join_phrase'))
        k=prefix+f'.names.{i}'
        out[k+'.name']=string(c['name'])
        out[k+'.artist.name']=string(c['name'])
        if 'mbid' in c:out[k+'.mbid']=mbid(c['mbid'])
        if 'join_phrase' in c:
            j=c['join_phrase']
            if not isinstance(j,str) or len(j)>50 or any(ord(ch)<32 for ch in j):raise ValueError('JOIN')
            out[k+'.join_phrase']=j

def seed(d):
    fields(d,('title','artists','media','source'),('barcode','year','country','label','catalog_number'))
    out={'name':string(d['title'])};credits(d['artists'],'artist_credit',out)
    src=d['source'];fields(src,('kind',),('url',))
    kind=src['kind']
    if kind not in ('CD_BOOKLET','RELEASE_PACKAGING','OFFICIAL_ARTIST_LABEL_PAGE'):raise ValueError('SOURCE')
    if kind=='OFFICIAL_ARTIST_LABEL_PAGE' and 'url' not in src:raise ValueError('SOURCE_URL')
    note={'CD_BOOKLET':'Source: physical CD booklet and track listing.','RELEASE_PACKAGING':'Source: physical release packaging.','OFFICIAL_ARTIST_LABEL_PAGE':'Source: official artist or label page.'}[kind]
    if 'url' in src:
        url=string(src['url']);u=urlsplit(url)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment:raise ValueError('PUBLIC_SOURCE_URL')
        host=u.hostname.rstrip('.').lower()
        try:ipaddress.ip_address(host)
        except ValueError:pass
        else:raise ValueError('PUBLIC_SOURCE_URL')
        if ('.' not in host or host.endswith(('.local','.localhost','.internal','.lan','.home','.test','.invalid'))
                or not re.fullmatch(r'[a-z0-9.-]+',host)
                or not re.fullmatch(r'[a-z]{2,63}',host.rsplit('.',1)[-1])
                or any(not part or part.startswith('-') or part.endswith('-') for part in host.split('.'))):
            raise ValueError('PUBLIC_SOURCE_URL')
        note+=' '+url
    out['edit_note']=note
    if 'barcode' in d:
        b=d['barcode']
        if not isinstance(b,str) or not re.fullmatch(r'[0-9]{8,14}|none',b):raise ValueError('BARCODE')
        out['barcode']=b
    if 'year' in d:
        y=d['year']
        if type(y)!=int or not 1000<=y<=date.today().year+5:raise ValueError('YEAR')
        out['events.0.date.year']=str(y)
    if 'country' in d:
        if not re.fullmatch('[A-Z]{2}',d['country']):raise ValueError('COUNTRY')
        out['events.0.country']=d['country']
    for k in ('label','catalog_number'):
        if k in d:out['labels.0.'+('name' if k=='label' else k)]=string(d[k])
    if not isinstance(d['media'],list) or not 1<=len(d['media'])<=30:raise ValueError('MEDIA')
    for i,m in enumerate(d['media']):
        fields(m,('format','tracks'))
        if m['format'] not in ('CD','Digital Media','12" Vinyl','7" Vinyl','Cassette'):raise ValueError('FORMAT')
        k=f'mediums.{i}';out[k+'.format']=m['format']
        if not isinstance(m['tracks'],list) or not 1<=len(m['tracks'])<=200:raise ValueError('TRACKS')
        for j,t in enumerate(m['tracks']):
            fields(t,('title','number'),('artists','duration_ms','recording_mbid'))
            p=k+f'.track.{j}';out[p+'.name']=string(t['title']);out[p+'.number']=string(t['number'])
            if 'artists' in t:credits(t['artists'],p+'.artist_credit',out)
            if 'duration_ms' in t:
                n=t['duration_ms']
                if type(n)!=int or not 0<n<=86400000:raise ValueError('DURATION')
                out[p+'.length']=str(n)
            if 'recording_mbid' in t:out[p+'.recording']=mbid(t['recording_mbid'])
    return out

def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS release_drafts(
        digest TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL,
        reviewed_at REAL, created_at REAL NOT NULL)""");db.commit()
def save(db,d):
    seed(d)
    payload=json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    digest=hashlib.sha256(payload.encode()).hexdigest()
    with db:db.execute("INSERT OR IGNORE INTO release_drafts VALUES(?,?,'DRAFT',NULL,?)",(digest,payload,time.time()))
    return digest
def review(db,digest,*,source_verified,duplicate_checked):
    if source_verified is not True or duplicate_checked is not True:raise ValueError('REVIEW_REQUIRED')
    with db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT payload,state FROM release_drafts WHERE digest=?",(digest,)).fetchone()
        if not row or row[1]!='DRAFT':raise ValueError('DRAFT_STATE')
        if hashlib.sha256(row[0].encode()).hexdigest()!=digest:raise ValueError('CHANGED_DRAFT')
        seed(json.loads(row[0]))
        if db.execute("UPDATE release_drafts SET state='REVIEWED',reviewed_at=? WHERE digest=? AND state='DRAFT'",(time.time(),digest)).rowcount!=1:raise ValueError('DRAFT_STATE')
def export_form(db,digest):
    row=db.execute("SELECT payload,state FROM release_drafts WHERE digest=?",(digest,)).fetchone()
    if not row or row[1]!='REVIEWED':raise ValueError('REVIEW_REQUIRED')
    if hashlib.sha256(row[0].encode()).hexdigest()!=digest:raise ValueError('CHANGED_DRAFT')
    values=seed(json.loads(row[0]))
    e=html.escape
    hidden='\n'.join(f'<input type="hidden" name="{e(k,quote=True)}" value="{e(v,quote=True)}">' for k,v in values.items())
    visible=''.join(f'<dt>{e(k)}</dt><dd>{e(v)}</dd>' for k,v in values.items())
    return ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'base-uri \'none\'; form-action https://musicbrainz.org">'
            '<title>JoData – MusicBrainz Entwurf</title><h1>Geprüfter Beitragsentwurf</h1>'
            '<p>Vor der Übergabe die folgenden Angaben prüfen. Im MusicBrainz-Editor '
            'erneut prüfen; das Öffnen des Editors veröffentlicht noch nichts.</p><dl>'+visible+
            '</dl><form method="post" enctype="multipart/form-data" action="https://musicbrainz.org/release/add">'+hidden+
            '<button type="submit">Daten an MusicBrainz-Editor übergeben</button></form>')
