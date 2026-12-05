"""Gather upcoming events near 8 Rivington St into data/events.json.

Usage: python3 tools/refresh/events.py [out=data/events.json]

Each source is tried on its own; one that fails or changes its page is skipped
and named in the file, so the rest still come through. Events more than about
a mile away, or more than three weeks out, are left out. If every source fails,
the previous file is kept with past events dropped.
"""
import datetime as dt, html, json, math, os, re, sys, urllib.request
from zoneinfo import ZoneInfo

OUT = sys.argv[1] if len(sys.argv) > 1 else 'data/events.json'
NY = ZoneInfo('America/New_York')
HOME = (40.72203, -73.99198)
NOW = dt.datetime.now(NY)
HORIZON = NOW + dt.timedelta(days=21)
UA = 'Mozilla/5.0 (compatible; RivingtonRobot/1.0; weekly neighborhood calendar)'

# Neighborhoods counted as "near" on DoNYC (its own district names).
NEAR_DISTRICTS = ('lower east side', 'east village', 'chinatown', 'nolita', 'little italy', 'soho', 'noho', 'bowery', 'two bridges')
SOURCES = [
    dict(name='Bowery Ballroom', url='https://www.boweryballroom.com/events', kind='mercuryeast', venue='Bowery Ballroom',
         address='6 Delancey St', near='2 min walk'),
    dict(name='Mercury Lounge', url='https://www.mercuryloungenyc.com/events', kind='mercuryeast', venue='Mercury Lounge',
         address='217 E Houston St', near='4 min walk'),
    dict(name='DoNYC', url='https://donyc.com/events', kind='donyc'),
    dict(name='Resident Advisor', url='https://ra.co/graphql', kind='ra'),
    # Dice: routed through ScraperAPI's residential pool (SCRAPERAPI_KEY env
    # var, set from the GitHub Actions secret). Free tier gives 1000 credits/mo;
    # one weekly refresh uses ~25-55, so there's plenty of headroom. If the env
    # var is missing, from_dice's probes 403 (Cloudflare) and the source fails
    # cleanly without taking anything else down.
    dict(name='Dice', url='https://api.dice.fm/unlogged_discovery/events', kind='dice'),
]
DONYC_DAYS = 14   # days ahead to read
DONYC_PAGES = 15  # pages per day at most (20 events a page, city-wide)

