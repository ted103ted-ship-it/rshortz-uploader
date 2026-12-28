"""R-Shortz hourly poster, run by GitHub Actions.

Each run posts the next episode from queue.json (Process automation) or
glitch-queue.json (Video automation's Glitch Files), one from each per run,
skipping anything posted or held,
as PUBLIC, then records it in state.json. One episode per run.
Sign-in comes from the repo secret YOUTUBE_AUTH (one line of JSON with
client_id, client_secret and refresh_token), never from this file.
"""
import datetime, time, json, os, re, sys, tempfile
import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

QUEUES = [  # (name, list of episodes). Posting alternates between lines that have something waiting.
    ("process", "https://raw.githubusercontent.com/ted103ted-ship-it/rshortz-videos/main/queue.json"),
    ("glitch", "https://raw.githubusercontent.com/ted103ted-ship-it/rshortz-videos/main/glitch-queue.json"),
    ("thisorthat", "https://raw.githubusercontent.com/ted103ted-ship-it/rshortz-videos/main/thisorthat-queue.json"),
    ("stickman", "https://raw.githubusercontent.com/ted103ted-ship-it/rshortz-videos/main/stickman-queue.json"),
]
DAILY_CAP = 95  # YouTube allows 100 uploads a day per Google project (resets at midnight Pacific)
STATE = "state.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


# Tray, Dec 19: tags on every video from now on: topic tags for the episode plus R-Shortz tags.
CHANNEL_TAGS = ["R-Shortz", "R Shortz", "rshortz", "R-Shortz stories", "animated stories",
                "storytime", "youtube shorts", "shorts"]
LINE_TAGS = {  # commonly searched phrases for each kind of story
    "process": ["reddit stories", "aita", "am i the jerk", "reddit storytime", "family drama", "relationship drama"],
    "glitch": ["glitch in the matrix", "creepy stories", "scary stories", "unexplained", "paranormal", "true scary stories"],
    "thisorthat": ["this or that", "life lessons", "motivation", "mindset", "self improvement", "3d animation"],
    "stickman": ["stickman fight", "stick figure animation", "stickman animation", "animated fight", "who would win", "life lessons"],
}
LINE_NAME_TAG = {"glitch": "glitch files", "process": "aita stories", "thisorthat": "this or that shorts",
                 "stickman": "stick man matchups"}
SPACED = {  # joined hashtags -> the way people type them in search
    "redditstories": "reddit stories", "glitchinthematrix": "glitch in the matrix", "scarystories": "scary stories",
    "timeslip": "time slip", "timeloop": "time loop", "familydrama": "family drama", "motherinlaw": "mother in law",
    "weddingdrama": "wedding drama", "friendsdrama": "friend drama", "friendshipdrama": "friendship drama",
    "moneydrama": "money drama", "giftideas": "gift ideas", "dormlife": "dorm life", "movingout": "moving out",
    "moveout": "moving out", "glitchfiles": "glitch files", "blendedfamily": "blended family",
    "animatedstory": "animated story", "blockyanimation": "blocky animation", "childfree": "child free",
    "3danimation": "3d animation", "silentstory": "silent story", "lifelessons": "life lessons",
    "selfbelief": "self belief", "selfdoubt": "self doubt", "growthmindset": "growth mindset",
    "personalfinance": "personal finance", "mentalhealth": "mental health", "noexcuses": "no excuses",
}
GENERIC = {"r-shortz", "r-shortz3", "rshortz", "shorts", "fyp", "storytime", "animation", "blockycartoon",
           "storytimeanimated", "youtubeshorts"}


def tag_cost(t):  # how YouTube counts toward its 500-character limit
    return len(t) + (2 if " " in t else 0)


def build_tags(ep, line):
    raw = ep.get("tags", "")
    if isinstance(raw, list):
        raw = ",".join(str(t) for t in raw)
    own = [t.strip().lstrip("#").lower() for t in re.split(r"[,\s]+", raw or "") if t.strip()]
    topic = []
    for t in own:
        if t in GENERIC:
            continue
        topic.append(SPACED.get(t, t))
    wanted = topic + LINE_TAGS.get(line, []) + ([LINE_NAME_TAG[line]] if line in LINE_NAME_TAG else [])
    out, seen = [], set()
    budget = 480 - sum(tag_cost(t) + 1 for t in CHANNEL_TAGS)  # channel tags always fit
    for t in wanted:
        if t.lower() in seen or not t:
            continue
        if tag_cost(t) + 1 > budget:
            continue
        out.append(t); seen.add(t.lower()); budget -= tag_cost(t) + 1
    for t in CHANNEL_TAGS:
        if t.lower() not in seen:
            out.append(t); seen.add(t.lower())
    return out


