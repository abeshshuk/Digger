"""Turn a YouTube video title into (artist, track title) using the release's
Discogs tracklist. Ported from the matcher used for the likes CSVs."""
import re, difflib, unicodedata

INVIS=re.compile(r'[​-‏‪-‮⁠﻿]')
EMOJI=re.compile(r'[\U0001F000-\U0001FFFF☀-➿️]')
GENERIC={'mix','remix','version','edit','rmx','the','a','vocal','club','original','dub','12','inch',
         'extended','radio','s','of','and','mixes'}
MIXWORD=re.compile(r'\b(mix|remix|rmx|dub|edit|version|vocal|instrumental|acappella|a cappella|bonus beats|beats)\b',re.I)
def clean_artist(a): return re.sub(r'\s*\(\d+\)','',a or '').replace('*','').strip()
def norm(s):
    s=unicodedata.normalize('NFKD',s or '').encode('ascii','ignore').decode().lower().replace('&',' and ')
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',s).split())
def ns(s): return norm(s).replace(' ','')
def base_mix(t):
    mixes=re.findall(r'[\(\[]([^\)\]]*)[\)\]]',t)
    return re.sub(r'[\(\[][^\)\]]*[\)\]]',' ',t).strip(), ' '.join(mixes)
JUNKMIX=re.compile(r'^\s*((19|20)\d\d|\'?\d\d|hq|hd|hq audio|official.*|audio|video|vinyl( rip)?|full (album|ep|lp|track|song|hd)|\d+\s*/\s*\d+|[ab]{1,2}\d?|.*\brecords?\b.*|.*\brecordings\b.*|.*\blabel\b.*|12\'*\s*maxi.*|.*\bmaxi single\b.*)\s*$',re.I)
CATNO=re.compile(r'^\s*[A-Z][A-Z0-9]{1,6}[\s-]?\d{2,}[A-Z]?\s*$')
SEP=re.compile(r'\s+[-–—~|*•]+\s+|\s*--\s*|\s+[-–—]\s*|\s*[–—~•|]\s*')
PARTS=[]
def tidy(yt, artist, strip_year=True):
    s=INVIS.sub('',EMOJI.sub('',yt or ''))
    s=re.sub(r'\.(wmv|mp4|avi|flv|mp3)\b','',s,flags=re.I)
    # "... | Organ | House" -> drop short genre tags at the end; otherwise "|" is a separator
    segs=[x.strip() for x in s.split('|')]
    while len(segs)>1 and len(segs[-1].split())<=2 and not MIXWORD.search(segs[-1]): segs.pop()
    s=' - '.join(x for x in segs if x)
    s=re.sub(r'^\s*(?:[\[\(]\s*\d+\s*/\s*\d+\s*[\]\)]|[AB]{1,2}\d?\s*[-–.:]?)\s+','',s)   # "[3/4] ", "A2 - ", "B1 "
    s=re.sub(r'[\(\[]([^\)\]]*)[\)\]]',lambda m:'' if JUNKMIX.match(m.group(1)) or CATNO.match(m.group(1)) else m.group(0),s)
    s=re.sub(r'\s+rip\b.*$','',s,flags=re.I)
    s=re.sub(r'\s+-\d+\s*$','',s)
    s=re.sub(r'^\s*\d{1,2}\s*[-.]\s+','',s)                      # "06 - Prayer Tower"
    PARTS.clear()
    if strip_year: s=re.sub(r'\s+\'?((19|20)\d\d|\d\d)(\s+[A-Za-z]+){0,2}\s*$','',s)
    # bracket-aware split
    depth=0; buf=''; tmp=[]
    for ch in s:
        if ch in '([': depth+=1
        if ch in ')]': depth=max(0,depth-1)
        buf+= ch if depth==0 or ch not in '-–—~|•*' else {'-':'\x01','–':'\x02','—':'\x03','~':'\x04','|':'\x05','•':'\x06','*':'\x07'}[ch]
    rawparts=[p for p in SEP.split(buf)]
    back=str.maketrans({'\x01':'-','\x02':'–','\x03':'—','\x04':'~','\x05':'|','\x06':'•','\x07':'*'})
    parts=[p.translate(back).strip() for p in rawparts if p.strip()]
    a=norm(artist); ya=None
    # unspaced hyphen "Artist-Title" only when the left side is the artist
    if len(parts)==1 and a and '-' in s:
        l,_,r=s.partition('-')
        if norm(l)==a or ns(l)==ns(artist):
            parts=[l.strip()]+[p.strip() for p in r.split('-') if p.strip()]
    parts=[p for p in parts if not re.match(r'^(feat\.?|ft\.?|featuring)\s',p,re.I)]
    PARTS.extend(parts)
    if len(parts)>=2:
        # find which part is the artist
        idx=None
        for i,p in enumerate(parts):
            if a and (a in norm(p) or (norm(p) and norm(p) in a) or ns(p)[:5]==ns(artist)[:5]): idx=i;break
        if idx is None: idx=0                    # usual "Artist - Title" order
        ya=parts[idx]; rest=[p for i,p in enumerate(parts) if i!=idx]
        title=rest[0]
        for extra in rest[1:]:
            if MIXWORD.search(extra) and '(' not in title: title+=f" ({extra.strip('()[] ')})"
        s=title
    elif a and norm(s).startswith(a+' '):
        # "Two Culture   Hes A Dreamer..." - drop artist words from the front
        words=s.split(); n=len(artist.split()); rest=' '.join(words[n:])
        if rest and not rest.startswith('('): s=rest
    s=re.sub(r'\s+',' ',s).strip(' -–/,')
    # fix "Nasty Girls Rollo's Nasty Mix)" -> missing "("
    if s.endswith(')') and s.count('(')<s.count(')'):
        m=MIXWORD.search(s)
        words=s.split()
        # put "(" before the word group that ends in mix
        s=re.sub(r"^(.*?\S)\s+((?:\S+\s+){0,3}\S*\b(?:Mix|Remix|Dub|Edit)\))$",r"\1 (\2",s,flags=re.I)
    return ya,s