# RA (and other sources) don't always include a venue address. These are the
# nearby RA-listed venues (walking distance from 8 Rivington St) with their
# addresses and walk times baked in, so events at them get full location info
# without a separate lookup. When RA returns an address, we also keep events
# whose address contains a nearby street (see NEAR_STREETS).
NEARBY_VENUES = {
    # name (lowercased, stripped) -> (address, approx walk time)
    'the box': ('189 Chrystie St', '4 min walk'),
    'mehanata': ('113 Ludlow St', '3 min walk'),
    'mehanata bulgarian bar': ('113 Ludlow St', '3 min walk'),
    'nublu 151': ('151 Avenue C', '12 min walk'),
    'nublu classic': ('62 Avenue C', '10 min walk'),
    'berlin': ('25 Avenue A', '7 min walk'),
    'berlin under a': ('25 Avenue A', '7 min walk'),
    '169 bar': ('169 E Broadway', '8 min walk'),
    "paul's baby grand": ('54 Freeman Alley', '4 min walk'),
    'bowery electric': ('327 Bowery', '6 min walk'),
    'niagara': ('112 Avenue A', '8 min walk'),
    'pianos': ('158 Ludlow St', '4 min walk'),
    'mercury lounge': ('217 E Houston St', '4 min walk'),
    'bowery ballroom': ('6 Delancey St', '2 min walk'),
    'fat baby': ('112 Rivington St', '1 min walk'),
    'hotel chantelle': ('92 Ludlow St', '3 min walk'),
    'public hotel': ('215 Chrystie St', '3 min walk'),
    'public records': ('233 Butler St, Brooklyn', ''),  # kept for name match; filtered by distance below
    'metrograph': ('7 Ludlow St', '6 min walk'),
    '(le) poisson rouge': ('158 Bleecker St', '14 min walk'),
    'le poisson rouge': ('158 Bleecker St', '14 min walk'),
    'webster hall': ('125 E 11th St', '14 min walk'),
    'bar goto': ('245 Eldridge St', '5 min walk'),
    "beverly's": ('297 Grand St', '7 min walk'),
    'home sweet home': ('131 Chrystie St', '4 min walk'),
    'bijou': ('144 Grand St', '8 min walk'),
    '177 essex': ('177 Essex St', '5 min walk'),
    'baby grand': ('54 Freeman Alley', '4 min walk'),
    'clockwork': ('21 Essex St', '4 min walk'),
    'sovereign house': ('107 Avenue D', '13 min walk'),
    'the delancey': ('168 Delancey St', '6 min walk'),
    'ludlow house': ('139 Ludlow St', '3 min walk'),
    'arlene’s grocery': ('95 Stanton St', '3 min walk'),
    "arlene's grocery": ('95 Stanton St', '3 min walk'),
    'rockwood music hall': ('196 Allen St', '4 min walk'),
    'baby’s all right': ('146 Broadway, Brooklyn', ''),  # name match; filtered by distance
    "baby's all right": ('146 Broadway, Brooklyn', ''),
    'the sultan room': ('234 Starr St, Brooklyn', ''),
    'nowadays': ('56-06 Cooper Ave, Ridgewood', ''),
    'elsewhere': ('599 Johnson Ave, Brooklyn', ''),
    'house of yes': ('2 Wyckoff Ave, Brooklyn', ''),
}
# Street-name tokens that mean an address is within our walking circle. Used
# when RA gives us an address but the venue name isn't in the list above.
NEAR_STREETS = re.compile(
    r'\b('
    r'rivington|orchard|ludlow|stanton|clinton|attorney|ridge|pitt|essex|norfolk|suffolk|eldridge|allen|forsyth|'
    r'chrystie|bowery|elizabeth|mott|mulberry|kenmare|prince|spring|broome|grand|hester|canal|delancey|'
    r'bleecker|bond|great jones|lafayette|crosby|cooper sq|astor pl|st marks|freeman al|freeman alley|'
    r'(?:e(?:ast)?\.?\s*)?(?:1st|2nd|3rd|4th|5th|6th|7th|8th|9th|10th|11th|12th|13th|14th)\s+st|'
    r'ave(?:nue)?\s*[abcd]\b|'
    r'e\s*houston|east\s*houston|w\s*houston|west\s*houston|houston\s+st'
    r')\b',
    re.I,
)
# RA area 8 is "New York" (confirmed by probing 2026-12-03). If that ever
# stops looking like NYC — RA has renumbered areas in the past — we fall
# back to sweeping 1-200 for an id whose first result reads as NY.
RA_AREA_NYC = 8
RA_AREA_SCAN = [i for i in range(1, 200) if i != RA_AREA_NYC]
# Addresses containing any of these strings are outside our walking circle
# even when a street-name token (Grand, Houston, etc.) matches.
RA_OUTER_BOROUGH = re.compile(r'\b(brooklyn|queens|bronx|staten island|ridgewood|yonkers|jersey|hoboken)\b', re.I)
RA_PAGE_SIZE = 100
RA_MAX_PAGES = 20


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'text/html,application/json,*/*'})
    return urllib.request.urlopen(req, timeout=40).read().decode('utf-8', 'replace')


def miles(la, lo):
    a, b, c, d = map(math.radians, (HOME[0], HOME[1], la, lo))
    x = math.sin((c - a) / 2) ** 2 + math.cos(a) * math.cos(c) * math.sin((d - b) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(x))


def when(s):
    """ISO date or date-time -> aware datetime in New York, or None."""
    if not s:
        return None
    s = str(s).strip().replace('Z', '+00:00')
    try:
        d = dt.datetime.fromisoformat(s)
    except ValueError:
        try:
            d = dt.datetime.combine(dt.date.fromisoformat(s[:10]), dt.time(0))
        except ValueError:
            return None
    return d.replace(tzinfo=NY) if d.tzinfo is None else d.astimezone(NY)