def tags_of(raw):  # kept for older callers
    return build_tags({"tags": raw}, "")


def read_auth(raw):
    """Read the saved sign-in, forgiving a missing { or } or extra quotes from copying."""
    raw = raw.strip()
    tries = [raw]
    if raw.startswith('"') and raw.endswith('"'):
        try:
            tries.append(json.loads(raw).strip())
        except Exception:
            pass
    for t in list(tries):
        body = t
        if not body.startswith("{"):
            body = "{" + body
        if not body.endswith("}"):
            body = body.rstrip(",") + "}"
        tries.append(body)
    for t in tries:
        try:
            v = json.loads(t)
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    return json.loads(raw)


def sign_in():
    auth = read_auth(os.environ["YOUTUBE_AUTH"])
    creds = Credentials(None, refresh_token=auth["refresh_token"],
                        token_uri="https://oauth2.googleapis.com/token",
                        client_id=auth["client_id"], client_secret=auth["client_secret"],
                        scopes=SCOPES)
    creds.refresh(Request())
    return creds


def why_failed(e):
    """A short, safe reason: never includes any part of the saved sign-in."""
    raw = os.environ.get("YOUTUBE_AUTH", "").strip()
    if isinstance(e, json.JSONDecodeError):
        start = raw[:1]
        import re
        names = sorted(set(re.findall(r'"([A-Za-z_]{3,40})"\s*:', raw)))
        lines = raw.count("\n") + 1
        return (f"not one line of JSON (starts with {start!r}, ends with {raw[-1:]!r}, "
                f"{len(raw)} characters, {lines} lines, field names seen: {names})")
    if isinstance(e, KeyError):
        return f"JSON is missing the field {e.args[0]!r}"
    text = str(e)
    for word in ("invalid_grant", "invalid_client", "unauthorized_client", "deleted_client", "invalid_request"):
        if word in text:
            import re
            desc = re.search(r"error_description['\"]?\s*:\s*['\"]([^'\"]{0,120})", text)
            out = f"Google said {word}" + (f" ({desc.group(1)})" if desc else "")
            try:  # shapes only, never values
                a = read_auth(raw)
                cid, sec, tok = (str(a.get(k, "")) for k in ("client_id", "client_secret", "refresh_token"))
                out += (f"; client_id {len(cid)} chars, ends with googleusercontent.com: "
                        f"{cid.endswith('.apps.googleusercontent.com')}, has spaces: {cid != cid.strip() or ' ' in cid}"
                        f"; client_secret {len(sec)} chars, GOCSPX style: {sec.startswith('GOCSPX-')}, has spaces: {' ' in sec or sec != sec.strip()}"
                        f"; refresh_token {len(tok)} chars, starts like one: {tok.startswith('1//')}")
                import hashlib  # short one-way fingerprints, to tell whether a re-saved line changed
                fp = lambda s: hashlib.sha256(s.encode()).hexdigest()[:6]
                out += f"; fingerprints id {fp(cid)} secret {fp(sec)} token {fp(tok)}"
            except Exception:
                pass
            return out
    return type(e).__name__


def save(state):
    with open(STATE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)


