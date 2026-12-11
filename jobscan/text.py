"""Text utilities: HTML to text, name normalisation, term matching, regions."""

from __future__ import annotations

import html
import re
import unicodedata
from html.parser import HTMLParser

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "header", "footer"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1
        elif tag in _BLOCK:
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    # Some APIs (Greenhouse) send HTML that is itself entity-escaped.
    if "&lt;" in s and "<" not in s[:200]:
        s = html.unescape(s)
    p = _Text()
    try:
        p.feed(s)
        p.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", s)
    t = "".join(p.out)
    t = re.sub(r"[ \t ]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()


def strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def ascii_fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


_CO_SUFFIX = r"\b(gmbh|ag|sa|sas|sarl|ltd|limited|inc|corp|corporation|bv|b\.v\.|nv|n\.v\.|oy|ab|as|aps|plc|llc|srl|s\.l\.|co|kg|se|group|technologies|technology)\b\.?"


def norm_company(name: str) -> str:
    s = ascii_fold(name or "").lower()
    s = re.sub(_CO_SUFFIX, " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


_GENDER = r"\((?:[fmwdhxa](?:\s*[/|,]\s*[fmwdhxa])+|all genders?|h/f|f/h|m/f|f/m|w/m/d|m/w/d|f/m/d|m/f/d|w/m/x)\)"


def norm_title(title: str) -> list[str]:
    s = ascii_fold(title or "").lower()
    s = re.sub(_GENDER, " ", s)
    s = s.replace("sr.", "senior").replace("sr ", "senior ")
    s = re.sub(r"[^a-z0-9+]+", " ", s)
    stop = {"the", "a", "an", "and", "of", "for", "in", "at", "to", "with", "m", "f", "d", "w", "x", "h", "all", "genders"}
    # "Photonics IC Designer" and "Photonic IC Designer" are the same role.
    singular = lambda t: t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t
    return [singular(t) for t in s.split() if t not in stop]


def same_role(co_a: str, title_a: str, co_b: str, title_b: str, threshold: float = 0.8) -> bool:
    ca, cb = norm_company(co_a), norm_company(co_b)
    if not ca or not cb or not (ca == cb or ca in cb or cb in ca):
        return False
    a, b = set(norm_title(title_a)), set(norm_title(title_b))
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= threshold


# ---- term matching -------------------------------------------------------
# A term written in ALL CAPS (PIC, MZI, TFLN) is matched case-sensitively as a
# whole word. Other terms are case-insensitive; `prefix=True` lets "photon"
# match "photonics", otherwise the whole word must match ("intern" must not
# match "international").

def _pattern(term: str, prefix: bool) -> re.Pattern:
    if term.isupper() and len(term) <= 6:
        return re.compile(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])")
    tail = "" if prefix else r"(?![a-z])"
    return re.compile(r"(?<![a-z])" + re.escape(term.lower()) + tail, re.I)


class Terms:
    def __init__(self, terms: list[str], prefix: bool = True):
        self.terms = list(terms)
        self._pats = [(t, _pattern(t, prefix)) for t in terms]

    def hits(self, text: str) -> list[str]:
        text = text or ""
        return [t for t, p in self._pats if p.search(text)]

    def any(self, text: str) -> bool:
        return any(p.search(text or "") for _, p in self._pats)


# ---- regions -------------------------------------------------------------

COUNTRY = {
    "CH": ["switzerland", "schweiz", "suisse", "svizzera"],
    "DE": ["germany", "deutschland", "allemagne"],
    "NL": ["netherlands", "the netherlands", "nederland", "holland", "pays-bas"],
    "BE": ["belgium", "belgique", "belgie", "belgien"],
    "FR": ["france"],
    "UK": ["united kingdom", "england", "scotland", "wales", "great britain", "uk"],
    "ES": ["spain", "espana", "espagne"],
    "DK": ["denmark", "danmark"],
    "SE": ["sweden", "sverige"],
    "NO": ["norway", "norge"],
    "FI": ["finland", "suomi"],
    "CA": ["canada"],
}
ISO = {"CH": "CH", "DE": "DE", "NL": "NL", "BE": "BE", "FR": "FR", "GB": "UK", "UK": "UK", "ES": "ES",
       "DK": "DK", "SE": "SE", "NO": "NO", "FI": "FI", "CA": "CA"}
CITY = {
    "CH": ["zurich", "lausanne", "geneva", "geneve", "neuchatel", "basel", "bern", "stafa", "ruschlikon", "dubendorf", "villigen", "lugano", "winterthur", "zug", "rapperswil", "landquart", "alpnach", "baar"],
    "DE": ["berlin", "munich", "munchen", "stuttgart", "aachen", "karlsruhe", "heidelberg", "hanover", "hannover", "dresden", "jena", "ulm", "oberkochen", "frankfurt", "hamburg", "munster", "erlangen", "braunschweig", "ilmenau", "kaiserslautern", "freiburg", "darmstadt", "cologne", "koln", "dortmund", "paderborn", "regensburg", "kiel"],
    "NL": ["eindhoven", "enschede", "delft", "amsterdam", "nijmegen", "veldhoven", "twente", "utrecht", "leiden", "rotterdam", "groningen", "hengelo"],
    "BE": ["leuven", "ghent", "gent", "brussels", "bruxelles", "antwerp", "antwerpen", "liege", "mons", "louvain"],
    "FR": ["paris", "massy", "palaiseau", "grenoble", "lyon", "besancon", "lannion", "rennes", "toulouse", "marseille", "sophia antipolis", "bordeaux", "saclay", "orsay", "nozay", "meylan", "crolles", "lille", "strasbourg", "nancy", "nice"],
    "UK": ["london", "cambridge, uk", "cambridge, england", "oxford", "abingdon", "bristol", "edinburgh", "glasgow", "southampton", "sheffield", "daresbury", "manchester", "bath", "harlow", "caswell", "towcester", "paignton", "bracknell", "reading", "belfast", "ipswich"],
    "ES": ["barcelona", "madrid", "valencia", "castelldefels", "vigo", "seville", "sevilla", "bilbao"],
    "DK": ["copenhagen", "kobenhavn", "lyngby", "aarhus", "odense", "roskilde", "aalborg", "birkerod", "varde"],
    "SE": ["stockholm", "gothenburg", "goteborg", "lund", "linkoping", "kista", "uppsala", "jarfalla", "malmo"],
    "NO": ["oslo", "trondheim", "horten", "bergen", "kjeller"],
    "FI": ["espoo", "helsinki", "tampere", "oulu", "turku"],
    "CA": ["toronto", "ottawa", "montreal", "vancouver", "quebec", "waterloo", "kanata", "burnaby", "sherbrooke", "calgary", "edmonton", "nepean", "mississauga", "markham", "victoria"],
}
_US_STATE = re.compile(r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b")


def region_of(location: str = "", country: str = "", prefer: str | None = None) -> str | None:
    """Map an ATS location to one of the target region codes, or None.

    When a location names several countries ("Netherlands/Germany"), the
    company's home region wins if it is among them, else the first named.
    """
    c = ascii_fold(country or "").strip()
    if c:
        if c.upper() in ISO:
            return ISO[c.upper()]
        cl = c.lower()
        for code, names in COUNTRY.items():
            if cl in names:
                return code
    loc = ascii_fold(location or "")
    ll = loc.lower()
    found: list[tuple[int, str]] = []
    for table in (COUNTRY, CITY):
        for code, names in table.items():
            for n in names:
                m = re.search(r"(?<![a-z])" + re.escape(n) + r"(?![a-z])", ll)
                if m:
                    found.append((m.start(), code))
        if found:
            break
    if not found:
        return None
    codes = [code for _, code in sorted(found)]
    if prefer in codes:
        return prefer
    if (_US_STATE.search(loc) or re.search(r"united states|\busa\b", loc, re.I)) and "CA" in codes and "canada" not in ll:
        codes.remove("CA")  # ", CA" is California
    return codes[0] if codes else None


_NOT_TITLE = re.compile(
    r"\b(degree|msc|m\.sc|phd|ph\.d|experience|years|you|your|we|our|join|apply|application|"
    r"applications|spontaneous|related field|knowledge|ability|skills)\b", re.I)


def looks_like_title(line: str) -> bool:
    """For plain careers pages: does this line read like a job title?"""
    words = line.split()
    if not (2 <= len(words) <= 12) or len(line) > 90:
        return False
    if line.endswith((".", ":", ";", "?", "!", ",")) or not line[0].isupper():
        return False
    return not _NOT_TITLE.search(line)


def clean_page_title(line: str) -> str:
    line = re.sub(r"^(careers?|jobs?|vacanc(y|ies)|open positions?)\s*[-–|:]\s*", "", line, flags=re.I)
    return re.sub(r"\s*\|.*$", "", line).strip()
