import os
import re
import time
import random
import urllib.request
import urllib.error
import urllib.parse
from html import unescape
from collections import deque

BASE = "https://store.steampowered.com"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_DIR = os.path.join(BASE_DIR, "input")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")

SEED_FILE = os.path.join(INPUT_DIR, "seed_urls.txt")
KNOWN_FILE = os.path.join(OUTPUT_DIR, "known_urls.txt")
CRAWLED_FILE = os.path.join(OUTPUT_DIR, "crawled_urls.txt")
HTML_DIR = os.path.join(OUTPUT_DIR, "raw_html")

MAX_PAGES = None
MAX_FILENAME_LEN = 240

RETRY_PAUSE = 60
MAX_RETRIES = 3
MIN_DELAY, MAX_DELAY = 0.5, 2

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0",
]

# forbidden by robots.txt
FORBIDDEN_ENDPOINTS = ["/share/", "/news/", "/account/", "/login/", "/join/", "/email/", "/widget/"]
# /points/ is always blocked by login pop up and in that subpage only user points are available to spend and no usable links are in sight
# /newshub/ updated about specific game, entire page is dynamically generated (stupid as all hell to scrape) and does not contain any relevant / interesting data for me
# /privacy_agreement/ contain long page with user terms and conditions, it is redired and not relevant
# /curator/ again. just contains irrelevant data
UNDESIRED_ENPOINTS = [
    "/points/",
    "/newshub/",
    "/privacy_agreement/",
    "/curator/",
    "/curators/",
    "/subscriber_agreement/",
    "/steam_refunds/",
    "/digitalgiftcards/",
    "/hardware_recycling/",
    "/legal/",
    "/mobile/",
    "/remoteplay",
]

# pages that list games only through embedded JSON ("appids":[...]) instead of hrefs
APPID_LIST_PAGES = ("/tags/", "/category/")

HREF_RE = re.compile(r'href=["\']([^"\']+)["\']')

# matches &quot;appids&quot;:[1,2,3]  as well as  "appids":[1,2,3]
APPIDS_RE = re.compile(
    r'(?:&quot;|")appids(?:&quot;|")\s*:\s*\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]'
)

# /app/<id> optionally followed by ONE slug segment (game name), nothing deeper
APP_PATH_RE = re.compile(r'^/app/(\d+)(?:/[^/]*)?/?$')

def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]

def append_line(path, line):
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")

def normalize_link(url):
    """Unescape HTML entities, drop #fragment and the tracking 'snr' parameter.
    Game pages are reduced to the canonical form BASE/app/<appid>/ so that
    /app/570/Dota_2/ and an appid taken from a tag page are the same URL."""
    url = unescape(url.strip())
    p = urllib.parse.urlparse(url)

    m = APP_PATH_RE.match(p.path)
    if m and p.netloc == urllib.parse.urlparse(BASE).netloc:
        return f"{BASE}/app/{m.group(1)}/"

    query = "&".join(
        part for part in p.query.split("&")
        if part and not part.startswith("snr=")
    )
    return urllib.parse.urlunparse(p._replace(query=query, fragment=""))

def validate_url(url):
    """Custom, stricter replacement for robots.txt rules."""
    return not any(endpoint in url for endpoint in [*FORBIDDEN_ENDPOINTS, *UNDESIRED_ENPOINTS])

def extract_hrefs(html):
    links = set()
    for m in HREF_RE.finditer(html):
        link = normalize_link(m.group(1))
        if not link.startswith(BASE + "/"):
            continue
        if not validate_url(link):
            continue
        if "global-" in link or "_global" in link:
            continue
        links.add(link)
    return links

def is_allowed(url):
    return url.startswith(BASE + "/") and validate_url(url)

def fetch(url):
    parsed = urllib.parse.urlparse(url)
    safe_path = urllib.parse.quote(parsed.path, safe="/%")
    safe_query = urllib.parse.quote(parsed.query, safe="=&%+")
    safe_url = urllib.parse.urlunparse(parsed._replace(path=safe_path, query=safe_query))

    req = urllib.request.Request(safe_url, headers={"User-Agent": random.choice(USER_AGENTS)})
    with urllib.request.urlopen(req, timeout=30) as r:
        content_type = r.headers.get("Content-Type", "")
        final_url = r.geturl()
        data = r.read()
    return data, content_type, final_url