def main():
    state = json.load(open(STATE))
    if not os.environ.get("YOUTUBE_AUTH", "").strip():
        print("No YouTube sign-in saved yet (secret YOUTUBE_AUTH). Nothing to do.")
        where = "missing (found as a variable, not a secret)" if os.environ.get("AUTH_AS_VARIABLE") == "true" else "missing"
        if state.get("signin") != where:
            state["signin"] = where
            save(state)
        return
    posted, held = state["posted"], set(state.get("held", []))
    try:
        creds = sign_in()
    except Exception as e:
        print("YouTube sign-in failed.")
        why = why_failed(e)
        if state.get("signin") != "failed" or state.get("signin_problem") != why:
            state["signin"] = "failed"
            state["signin_problem"] = why
            save(state)
        return  # recorded in state.json; no failed run, so no hourly failure emails
    if state.get("signin") != "ok":
        state["signin"] = "ok"
        state.pop("signin_problem", None)
        save(state)
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    print("Signed in to YouTube.")
    want = state.get("channel_expected")
    try:  # only works if the sign-in also allows reading; upload-only sign-ins get a 403
        items = youtube.channels().list(part="id", mine=True).execute().get("items", [])
        seen = items[0]["id"] if items else "none"
    except HttpError:
        seen = "unknown (sign-in can only upload)"
    if state.get("channel_seen") != seen:
        state["channel_seen"] = seen
        save(state)
    if want and seen.startswith("UC") and seen != want:
        print(f"Signed in to channel {seen}, but posts should go to {want}. Nothing was posted.")
        return
    until = state.get("paused_until")
    if until and now_utc().strftime("%Y-%m-%dT%H:%M:%SZ") < until:
        print(f"Posting is paused until {until} (UTC), so nothing was posted.")
        return
    if state.get("paused"):
        print("Posting is paused in state.json, so nothing was posted.")
        return

    lines, catchup_waiting, all_waiting = [], {}, {}
    catchup = state.get("catchup") or []
    for name, url in QUEUES:
        r = None
        for attempt in range(4):  # GitHub's file server sometimes answers 503 for a moment
            try:
                r = requests.get(url, timeout=60)
                if r.status_code < 500:
                    break
            except requests.RequestException:
                r = None
            time.sleep(5 * (attempt + 1))
        if r is None or r.status_code >= 500:
            print(f"{name}: list couldn't be read right now; skipping this line for this run")
            continue
        if r.status_code == 404:
            print(f"{name}: no list yet")
            continue
        r.raise_for_status()
        data = r.json()
        eps = data["episodes"] if isinstance(data, dict) else data
        for e in eps:
            e["_line"] = name
        waiting = sorted((e for e in eps if e.get("key") and e.get("videoUrl")
                          and e["key"] not in posted and e["key"] not in held),
                         key=lambda e: e.get("order", 0))
        print(f"{name}: {len(waiting)} waiting")
        if waiting:
            lines.append((name, waiting[0]))
        catchup_waiting[name] = [e for e in waiting if e["key"] in catchup]
        all_waiting[name] = waiting
    if any(catchup_waiting.values()):
        return catch_up(youtube, catchup_waiting, state)
    if catchup:  # all reposted; back to one from each line per run
        state.pop("catchup")
        save(state)
    if not lines:
        print("Nothing waiting to post.")
        return
    if in_burst(now_utc()):
        return burst(youtube, all_waiting, state)
    if os.environ.get("FORCE_POST") != "true":  # timers and the self-started hourly runs: only one batch per clock hour
        hour = now_utc().strftime("%Y-%m-%dT%H")
        if any(v.get("at", "").startswith(hour) and not v.get("found") for v in state["posted"].values()):
            print("Already posted this hour.")
            return
    from zoneinfo import ZoneInfo
    pt_hour = now_utc().astimezone(ZoneInfo("America/Los_Angeles")).hour
    quiet = state.get("quiet_hours")  # Tray, Dec 24: no uploads 2 AM to 8 AM Pacific
    if quiet and quiet[0] <= pt_hour < quiet[1]:
        print(f"Quiet hours ({quiet[0]}:00 to {quiet[1]}:00 Pacific); nothing posted.")
        return
    left_today = DAILY_CAP - posted_today(state)
    if left_today <= 0:
        print("Reached today's upload limit; the rest wait for tomorrow.")
        return
    mix = state.get("mix")
    if mix and per_run_now(now_utc()) == 1:  # standing mix, e.g. {"process": 4, "glitch": 2, "thisorthat": 1}
        pools = {name: list(all_waiting.get(name, [])) for name, _ in QUEUES}
        picks = []
        for name, _ in QUEUES:
            n = int(mix.get(name, 0))
            picks += pools[name][:n]
            pools[name] = pools[name][n:]
        others = mix.get("other_lines", [])
        for _ in range(int(mix.get("other", 0))):  # shared slot, lines take turns; a story fills in when all are empty
            turn = int(state.get("other_turn", 0))
            order = others[turn % len(others):] + others[:turn % len(others)] if others else []
            chosen = next((o for o in order if pools.get(o)), None)
            if chosen:
                picks.append(pools[chosen].pop(0))
                state["other_turn"] = others.index(chosen) + 1
            elif pools.get(mix.get("fill", "process")):
                picks.append(pools[mix.get("fill", "process")].pop(0))
        lines = [(ep.get("_line", ""), ep) for ep in picks]
    lines = lines[:left_today]
    per_run = per_run_now(now_utc())
    if per_run > 1:  # a busier stretch: take more per run, one from each line first
        queues = [list(v) for v in all_waiting.values()]
        picks = [q.pop(0) for q in queues if q]
        while len(picks) < per_run and any(queues):
            picks.append(max(queues, key=len).pop(0))
        lines = [(ep.get("_line", ""), ep) for ep in picks[:min(per_run, left_today)]]
    failed = False
    for line, ep in lines:  # one episode from each line per run
        ok = post_one(youtube, ep, state)
        if ok == "wrong channel":
            return  # paused itself; see state.json
        if not ok:
            failed = True
    if failed:
        sys.exit(1)


