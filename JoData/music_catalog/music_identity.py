# SPDX-License-Identifier: EUPL-1.2
"""Read-only public metadata lookup. External requests opt-in; no submission."""
import json,re,sqlite3,unicodedata,uuid
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.parse import urlencode,urlsplit

MB_ENDPOINT='https://musicbrainz.org/ws/2/recording'
ACOUSTID_ENDPOINT='https://api.acoustid.org/v2/lookup'


def norm(s):return ' '.join(unicodedata.normalize('NFKC',s or '').casefold().split())
def quoted(s):return '"'+str(s).replace('\\','\\\\').replace('"','\\"')+'"'


def _text(s,limit=500):
    if type(s) is not str or not s.strip() or len(s)>limit or any(ord(c)<32 or ord(c)==127 for c in s):
        raise ValueError('INVALID_LOOKUP_INPUT')
    return s


def mb_request(artist,title,contact):
    contact=_text(contact)
    query='artist:'+quoted(_text(artist))+' AND recording:'+quoted(_text(title))
    return Request(MB_ENDPOINT+'?'+urlencode({'query':query,'fmt':'json','limit':10}),
                   headers={'User-Agent':'JoData/0.1 ('+contact+')','Accept':'application/json'})


def acoustid_request(fingerprint,duration,key,user_key=None):
    if (type(fingerprint) is not str or not 1<=len(fingerprint)<=65536
            or not re.fullmatch(r'[A-Za-z0-9_-]+',fingerprint)
            or type(duration) is not int or not 1<=duration<=86400):
        raise ValueError('INVALID_LOOKUP_INPUT')
    headers={'Acoustid-App-Key':_text(key,500),'Content-Type':'application/x-www-form-urlencoded'}
    if user_key is not None:headers['Acoustid-User-Key']=_text(user_key,500)
    return Request(ACOUSTID_ENDPOINT,data=urlencode({'fingerprint':fingerprint,'duration':duration,
                   'meta':'recordings','format':'json'}).encode(),headers=headers,method='POST')


def mb_candidates(data,artist,title):
    _text(artist);_text(title)
    if type(data) is not dict or type(data.get('recordings')) is not list or len(data['recordings'])>100:
        raise ValueError('INVALID_RESPONSE')
    out=[]
    for r in data['recordings']:
        try:
            if type(r) is not dict:raise ValueError('INVALID_RESPONSE')
            ident=str(uuid.UUID(r['id']))
            rt=_text(r['title'])
            credits=r['artist-credit']
            if type(credits) is not list or not 1<=len(credits)<=100:raise ValueError('INVALID_RESPONSE')
            chunks=[]
            for c in credits:
                if type(c) is not dict:raise ValueError('INVALID_RESPONSE')
                name=c.get('name')
                if name is None:name=c.get('artist',{}).get('name')
                join=c.get('joinphrase','')
                if type(join) is not str or len(join)>100 or any(ord(x)<32 for x in join):
                    raise ValueError('INVALID_RESPONSE')
                chunks.append(_text(name)+join)
            credit=''.join(chunks)
            score=r.get('score');length=r.get('length');first=r.get('first-release-date')
            if score is not None and (type(score) is not int or not 0<=score<=100):
                raise ValueError('INVALID_RESPONSE')
            if length is not None and (type(length) is not int or not 0<=length<=86400000):
                raise ValueError('INVALID_RESPONSE')
            if first is not None and (type(first) is not str or not re.fullmatch(r'\d{4}(?:-\d{2}){0,2}',first)):
                raise ValueError('INVALID_RESPONSE')
        except (KeyError,ValueError,TypeError,AttributeError) as exc:
            raise ValueError('INVALID_RESPONSE') from exc
        if norm(rt)==norm(title) and norm(credit)==norm(artist):
            out.append({'mbid':ident,'score':score,'title':rt,'artist':credit,
                        'length_ms':length,'first_release_date':first,'state':'METADATA_CANDIDATE'})
    return out


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def fetch(req,*,enabled=False,opener=None):
    if enabled is not True:raise PermissionError('EXTERNAL_LOOKUP_DISABLED')
    url=urlsplit(req.full_url)
    endpoint=req.full_url.split('?')[0]
    if (url.fragment or url.username or url.password or
            not ((endpoint==MB_ENDPOINT and req.get_method()=='GET' and req.data is None)
                 or (req.full_url==ACOUSTID_ENDPOINT and req.get_method()=='POST' and req.data is not None))):
        raise ValueError('ENDPOINT_NOT_ALLOWED')
    opener=opener or build_opener(NoRedirect()).open
    with opener(req,timeout=12) as res:
        raw=res.read(2*1024*1024+1)
        if len(raw)>2*1024*1024:raise ValueError('RESPONSE_TOO_LARGE')
        return json.loads(raw)


def init(db):
    db.execute('create table if not exists lookup_queue(artist_key text,title_key text,artist text,title text,state text default "PENDING",primary key(artist_key,title_key))')
    db.commit()


def enqueue(db,artist,title):
    """Add an explicitly selected metadata-only lookup to the private cache."""
    a,t=norm(_text(artist)),norm(_text(title))
    with db:
        return db.execute("""INSERT OR IGNORE INTO lookup_queue
            (artist_key,title_key,artist,title) VALUES(?,?,?,?)""",
            (a,t,artist,title)).rowcount==1