def match(yt_title, tl):
    b_y,m_y=base_mix(yt_title)
    m_y_t=set(norm(m_y).split())-GENERIC
    full_y=set(norm(yt_title).split())
    cands=[]
    for pos,t,dur in tl:
        b_t,m_t=base_mix(t)
        sim=difflib.SequenceMatcher(None,ns(b_t),ns(b_y)).ratio()
        contained=len(ns(b_t))>=4 and (ns(b_t) in ns(b_y) or ns(b_y) in ns(b_t)) and len(ns(b_y))>=4
        m_t_t=set(norm(m_t).split())-GENERIC
        if sim>=0.85 or contained:
            if norm(m_y) and norm(m_y)==norm(m_t):
                cands.append((3,pos,t,dur))          # same mix name word for word, even if generic ("Dub")
            elif m_y_t:
                if m_t_t:
                    ov=len(m_y_t&m_t_t)/max(len(m_y_t),len(m_t_t))
                    if ov>=0.5: cands.append((2+ov,pos,t,dur))
            elif norm(m_y) and m_t_t:
                pass        # video names a mix (e.g. "Original") that isn't this one
            else:
                cands.append((1 if not m_t_t else 0.5,pos,t,dur))
        else:
            # no brackets on YouTube: all words of the Discogs title appear in the video title
            tt=set(norm(t).split())
            if len(tt)>=2 and tt<=full_y and not m_y: cands.append((1.8,pos,t,dur))
    if not cands: return None
    cands.sort(key=lambda x:-x[0]); top=cands[0]
    if top[0]==1.8 and len([x for x in cands if x[0]==1.8])>1:
        # prefer the longest (most specific) title
        best=max([x for x in cands if x[0]==1.8],key=lambda x:len(x[2]))
        return best
    if top[0]<2 and len([x for x in cands if x[0]==top[0]])>1: return None
    if top[0]==0.5 and len(cands)>1: return None
    return top

def base_only(yt_title, tl):
    """Video's song is on the record but its mix isn't (or isn't named): use Discogs spelling of the song."""
    b_y,m_y=base_mix(yt_title)
    for pos,t,dur in tl:
        b_t,_=base_mix(t)
        if len(ns(b_t))>=3 and (difflib.SequenceMatcher(None,ns(b_t),ns(b_y)).ratio()>=0.85 or
                                (ns(b_t) in ns(yt_title) and len(ns(b_t))>=5)):
            first=re.findall(r'[\(\[]([^\)\]]*)[\)\]]',yt_title)
            mix=first[0].strip() if first else ''
            if not mix:
                # "It's My Pleasure Club Mix" -> words after the song name
                tail=yt_title
                for w in b_t.split():
                    tail=re.sub(r'^\W*'+re.escape(w)+r'\b','',tail,count=1,flags=re.I)
                tail=tail.strip(' -–')
                if tail and MIXWORD.search(tail) and len(tail.split())<=6: mix=tail
            return b_t.strip() + (f' ({mix})' if mix else '')
    return None


def secs(d):
    m = re.match(r'^(\d+):(\d\d)$', (d or '').strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


VARIOUS = ('various', 'various artists', 'unknown artist')


def label_video(yt, album_artist, tracklist):
    """tracklist: [(position, title, duration)]. Returns dict(artist, title, position, seconds, src)."""
    art = clean_artist(album_artist)
    various = art.lower() in VARIOUS
    tl = tracklist or []
    # "Mother...Funk Bomb", "Artist … Title", "Artist--Title": the dots/dashes separate artist and title
    if " - " not in (yt or ""):
        yt = re.sub(r"(?<=\w)\s*(?:\.{2,}|…|--+)\s*(?=\w)", " - ", yt or "", count=1)
    m = None
    for sy in (False, True):
        ya, t = tidy(yt, '' if various else art, strip_year=sy)
        m = match(t, tl)
        if m:
            break
    if not m:
        for sy in (False, True):
            tidy(yt, '' if various else art, strip_year=sy)
            for p in list(PARTS):
                m = match(re.sub(r'^\s*[AB]{1,2}\d?\s+', '', p), tl)
                if m:
                    break
            if m:
                break
    ya, t = tidy(yt, '' if various else art, strip_year=True)
    if various:
        art = re.sub(r'\s*\(\d+\)', '', ya) if ya else ''
    if not m and re.fullmatch(r'[A-D]{1,2}\d{0,2}', t.strip()):
        hit = [x for x in tl if x[0].strip().upper() == t.strip().upper()]
        if hit:
            m = (9,) + tuple(hit[0])
    if m:
        out = dict(title=m[2], position=m[1], seconds=secs(m[3]), src='tracklist')
    else:
        b = base_only(t, tl)
        out = dict(title=b or t, position=None, seconds=None, src='song+mix' if b else 'youtube')
    out['title'] = re.sub(r'\s+', ' ', out['title'] or '').strip() or (yt or '')
    out['artist'] = art
    return out