CATCHUP_PER_RUN = 12

# Tray, Dec 18: "two every 30 minutes from 3 pm to 11.59pm" (Pacific) to make up lost time.
BURST_START = datetime.datetime(2026, 12, 18, 23, 0, tzinfo=datetime.timezone.utc)   # 3:00 PM PT
BURST_END = datetime.datetime(2026, 12, 19, 8, 0, tzinfo=datetime.timezone.utc)     # midnight PT
BURST_EVERY = datetime.timedelta(minutes=30)
BURST_RUN_LIMIT = datetime.timedelta(minutes=40)  # job timeout is 50


# Tray, Dec 23: "two story videos an hour for the rest of today" (Pacific), then back to one an hour.
PER_RUN_WINDOWS = [
    (datetime.datetime(2026, 12, 23, 20, 0, tzinfo=datetime.timezone.utc),
     datetime.datetime(2026, 12, 24, 8, 0, tzinfo=datetime.timezone.utc), 2),
]


def per_run_now(t):
    for start, end, n in PER_RUN_WINDOWS:
        if start <= t < end:
            return n
    return 1


def posted_today(state):
    from zoneinfo import ZoneInfo
    pt = ZoneInfo("America/Los_Angeles")
    today = now_utc().astimezone(pt).date()
    n = 0
    for v in list(state["posted"].values()) + list(state.get("wrong_channel_posts", {}).values()):
        at, found = v.get("at"), v.get("found")
        if not at or found:
            continue
        t = datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        if t.astimezone(pt).date() == today:
            n += 1
    return n


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def in_burst(t):
    return BURST_START <= t < BURST_END


def last_post_time(state):
    ats = [v.get("at") for v in state["posted"].values() if v.get("at")]
    if not ats:
        return None
    return datetime.datetime.strptime(max(ats), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def burst(youtube, waiting, state):
    """Two at a time, 30 minutes apart: one from each line, the other line fills in when one is empty."""
    queues = [list(v) for v in waiting.values()]
    started = now_utc()
    while any(queues):
        last = state.get("burst_last")
        last = datetime.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) if last else None
        due = max(now_utc(), last + BURST_EVERY - datetime.timedelta(seconds=60)) if last else now_utc()
        if not in_burst(due) or due - started > BURST_RUN_LIMIT:
            print("Next pair is for the next run.")
            return
        wait = (due - now_utc()).total_seconds()
        if wait > 0:
            print(f"Waiting {int(wait)}s for the next pair.")
            time.sleep(wait)
        pair = [q.pop(0) for q in queues if q]
        while len(pair) < 2 and any(queues):
            longest = max(queues, key=len)
            pair.append(longest.pop(0))
        state["burst_last"] = now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
        save(state)
        for ep in pair[:2]:
            ok = post_one(youtube, ep, state)
            if ok == "wrong channel":
                return
            if not ok:
                sys.exit(1)