def clean(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', str(s or '')))).strip()


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


MONTHS = {m: i for i, m in enumerate(['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september',
                                      'october', 'november', 'december'], 1)}


def from_mercuryeast(src, page):
    """Bowery Ballroom and Mercury Lounge list shows as 'Name | 24 November 7:00 PM'."""
    out, seen = [], set()
    for url, title in re.findall(r'<div class="tw-name">\s*<a href="([^"]+)"[^>]*title="Event Name - ([^"]+)"', page):
        m = re.match(r'(.+?) \| (\d{1,2}) ([A-Za-z]+) (\d{1,2}):(\d{2}) ([AP]M)', html.unescape(title))
        if not m or m.group(3).lower() not in MONTHS:
            continue
        mon, day = MONTHS[m.group(3).lower()], int(m.group(2))
        year = NOW.year + (1 if mon < NOW.month - 1 else 0)
        hour = int(m.group(4)) % 12 + (12 if m.group(6) == 'PM' else 0)
        try:
            start = dt.datetime(year, mon, day, hour, int(m.group(5)), tzinfo=NY)
        except ValueError:
            continue
        if (url, start) in seen:
            continue
        seen.add((url, start))
        out.append(dict(name=clean(m.group(1)), start=start, end=None, venue=src['venue'], address=src['address'],
                        url=url if url.startswith('https://') else src['url'], source=src['name'], near=src['near']))
    return out


DONYC_EVENT = re.compile(r'title:"((?:[^"\\]|\\.)*)",permalink:"(/events/[^"]+)".*?'
                         r'tz_adjusted_begin_time:"([^"]+)",tz_adjusted_end_time:(null|"[^"]*"),event_type:"([a-z_]+)".*?'
                         r'category:(null|"[^"]*").*?venue:\{id:\d+,title:"((?:[^"\\]|\\.)*)",.*?district_name:(null|"[^"]*"),'
                         r'.*?area_name:(null|"[^"]*")', re.S)


def from_donyc(src, _page):
    """DoNYC's day pages carry their listings as data; keep the ones in nearby neighborhoods."""
    import time
    out = []
    for d in range(DONYC_DAYS):
        day = (NOW + dt.timedelta(days=d)).date()
        for pg in range(1, DONYC_PAGES + 1):
            url = f'https://donyc.com/events/{day.year}/{day.month}/{day.day}' + (f'?page={pg}' if pg > 1 else '')
            try:
                page = get(url)
            except Exception:
                break
            time.sleep(0.4)
            chunks = re.split(r'\{id:\d+,type:"event",', page)[1:]  # one chunk per listing
            found = [m.groups() for m in (DONYC_EVENT.search(c) for c in chunks) if m]
            for title, link, begin, end, kind, cat, venue, district, area in found:
                where = ' '.join(x.strip('"') for x in (district, area) if x != 'null').lower()
                if not any(n in where for n in NEAR_DISTRICTS):
                    continue
                start = when(begin)
                if kind != 'single_day' and start:  # a run of shows: list it on this day only
                    continue
                out.append(dict(name=clean(json.loads('"' + title + '"')), start=start,
                                end=when(end.strip('"')) if end != 'null' else None,
                                venue=clean(json.loads('"' + venue + '"')), address='', url='https://donyc.com' + link,
                                source='DoNYC', near=district.strip('"') if district != 'null' else '',
                                category=cat.strip('"') if cat != 'null' else ''))
            if f'page={pg + 1}' not in page:
                break
    return out


RA_QUERY = (
    'query GET_EVENT_LISTINGS($filters: FilterInputDtoInput, '
    '$filterOptions: FilterOptionsInputDtoInput, $page: Int, $pageSize: Int) { '
    'eventListings(filters: $filters, filterOptions: $filterOptions, pageSize: $pageSize, page: $page) { '
    'data { event { id title date startTime endTime contentUrl venue { name address area { name } } '
    'artists { name } } } totalResults } }'
)


def _ra_post(url, area, start_d, end_d, page):
    body = json.dumps({
        'operationName': 'GET_EVENT_LISTINGS',
        'query': RA_QUERY,
        'variables': {
            'filters': {
                'areas': {'eq': area},
                'listingDate': {'gte': start_d, 'lte': end_d},
            },
            'filterOptions': {'genre': True},
            'pageSize': RA_PAGE_SIZE,
            'page': page,
        },
    }).encode('utf-8')
    req = urllib.request.Request(url, data=body, headers={
        'User-Agent': UA,
        'Content-Type': 'application/json',
        'Accept': '*/*',
        'Origin': 'https://ra.co',
        'Referer': 'https://ra.co/events/us/newyork',
    })
    raw = urllib.request.urlopen(req, timeout=40).read().decode('utf-8', 'replace')
    return raw


def from_ra(src, _page):
    """RA's internal GraphQL (ra.co/graphql) for the events listings page."""
    import time
    out = []
    start_d = NOW.date().isoformat()
    end_d = HORIZON.date().isoformat()
    def looks_like_nyc(addr):
        lo = (addr or '').lower()
        return 'new york' in lo or ', ny ' in lo + ' ' or lo.endswith(', ny') or ' ny,' in lo or 'ny 1' in lo

    def probe(area):
        raw = _ra_post(src['url'], area, start_d, end_d, 1)
        resp = json.loads(raw)
        listings = ((resp.get('data') or {}).get('eventListings') or {})
        sample = (listings.get('data') or [])
        addr = ''
        if sample:
            addr = ((sample[0].get('event') or {}).get('venue') or {}).get('address') or ''
        return listings.get('totalResults') or 0, addr

    chosen = None
    try:
        total, addr = probe(RA_AREA_NYC)
        if total and looks_like_nyc(addr):
            chosen = RA_AREA_NYC
            print(f'  RA area={RA_AREA_NYC}: NYC confirmed (total {total})')
    except Exception as e:
        print(f'  RA area={RA_AREA_NYC}: probe raised {type(e).__name__}')
    if chosen is None:
        print(f'  RA area {RA_AREA_NYC} no longer looks like NYC; scanning fallback...')
        for area in RA_AREA_SCAN:
            try:
                total, addr = probe(area)
            except Exception:
                continue
            if total and looks_like_nyc(addr):
                print(f'  RA area={area}: NYC match on scan, sample={addr!r}')
                chosen = area
                break
            time.sleep(0.05)
    if chosen is None:
        raise RuntimeError('RA: no area id returned a NY/New York sample address')
    for pg in range(1, RA_MAX_PAGES + 1):
        raw = _ra_post(src['url'], chosen, start_d, end_d, pg)
        resp = json.loads(raw)
        listings = ((resp.get('data') or {}).get('eventListings') or {})
        items = listings.get('data') or []
        if not items:
            break
        for item in items:
            ev = item.get('event') or {}
            venue = ev.get('venue') or {}
            vname = clean(venue.get('name') or '')
            vaddr = clean(venue.get('address') or '')
            vkey = vname.lower()
            nearby = NEARBY_VENUES.get(vkey)
            if not nearby:
                for k, v in NEARBY_VENUES.items():
                    if k in vkey:
                        nearby = v
                        break
            if nearby:
                addr, walk = nearby
                if not walk:
                    continue  # name-only entries kept to block Brooklyn/Ridgewood look-alikes
            elif vaddr and NEAR_STREETS.search(vaddr) and not RA_OUTER_BOROUGH.search(vaddr):
                addr, walk = vaddr, ''
            else:
                continue
            start_dt = when(ev.get('startTime') or ev.get('date'))
            if not start_dt:
                continue
            end_dt = when(ev.get('endTime'))
            url_full = ev.get('contentUrl') or ''
            if url_full and not url_full.startswith('http'):
                url_full = 'https://ra.co' + url_full
            artists = [clean(a.get('name') or '') for a in (ev.get('artists') or [])[:4]]
            artists = [a for a in artists if a]
            title = clean(ev.get('title') or '')
            if artists:
                artist_str = ', '.join(artists)
                if artist_str.lower() not in title.lower() and title.lower() not in artist_str.lower():
                    title = f'{title} — {artist_str}' if title else artist_str
                elif not title:
                    title = artist_str
            if not title:
                title = vname or 'Untitled event'
            out.append(dict(
                name=title,
                start=start_dt,
                end=end_dt,
                venue=vname,
                address=addr,
                url=url_full,
                source='Resident Advisor',
                near=walk,
                category='DJ / Parties',
            ))
        total = listings.get('totalResults') or 0
        if len(items) < RA_PAGE_SIZE or (total and pg * RA_PAGE_SIZE >= total):
            break
        time.sleep(0.5)
    return out


def _via_scraperapi(url, render=False, premium=False):
    """Wrap a target URL to route it through ScraperAPI when SCRAPERAPI_KEY is
    set. Without the env var, returns the URL unchanged.
    Credits per request: basic 1, premium 10, render 10, render+premium 25.
    """
    import urllib.parse
    key = os.environ.get('SCRAPERAPI_KEY')
    if not key:
        return url
    params = {'api_key': key, 'url': url}
    if render:
        params['render'] = 'true'
    if premium:
        params['premium'] = 'true'
        params['country_code'] = 'us'
    return 'http://api.scraperapi.com/?' + urllib.parse.urlencode(params)


def _dice_try(url, accept='application/json, text/html, */*', render=False, premium=False, timeout=40):
    """GET a Dice URL, routed through ScraperAPI when SCRAPERAPI_KEY is present.
    Returns (status, body, err).
    """
    fetched_url = _via_scraperapi(url, render=render, premium=premium)
    req = urllib.request.Request(fetched_url, headers={
        'User-Agent': UA,
        'Accept': accept,
        'Accept-Language': 'en-US,en;q=0.9',
        'Referer': 'https://dice.fm/',
    })
    try:
        resp = urllib.request.urlopen(req, timeout=max(timeout, 90 if render else timeout))
        return resp.status, resp.read().decode('utf-8', 'replace'), None
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b'').decode('utf-8', 'replace'), str(e)
    except Exception as e:
        return 0, '', f'{type(e).__name__}: {str(e)[:200]}'