def extract_appid_links(html):
    """Find every "appids":[...] list and return canonical BASE/app/<id>/ URLs."""
    links = set()
    for m in APPIDS_RE.finditer(html):
        for appid in m.group(1).split(","):
            appid = appid.strip()
            if appid.isdigit():
                links.add(f"{BASE}/app/{appid}/")
    return links

def extract_links(html, page_url):
    links = extract_hrefs(html)
    if any(part in page_url for part in APPID_LIST_PAGES):
        links |= extract_appid_links(html)
    return links

def url_to_filename(url):
    name = url
    for ch in ":/?*\\|<>\"": #removing forbidden windows file characters
        name = name.replace(ch, "_")
    return name + ".html"

def mark_crawled(url, crawled):
    append_line(CRAWLED_FILE, url)
    crawled.add(url)


def main():
    os.makedirs(HTML_DIR, exist_ok=True)
    seeds = [normalize_link(u) for u in read_lines(SEED_FILE)]
    known = [normalize_link(u) for u in read_lines(KNOWN_FILE)]

    crawled = set(normalize_link(u) for u in read_lines(CRAWLED_FILE))
    seen = set(seeds) | set(known) | crawled
    known_set = set(known)

    for s in seeds:
        if s not in known_set and s not in crawled:
            append_line(KNOWN_FILE, s)
            known.append(s)
            known_set.add(s)

    if not known:
        print(f"Add at least one URL to {SEED_FILE} first.")
        return

    queue = deque(u for u in known if u not in crawled)
    print(f"Resuming with {len(queue)} URLs in queue, {len(crawled)} already crawled.")

    retries = {}
    pages = 0

    while queue:
        if MAX_PAGES is not None and pages >= MAX_PAGES:
            print("Page limit reached.")
            break

        url = queue.popleft()
        if url in crawled:
            continue

        if not validate_url(url):
            print(f"Blocked by robots.txt: {url}")
            continue

        print(f"[{pages}] {url}")

        try:
            data, content_type, final_url = fetch(url)
        except urllib.error.HTTPError as e:
            print(f"HTTP {e.code} on {url}")
            if e.code in (403, 429) or e.code >= 500:
                retries[url] = retries.get(url, 0) + 1
                if retries[url] < MAX_RETRIES:
                    queue.append(url)
                time.sleep(RETRY_PAUSE)
            else:
                mark_crawled(url, crawled)
                time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            continue
        except Exception as e:
            print(f"Error on {url}: {e}")
            retries[url] = retries.get(url, 0) + 1
            if retries[url] < MAX_RETRIES:
                queue.append(url)
            time.sleep(RETRY_PAUSE)
            continue

        if not is_allowed(final_url):
            print(f"Redirected outside allowed area, skipping: {final_url}")
            mark_crawled(url, crawled)
            time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            continue

        if "text/html" in content_type.lower():
            html = data.decode("utf-8", errors="ignore")

            filename = url_to_filename(url)
            if len(filename) > MAX_FILENAME_LEN:
                print(f"    Not saving (filename too long): {filename[:60]}...")
            else:
                try:
                    with open(os.path.join(HTML_DIR, filename), "w", encoding="utf-8") as f:
                        f.write(html)
                except OSError as e:
                    print(f"    Could not save file: {e}")

            added = 0
            for link in sorted(extract_links(html, url)):
                if link in seen:
                    continue
                seen.add(link)
                append_line(KNOWN_FILE, link)
                queue.append(link)
                added += 1
            print(f"    +{added} new URLs, queue size {len(queue)}")

        mark_crawled(url, crawled)
        pages += 1

        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    print(f"Done. Crawled this run: {pages}. Total crawled: {len(crawled)}.")

if __name__ == "__main__":
    main()