def catch_up(youtube, waiting, state):
    """Repost the episodes that went to the wrong channel, alternating lines, several per run."""
    order = []
    queues = [list(v) for v in waiting.values()]
    while any(queues):
        for q in queues:
            if q:
                order.append(q.pop(0))
    done = 0
    for ep in order[:CATCHUP_PER_RUN]:
        ok = post_one(youtube, ep, state)
        if ok == "wrong channel":
            return
        if not ok:
            print("Stopping the catch-up for this run; the rest stay in line.")
            sys.exit(1)
        done += 1
    left = len(order) - done
    print(f"Catch-up: posted {done}, {left} left.")


_recent = None


def norm_title(t):  # "Same coins. Same jar. #shorts" and "same coins same jar" count as one
    t = re.sub(r"#\w+", " ", t.lower())
    return " ".join(re.findall(r"[a-z0-9']+", t))


def recent_titles(youtube):
    """Titles of every upload on the channel, if the sign-in can read them; else empty."""
    global _recent
    if _recent is None:
        try:
            ch = youtube.channels().list(part="contentDetails", mine=True).execute()["items"][0]
            pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
            _recent, token = {}, None
            for _ in range(40):  # every upload on the channel, 50 a page
                resp = youtube.playlistItems().list(part="snippet", playlistId=pl, maxResults=50, pageToken=token).execute()
                for i in resp.get("items", []):
                    _recent.setdefault(norm_title(i["snippet"]["title"]), i["snippet"]["resourceId"]["videoId"])
                token = resp.get("nextPageToken")
                if not token:
                    break
        except Exception:
            _recent = {}
    return _recent


def post_one(youtube, ep, state):
    key = ep["key"]
    title = ep["title"][:100]
    already = recent_titles(youtube).get(norm_title(title))
    if already:  # never post the same episode twice
        print(f"{key}: already on the channel as {already}; not posting again.")
        state["posted"][key] = {"id": already, "at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), "found": True}
        save(state)
        return True
    print(f"{key}: downloading {ep['videoUrl']}")
    path = os.path.join(tempfile.gettempdir(), f"{key}.mp4")
    try:
        for attempt in range(4):  # GitHub's file server sometimes answers 503 for a moment
            try:
                with requests.get(ep["videoUrl"], stream=True, timeout=300) as r:
                    r.raise_for_status()
                    with open(path, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                break
            except requests.RequestException as e:
                status = getattr(getattr(e, "response", None), "status_code", None)
                if attempt == 3 or status == 404:
                    raise
                time.sleep(10 * (attempt + 1))
    except requests.RequestException as e:
        print(f"{key}: couldn't download the video yet ({e}). It stays in line.")
        state["last_error"] = {"key": key, "at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), "what": f"download: {type(e).__name__}"}
        save(state)
        return False
    body = {"snippet": {"title": ep["title"][:100], "description": ep.get("description", ""),
                        "tags": build_tags(ep, ep.get("_line", "")), "categoryId": "24"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    try:
        req = youtube.videos().insert(part="snippet,status", body=body,
                                      media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
    except HttpError as e:
        print(f"{key}: YouTube said no ({e.resp.status}). It stays in line for the next run. {e}")
        reason = re.search(r'"reason":\s*"([A-Za-z]+)"', (e.content or b"").decode("utf-8", "replace")) if hasattr(e, "content") else None
        state["last_error"] = {"key": key, "at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "what": f"YouTube {e.resp.status} {reason.group(1) if reason else ''}".strip()}
        save(state)
        return False
    except Exception as e:  # network trouble mid-upload and the like
        print(f"{key}: upload broke off ({type(e).__name__}: {e}). It stays in line.")
        state["last_error"] = {"key": key, "at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), "what": f"upload: {type(e).__name__}"}
        save(state)
        return False
    vid = resp["id"]
    if _recent is not None:
        _recent[norm_title(title)] = vid
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    got, want = resp.get("snippet", {}).get("channelId"), state.get("channel_expected")
    if want and got and got != want:
        state.setdefault("wrong_channel_posts", {})[key] = {"id": vid, "at": now, "channel": got}
        state["paused"] = True
        save(state)
        print(f"{key}: went to channel {got}, not {want}. Posting paused itself; {key} stays in line.")
        return "wrong channel"
    if got and state.get("channel_seen") != got:
        state["channel_seen"] = got
    state["posted"][key] = {"id": vid, "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    save(state)
    print(f"{key}: posted https://www.youtube.com/watch?v={vid}")
    return True


if __name__ == "__main__":
    main()