def from_dice(src, _page):
    """Dice.fm events. Tries the internal unlogged_discovery API first, then falls
    back to scraping the embedded Next.js data from the browse page. Dice is
    behind Cloudflare and may 403 datacenter IPs; the source fails loudly then.
    """
    import time
    out = []
    using_scraperapi = bool(os.environ.get('SCRAPERAPI_KEY'))
    print(f'  Dice: SCRAPERAPI_KEY {"present" if using_scraperapi else "MISSING"}')
    tried = []
    # Only probe the api.dice.fm endpoint when we DON'T have ScraperAPI — with
    # the residential pool, previous tests showed it still returns nothing, so
    # the 30 credits are wasted. Go straight to render instead.
    api_variants = [] if using_scraperapi else [
        f'{src["url"]}?filter[cities][]=new-york&page[size]=100',
        f'{src["url"]}?filters[cities]=new-york&page_size=100',
        f'{src["url"]}?city=new-york&page_size=100',
    ]
    items = []
    for u in api_variants:
        status, body, err = _dice_try(u, premium=using_scraperapi)
        tried.append(f'{u.split("?",1)[1][:40]} -> {status}')
        if status != 200 or not body:
            continue
        try:
            doc = json.loads(body)
        except Exception:
            continue
        # The feed uses {data: [...]} or {events: [...]} depending on version
        items = doc.get('data') or doc.get('events') or []
        if items:
            print(f'  Dice api hit: {u.split("?",1)[1][:60]} returned {len(items)} items')
            break
    if not items:
        # 2) Fallback: fetch the browse page and extract event data. Dice's
        #    current browse page (Next.js app router) streams data via
        #    self.__next_f.push(...) chunks. We stitch those together and look
        #    for event-shaped dicts in them. Older __NEXT_DATA__ is tried too.
        # Coordinates-centered browse URL — Dice supports <city>:<lat>:<lng>
        # format which should bias results toward 8 Rivington St.
        status, body, err = _dice_try(
            'https://dice.fm/browse/new-york:40.7220:-73.9920',
            render=using_scraperapi,
            premium=using_scraperapi,
            timeout=90,
        )
        print(f'  Dice browse fallback: HTTP {status}, body {len(body)} bytes, err={err}')
        # After render, event data lives in schema.org JSON-LD scripts.
        for jld in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', body, re.S):
            try:
                node = json.loads(jld)
            except Exception:
                continue
            nodes = node if isinstance(node, list) else [node]
            for n in nodes:
                if isinstance(n, dict) and n.get('@type') == 'Event':
                    items.append({
                        'name': n.get('name'),
                        'startDate': n.get('startDate'),
                        'endDate': n.get('endDate'),
                        'url': n.get('url') or n.get('@id'),
                        'venue': (n.get('location') or {}),
                    })
        print(f'  Dice browse rendered: {len(items)} Event JSON-LD entries so far')
        # Diagnostic: how does the rendered DOM actually structure events?
        ev_links = re.findall(r'href="(/event/[^"]+)"', body)
        time_tags = re.findall(r'<time[^>]*datetime="([^"]+)"', body)
        print(f'  Dice diag: /event/ hrefs={len(ev_links)}, <time datetime=> tags={len(time_tags)}')
        # Parse each browse-event-card chunk for title / date / venue / href.
        # Dice's current class names (Dec 2026): Title-sc-, DateText-sc-,
        # Venue-sc-. If they rename, the parser prints a diag and falls through.
        cards = re.split(r'data-testid="browse-event-card"', body)[1:]
        print(f'  Dice diag: {len(cards)} browse-event-card chunks')
        for card in cards:
            # Cap each card's scan to the next card boundary (a few KB)
            card = card[:5000]
            href_m = re.search(r'href="(/event/[^"?]+)', card)
            title_m = re.search(r'Title-sc[^"]*"[^>]*>([^<]+)</div>', card)
            date_m = re.search(r'DateText-sc[^"]*"[^>]*>([^<]+)</div>', card)
            venue_m = re.search(r'Venue-sc[^"]*"[^>]*>([^<]+)</div>', card)
            if not (href_m and title_m and venue_m):
                continue
            items.append({
                'name': clean(title_m.group(1)),
                'date_text': clean(date_m.group(1)) if date_m else '',
                'venue': {'name': clean(venue_m.group(1))},
                'url': 'https://dice.fm' + href_m.group(1),
            })
        print(f'  Dice browse: parsed {len(items)} cards (title+date+venue+href)')
        # Dump the unique venue names so we can see Dice's geographic spread
        venue_names = sorted({(i.get('venue') or {}).get('name', '?') for i in items})
        print(f'  Dice diag venues on page ({len(venue_names)}): {venue_names[:40]}')
        candidates = []
        m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', body, re.S)
        if m:
            candidates.append(m.group(1))
        # Streaming chunks: self.__next_f.push([1,"<json string>"])
        for s in re.findall(r'self\.__next_f\.push\(\[\d+,\s*"((?:[^"\\]|\\.)*)"\]\)', body):
            try:
                candidates.append(s.encode('utf-8').decode('unicode_escape'))
            except Exception:
                pass
        # Some pages stash a plain JSON blob in a script tag with event data
        for s in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', body, re.S):
            candidates.append(s)
        print(f'  Dice browse: {len(candidates)} script payloads to scan ({sum(len(c) for c in candidates)} chars total)')
        for chunk in candidates:
            # Each chunk may be plain JSON, or a Next.js RSC payload mixing JSON
            # fragments with marker lines. Find any {...} object substrings that
            # parse and look like event data.
            for obj_match in re.finditer(r'\{(?:[^{}]|(?:\{[^{}]*\}))*\}', chunk):
                frag = obj_match.group(0)
                if '"date"' not in frag and '"start_date"' not in frag and '"startDate"' not in frag:
                    continue
                if '"venue"' not in frag and '"venues"' not in frag:
                    continue
                try:
                    node = json.loads(frag)
                except Exception:
                    continue
                if isinstance(node, dict) and (node.get('date') or node.get('startDate') or node.get('start_date')) \
                        and (node.get('venue') or node.get('venues')):
                    items.append(node)
            # Also try full-JSON parse and walk, in case the chunk is one big doc
            try:
                doc = json.loads(chunk)
            except Exception:
                doc = None
            if doc is not None:
                for node in walk(doc):
                    if isinstance(node, dict) and (node.get('date') or node.get('startDate') or node.get('start_date')) \
                            and (node.get('venue') or node.get('venues')):
                        items.append(node)
        # Dedup by id/url
        seen_ids = set()
        uniq = []
        for n in items:
            key = n.get('id') or n.get('url') or json.dumps(n, sort_keys=True)[:200]
            if key in seen_ids:
                continue
            seen_ids.add(key)
            uniq.append(n)
        items = uniq
        print(f'  Dice browse: extracted {len(items)} unique event-shaped nodes')
    if not items:
        # 3) Last resort: sitemap. dice.fm publishes event URLs in sitemap-events.xml.
        sitemap_urls = [
            'https://dice.fm/sitemap-events.xml',
            'https://dice.fm/sitemap/events.xml',
            'https://dice.fm/sitemap.xml',
        ]
        for sm in sitemap_urls:
            status, body, err = _dice_try(sm, accept='application/xml, */*')
            print(f'  Dice sitemap {sm.rsplit("/",1)[1]}: HTTP {status}, body {len(body)}')
            if status == 200 and body:
                event_urls = re.findall(r'<loc>(https://dice\.fm/event/[^<]+)</loc>', body)[:200]
                print(f'    found {len(event_urls)} event URLs in sitemap')
                for eurl in event_urls[:50]:  # only scrape 50 to keep runtime sane
                    time.sleep(0.2)
                    s2, b2, _ = _dice_try(eurl, accept='text/html, */*')
                    if s2 != 200:
                        continue
                    # Each event page has schema.org Event JSON-LD
                    for jld in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', b2, re.S):
                        try:
                            node = json.loads(jld)
                        except Exception:
                            continue
                        nodes = node if isinstance(node, list) else [node]
                        for n in nodes:
                            if isinstance(n, dict) and n.get('@type') == 'Event':
                                items.append({
                                    'name': n.get('name'),
                                    'startDate': n.get('startDate'),
                                    'endDate': n.get('endDate'),
                                    'url': eurl,
                                    'venue': (n.get('location') or {}),
                                })
                break
    if not items:
        print(f'  Dice: no events via api, browse, or sitemap; probes: {tried}')
        return []
    for ev in items:
        venue = ev.get('venue') or (ev.get('venues') or [{}])[0] or {}
        vname = clean(venue.get('name') or '')
        # Schema.org JSON-LD stores address under venue.address which can be a
        # string or {streetAddress, addressLocality, addressRegion, postalCode}
        addr_raw = venue.get('address') or (venue.get('location') or {}).get('address')
        if isinstance(addr_raw, dict):
            parts = [addr_raw.get('streetAddress'), addr_raw.get('addressLocality'),
                     addr_raw.get('addressRegion'), addr_raw.get('postalCode')]
            vaddr = clean(', '.join(str(p) for p in parts if p))
        else:
            vaddr = clean(addr_raw or '')
        vkey = vname.lower()
        nearby = NEARBY_VENUES.get(vkey)
        if not nearby:
            for k, v in NEARBY_VENUES.items():
                if k in vkey:
                    nearby = v
                    break
        if nearby:
            addr, walk_time = nearby
            if not walk_time:
                continue
        elif vaddr and NEAR_STREETS.search(vaddr) and not RA_OUTER_BOROUGH.search(vaddr):
            addr, walk_time = vaddr, ''
        else:
            # Dice often gives venue lat/lng too; keep it if it's close enough
            loc = (venue.get('location') or venue.get('coords') or {})
            try:
                la, lo = float(loc.get('lat') or loc.get('latitude')), float(loc.get('lng') or loc.get('longitude'))
            except (TypeError, ValueError):
                continue
            if miles(la, lo) > 1.0:
                continue
            addr, walk_time = vaddr, ''
        # Date: prefer ISO fields (JSON-LD/API), fall back to parsing Dice's
        # browse-card date text like "Sun, Dec 20" or "Fri, Dec 12 7:00 PM".
        start_dt = when(ev.get('date') or ev.get('startDate') or ev.get('start_date'))
        if not start_dt and ev.get('date_text'):
            txt = ev['date_text']
            dm = re.match(r'(?:\w+,\s+)?([A-Za-z]+)\s+(\d{1,2})(?:\s+(\d{1,2}):(\d{2})\s*([AP]M))?', txt)
            if dm and dm.group(1).lower() in MONTHS:
                mon, day = MONTHS[dm.group(1).lower()], int(dm.group(2))
                year = NOW.year + (1 if mon < NOW.month - 1 else 0)
                if dm.group(3):
                    hour = int(dm.group(3)) % 12 + (12 if dm.group(5) == 'PM' else 0)
                    minute = int(dm.group(4))
                else:
                    hour, minute = 20, 0  # default 8 PM when Dice shows date only
                try:
                    start_dt = dt.datetime(year, mon, day, hour, minute, tzinfo=NY)
                except ValueError:
                    pass
        if not start_dt:
            continue
        end_dt = when(ev.get('date_end') or ev.get('endDate') or ev.get('end_date'))
        slug = ev.get('url') or ev.get('perm_name') or ev.get('id') or ''
        if slug and not slug.startswith('http'):
            slug = 'https://dice.fm/event/' + str(slug).lstrip('/')
        title = clean(ev.get('name') or ev.get('title') or '')
        kind = (ev.get('type') or ev.get('event_type') or '').lower()
        category = {'club_night': 'DJ / Parties', 'club': 'DJ / Parties', 'concert': 'Music',
                    'comedy': 'Comedy', 'theatre': 'Theatre & Performing Arts'}.get(kind, 'Music')
        out.append(dict(
            name=title or vname or 'Untitled event',
            start=start_dt, end=end_dt,
            venue=vname, address=addr, url=slug,
            source='Dice', near=walk_time, category=category,
        ))
    return out


