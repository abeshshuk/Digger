"""Tracklist line parsing and normalisation."""
import re
import unicodedata

SEP_RE = re.compile(r"\s+[-\u2013\u2014\u2012]\s+|\s+[-\u2013\u2014]{2}\s+")
LEAD_RE = re.compile(
    r"""^\s*(?:
        [#*\u2022\u25ba>\-]+\s*                 # bullets
      | \[?\(?\d{1,3}[\.\):\]]\s+               # 01.  1)  [01]
      | \[?\d{1,2}:\d{2}(?::\d{2})?\]?\s*[-\u2013|.]?\s*  # 12:34 or [01:02:03]
      | \[\s*\?*\d*\s*\]\s*                     # [000] [??]
    )""",
    re.X,
)
TRAIL_LABEL_RE = re.compile(r"\s*[\[{]([^\]}]{1,80})[\]}]\s*$")
TRAIL_TS_RE = re.compile(r"\s*[\(\[]?\d{1,2}:\d{2}(?::\d{2})?[\)\]]?\s*$")
VERSION_RE = re.compile(r"\(([^()]*(?:mix|remix|edit|dub|version|rework|vocal|instrumental|reprise|club|edit)[^()]*)\)\s*$", re.I)
JUNK_TITLES = {"id", "unknown", "unknown artist", "n a", "na", "?", "??", "unreleased", "tba", "untitled", "various", "various artists", "unknown track", "untitled track", "no title"}
FEAT_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|vs\.?|x|&|and|with|presents|pres\.)\s+", re.I)


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm(s):
    s = strip_accents(s or "").lower()
    s = s.replace("&", " and ")
    s = re.sub(r"\b(?:the)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_title(title):
    t = re.sub(r"\((?:original|original mix|album version|extended mix|extended|radio edit)\)", "", title, flags=re.I)
    t = re.sub(r"\s*\((?:feat|ft)\.?[^)]*\)", "", t, flags=re.I)
    return norm(t)


def split_artists(artist):
    """'A feat. B & C' -> ['A','B','C'] (used for producer ranking)."""
    parts = FEAT_RE.split(artist)
    out = []
    for p in parts:
        out += [x.strip() for x in re.split(r"\s*,\s*", p) if x.strip()]
    return out


def parse_line(line):
    """Return dict(artist,title,version,label) or None."""
    if not line:
        return None
    s = line.strip()
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", s)     # [[Page|Text]] -> Text
    s = re.sub(r"'''?|<[^>]+>", "", s)            # wiki bold / links / html
    s = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", s)    # wiki external links
    s = re.sub(r"https?://\S+", "", s)
    for _ in range(3):
        s2 = LEAD_RE.sub("", s, count=1)
        if s2 == s:
            break
        s = s2
    s = TRAIL_TS_RE.sub("", s)
    label = None
    m = TRAIL_LABEL_RE.search(s)
    if m and not re.search(r"mix|edit|remix|dub", m.group(1), re.I):
        label = m.group(1).strip()
        s = s[: m.start()]
    s = s.strip()
    parts = SEP_RE.split(s, maxsplit=1)
    if len(parts) != 2:
        # 'Artist "Title"' style
        m2 = re.match(r'^(.+?)\s+["\u201c](.+)["\u201d]$', s)
        if not m2:
            return None
        parts = [m2.group(1), m2.group(2)]
    artist, title = (p.strip().strip('"\u201c\u201d').strip() for p in parts)
    if not artist or not title or len(artist) > 120 or len(title) > 160:
        return None
    if not norm(artist) or not norm(title) or norm(artist) in JUNK_TITLES or norm(title) in JUNK_TITLES:
        return None
    if re.fullmatch(r"[\d:\s.]+", artist):
        return None
    version = None
    vm = VERSION_RE.search(title)
    if vm:
        version = vm.group(1).strip()
    return {"artist": artist, "title": title, "version": version, "label": label}


def parse_block(text, min_tracks=3):
    """Parse a free-text block (description / comment). Returns list of tracks
    only if it looks like a tracklist (>= min_tracks parseable lines)."""
    if not text:
        return []
    tracks = [t for t in (parse_line(l) for l in text.splitlines()) if t]
    return tracks if len(tracks) >= min_tracks else []


def keys(t):
    na = norm(t["artist"])
    nt = norm_title(t["title"])
    base = norm(VERSION_RE.sub("", t["title"])) if t.get("version") else nt
    first_artist = norm(split_artists(t["artist"])[0]) if t["artist"] else na
    return {
        "norm_artist": na,
        "norm_title": nt,
        "track_key": f"{na}|{nt}",              # exact version
        "work_key": f"{first_artist}|{base}",   # any version of the record
    }