PARSERS = {'mercuryeast': from_mercuryeast, 'donyc': from_donyc, 'ra': from_ra, 'dice': from_dice}
events, ok, failed = [], [], []
PREFETCH_HTML = {'mercuryeast'}  # kinds that want the listing page fetched up front
for src in SOURCES:
    try:
        got = PARSERS[src['kind']](src, get(src['url']) if src['kind'] in PREFETCH_HTML else '')
    except Exception as e:  # a site that is down or changed: skip it
        failed.append(src['name'])
        print('FAILED', src['name'], type(e).__name__, str(e)[:120])
        continue
    keep = []
    for ev in got:
        if not ev['name'] or not ev['start'] or ev['start'] > HORIZON:
            continue
        if (ev['end'] or ev['start']) < NOW - dt.timedelta(hours=3):
            continue
        if 'lat' in ev:
            d = miles(ev['lat'], ev['lng'])
            if d > 1.0:
                continue
            ev.setdefault('near', f'{max(1, round(d * 1.25 / 3 * 60))} min walk')
        keep.append(ev)
    print(src['name'], len(got), 'found,', len(keep), 'kept')
    (ok if got else failed).append(src['name'])
    events += keep

seen, final = set(), []
for ev in sorted(events, key=lambda e: e['start']):
    k = (re.sub(r'[^a-z0-9]', '', ev['name'].lower())[:24], ev['start'].date())
    if k in seen:
        continue
    seen.add(k)
    ev['start'] = ev['start'].isoformat()
    ev['end'] = ev['end'].isoformat() if ev['end'] else None
    final.append(ev)

if not final and os.path.exists(OUT):
    old = json.load(open(OUT))
    final = [e for e in old.get('events', []) if when(e.get('end') or e['start']) and when(e.get('end') or e['start']) > NOW]
    print('no new events found; kept', len(final), 'upcoming from last time')

json.dump({'built': NOW.isoformat(timespec='minutes'), 'sources_ok': ok, 'sources_failed': failed, 'events': final},
          open(OUT, 'w'), indent=1, ensure_ascii=False)
print('EVENTS', len(final), 'from', ok, 'failed', failed)
