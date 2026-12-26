#!/usr/bin/python3
# <xbar.title>Claude Usage</xbar.title>
# <xbar.version>v1.1.0</xbar.version>
# <xbar.author>FatherOfAlways</xbar.author>
# <xbar.author.github>FatherOfAlways</xbar.author.github>
# <xbar.abouturl>https://github.com/FatherOfAlways/swiftbar-claude-usage</xbar.abouturl>
# <xbar.desc>Claude plan usage (5-hour session + weekly) as menu bar gauges.</xbar.desc>
# <xbar.dependencies>python3 (Xcode CLT), Claude Code logged in</xbar.dependencies>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
#
# Data source: https://api.anthropic.com/api/oauth/usage (the same endpoint Claude
# Code's /usage uses). Auth is the OAuth token Claude Code stores in the macOS
# Keychain ("Claude Code-credentials"). With AUTO_RENEW on, an expired token is
# renewed and saved back to the same Keychain item, the way Claude Code does it,
# but only when Claude Code is not running (see the README for the small risk).
#
# Menu bar: left gauge = current 5-hour session, right gauge = weekly (all models).
# The thin tick on each gauge marks how far through that window you are, so a fill
# ahead of the tick means you are burning faster than an even pace.

import base64
import datetime as dt
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

# ---------------------------------------------------------------- settings ---
SHOW_PERCENT_TEXT = False     # numbers next to the gauges in the menu bar
SHOW_PACE_TICK = True         # elapsed-time tick on the gauges
GAUGE_PT = 20                 # gauge diameter in points
GAUGE_THICKNESS_PT = 4.0      # ring thickness in points
GAUGE_GAP_PT = 6              # space between the two gauges in points
MONOCHROME = False            # menu bar gauges in one colour (dropdown keeps green/yellow/orange/red)
MONOCHROME_COLOR = "#017AFF"  # hex colour used when MONOCHROME is True
STALE_AFTER_MIN = 30          # warn in the menu bar when the data is older than this
AUTO_RENEW = True             # renew an expired Claude Code login token (see README: small risk)
RENEW_GRACE_MIN = 10          # only renew once the token has been expired this long
RENEW_RETRY_MIN = 30          # after a failed renewal, wait this long before trying again
WARN_AUTH_COLOR = "#FF3B30"   # gauge + "!" colour when the login is missing/expired
WARN_STALE_COLOR = "#FF9500"  # gauge + "!" colour when data is just old (network/rate limit)
CACHE = os.path.expanduser("~/Library/Caches/swiftbar-claude-usage.json")
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
USAGE_PAGE = "https://claude.ai/settings/usage"
KEYCHAIN_SERVICE = "Claude Code-credentials"
CRED_FILE = os.path.expanduser("~/.claude/.credentials.json")
RENEW_STATE = os.path.expanduser("~/Library/Caches/swiftbar-claude-usage-renew.json")
TOKEN_URL = "https://api.anthropic.com/v1/oauth/token"
CLAUDE_CODE_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
# -----------------------------------------------------------------------------

DARK = os.environ.get("OS_APPEARANCE", "Dark").lower() == "dark"

WINDOWS = {"five_hour": dt.timedelta(hours=5), "seven_day": dt.timedelta(days=7)}
for k in ("seven_day_opus", "seven_day_sonnet", "seven_day_cowork", "seven_day_oauth_apps"):
    WINDOWS[k] = dt.timedelta(days=7)

LABELS = {
    "five_hour": "Current session (5 h)",
    "seven_day": "Weekly · all models",
    "seven_day_opus": "Weekly · Opus",
    "seven_day_sonnet": "Weekly · Sonnet",
    "seven_day_cowork": "Weekly · Cowork",
    "seven_day_oauth_apps": "Weekly · connected apps",
}


# ------------------------------------------------------------------ colours ---
def level_rgb(pct, menubar=False):
    if menubar and MONOCHROME:
        h = MONOCHROME_COLOR.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    if pct < 50:
        return (52, 199, 89)    # green
    if pct < 75:
        return (255, 204, 0)    # yellow
    if pct < 90:
        return (255, 149, 0)    # orange
    return (255, 59, 48)        # red


def hexc(rgb):
    return "#%02X%02X%02X" % rgb


# ------------------------------------------------------------- credentials ---
class SoftAuthError(Exception):
    """Login problem that should not turn the gauges red (yet)."""


def read_creds():
    """Returns (creds_dict, source, account). source is "keychain" or "file"."""
    raw, account = None, None
    try:
        raw = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except Exception:
        pass
    if raw:
        try:
            attrs = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE],
                capture_output=True, text=True, timeout=10,
            ).stdout
            m = re.search(r'"acct"<blob>="([^"]*)"', attrs)
            account = m.group(1) if m else None
        except Exception:
            pass
        return json.loads(raw), "keychain", account
    if os.path.exists(CRED_FILE):
        with open(CRED_FILE) as f:
            return json.load(f), "file", None
    return None, None, None


def write_creds(creds, source, account):
    data = json.dumps(creds, separators=(",", ":"))
    if source == "file":
        tmp = CRED_FILE + ".tmp"
        with open(tmp, "w") as f:
            f.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, CRED_FILE)
        return
    if not account:
        raise RuntimeError("Can't renew: Keychain item has no account name.")
    # Fed through stdin (security -i) so the secret never shows up in the process list.
    cmd = 'add-generic-password -U -a "%s" -s "%s" -X %s\n' % (
        account.replace('"', '\\"'), KEYCHAIN_SERVICE, data.encode().hex())
    subprocess.run(["/usr/bin/security", "-i"], input=cmd, capture_output=True,
                   text=True, timeout=15)


def claude_code_running():
    try:
        r = subprocess.run(["/usr/bin/pgrep", "-f", "(^|/)claude( |$)"],
                           capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def renew_state(update=None):
    try:
        with open(RENEW_STATE) as f:
            st = json.load(f)
    except Exception:
        st = {}
    if update is not None:
        st.update(update)
        try:
            with open(RENEW_STATE, "w") as f:
                json.dump(st, f)
        except OSError:
            pass
    return st


def renew(creds, source, account):
    """Swaps the refresh token for a new token pair and saves it where Claude Code keeps it."""
    oauth = creds["claudeAiOauth"]
    used_refresh = oauth.get("refreshToken")
    if not used_refresh:
        raise RuntimeError("Token expired and there is no refresh token. Run `claude` in Terminal.")
    body = json.dumps({"grant_type": "refresh_token", "refresh_token": used_refresh,
                       "client_id": CLAUDE_CODE_CLIENT_ID}).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "swiftbar-claude-usage/1.1",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            tok = json.load(r)
    except urllib.error.HTTPError as e:
        renew_state({"last_fail": time.time(), "last_error": "HTTP %d" % e.code})
        raise RuntimeError("Auto-renew failed (HTTP %d). Run `claude` in Terminal." % e.code)
    except urllib.error.URLError as e:
        raise SoftAuthError("Auto-renew couldn't connect: %s" % e.reason)

    # Did Claude Code renew while we were busy? Then its login wins and ours is dropped.
    current, _, _ = read_creds()
    cur = (current or {}).get("claudeAiOauth") or {}
    if cur.get("refreshToken") != used_refresh:
        return cur.get("accessToken"), cur.get("subscriptionType")

    oauth["accessToken"] = tok["access_token"]
    if tok.get("refresh_token"):
        oauth["refreshToken"] = tok["refresh_token"]
    oauth["expiresAt"] = int((time.time() + float(tok.get("expires_in", 3600))) * 1000)
    def saved():
        check, _, _ = read_creds()
        return ((check or {}).get("claudeAiOauth") or {}).get("accessToken") == tok["access_token"]

    write_creds(creds, source, account)
    if not saved() and source == "keychain":
        # Fallback: plain arguments (the secret is briefly visible in the process list).
        subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-a", account or "",
                        "-s", KEYCHAIN_SERVICE, "-X",
                        json.dumps(creds, separators=(",", ":")).encode().hex()],
                       capture_output=True, timeout=15)
    if not saved():
        renew_state({"last_fail": time.time(), "last_error": "save failed"})
        raise RuntimeError("Renewed the token but couldn't save it. Run `claude` in Terminal.")
    renew_state({"last_ok": time.time(), "last_error": None})
    return oauth["accessToken"], oauth.get("subscriptionType")


def get_token():
    creds, source, account = read_creds()
    if not creds:
        raise RuntimeError("No Claude Code login in Keychain. Needs the Claude Code CLI (not the desktop app): run `claude` in Terminal and /login.")
    oauth = creds.get("claudeAiOauth") or {}
    token = oauth.get("accessToken")
    if not token:
        raise RuntimeError("Claude Code credentials have no access token.")
    exp = oauth.get("expiresAt")
    if not exp or exp / 1000 > time.time():
        return token, oauth.get("subscriptionType")

    expired_for = time.time() - exp / 1000
    if not AUTO_RENEW:
        raise RuntimeError("Login token expired. Run `claude` in Terminal (the CLI, not the desktop app) to refresh it.")
    if expired_for < RENEW_GRACE_MIN * 60:
        raise SoftAuthError("Login token just expired; auto-renew waits %d min in case Claude Code renews it." % RENEW_GRACE_MIN)
    if claude_code_running():
        raise SoftAuthError("Login token expired; auto-renew waits while Claude Code is running.")
    st = renew_state()
    if st.get("last_fail") and time.time() - st["last_fail"] < RENEW_RETRY_MIN * 60:
        raise RuntimeError("Auto-renew failed (%s). Run `claude` in Terminal." % st.get("last_error"))
    return renew(creds, source, account)


# -------------------------------------------------------------------- fetch ---
def fetch():
    """Returns (data, plan, error, error_kind, fetched_at). Falls back to cache on error.
    error_kind is "auth" (login missing/expired/rejected) or "transient"."""
    plan, err, kind = None, None, "transient"
    try:
        token, plan = get_token()
        req = urllib.request.Request(USAGE_URL, headers={
            "Authorization": "Bearer " + token,
            "anthropic-beta": "oauth-2025-04-20",
            "Accept": "application/json",
            "User-Agent": "swiftbar-claude-usage/1.0",
        })
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
        now = time.time()
        try:
            with open(CACHE, "w") as f:
                json.dump({"data": data, "plan": plan, "at": now}, f)
        except OSError:
            pass
        return data, plan, None, None, now
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            kind = "auth"
        err = {401: "Unauthorized. Run `claude` in Terminal (the CLI, not the desktop app) to refresh the login.",
               429: "Rate limited by the API — showing last data."}.get(e.code, "HTTP %d" % e.code)
    except urllib.error.URLError as e:
        err = "Network error: %s" % e.reason
    except SoftAuthError as e:  # expired, but auto-renew is waiting: not a red warning yet
        err = str(e)
    except RuntimeError as e:   # raised by get_token(): no login / expired token
        err, kind = str(e), "auth"
    except Exception as e:
        err = str(e)
    try:
        with open(CACHE) as f:
            c = json.load(f)
        return c["data"], c.get("plan") or plan, err, kind, c["at"]
    except Exception:
        return None, plan, err, kind, None


# -------------------------------------------------------------------- time ---
def parse_ts(s):
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    m = re.match(r"(.*?\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", s)
    if m:
        frac = (m.group(2) or "")[:7].ljust(7, "0") if m.group(2) else ""
        s = m.group(1) + frac + m.group(3)
    try:
        d = dt.datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def human_delta(td):
    secs = max(0, int(td.total_seconds()))
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return "%dd %dh" % (d, h)
    if h:
        return "%dh %02dm" % (h, m)
    return "%dm" % m


def window_info(key, period, now):
    """pct, reset (local dt or None), elapsed fraction (or None)."""
    pct = float(period.get("utilization") or 0)
    reset = parse_ts(period.get("resets_at"))
    frac = None
    if reset and key in WINDOWS:
        length = WINDOWS[key]
        frac = 1 - (reset - now) / length
        frac = min(1.0, max(0.0, frac))
    return pct, (reset.astimezone() if reset else None), frac


# --------------------------------------------------------------- rendering ---
def render_gauges(gauges, scale=2, warn=None):
    """gauges: list of (pct, elapsed_frac). warn: None or a hex colour; when set, the
    gauges and a "!" in each one are drawn in that colour. Returns base64 PNG (@2x)."""
    size = GAUGE_PT * scale
    gap = GAUGE_GAP_PT * scale
    W = len(gauges) * size + (len(gauges) - 1) * gap
    H = size
    buf = [[0.0, 0.0, 0.0, 0.0] for _ in range(W * H)]   # premultiplied RGBA 0..1

    track = (1, 1, 1, 0.28) if DARK else (0, 0, 0, 0.18)
    tick = (1, 1, 1, 0.95) if DARK else (0, 0, 0, 0.85)
    thick = GAUGE_THICKNESS_PT * scale
    r_mid = size / 2 - thick / 2   # ring touches the image edges: no built-in margin
    a0, sweep = -135.0, 270.0
    ss = 4
    r_in = size / 2 - thick          # free space inside the ring
    warn_rgb = None
    if warn:
        h = warn.lstrip("#")
        warn_rgb = tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (1.0,)
        track = warn_rgb[:3] + (0.35,)   # tinted track so the whole ring reads as a warning

    def on_bang(dx, dy):              # exclamation mark centred in the gauge
        bw = 0.16 * r_in              # half width of the bar
        top, bot = -0.68 * r_in, 0.18 * r_in
        cy_ = min(max(dy, top + bw), bot - bw)   # bar with rounded ends
        if math.hypot(dx, dy - cy_) <= bw:
            return True
        return math.hypot(dx, dy - 0.52 * r_in) <= 0.19 * r_in  # supersampling per axis

    def ang(dx, dy):
        return math.degrees(math.atan2(dx, -dy))   # 0 = top, clockwise positive

    def on_arc(dx, dy, start, end):
        r = math.hypot(dx, dy)
        if abs(r - r_mid) <= thick / 2 and start <= ang(dx, dy) <= end:
            return True
        for a in (start, end):   # round caps
            ex = r_mid * math.sin(math.radians(a))
            ey = -r_mid * math.cos(math.radians(a))
            if math.hypot(dx - ex, dy - ey) <= thick / 2:
                return True
        return False

    def on_tick(dx, dy, a):
        ux, uy = math.sin(math.radians(a)), -math.cos(math.radians(a))
        along = dx * ux + dy * uy
        perp = abs(dx * uy - dy * ux)
        return perp <= 0.55 * scale and -thick / 2 - 1.2 * scale <= along - r_mid <= thick / 2

    for gi, (pct, frac) in enumerate(gauges):
        ox = gi * (size + gap)
        cx = cy = size / 2
        v = min(1.0, max(0.0, pct / 100.0))
        fill_rgb = warn_rgb if warn_rgb else tuple(c / 255 for c in level_rgb(pct, menubar=True)) + (1.0,)
        fill_end = a0 + sweep * v
        tick_a = a0 + sweep * frac if (SHOW_PACE_TICK and frac is not None and not warn_rgb) else None
        for py in range(size):
            for px in range(size):
                acc = [0.0, 0.0, 0.0, 0.0]
                for sy in range(ss):
                    for sx in range(ss):
                        dx = px + (sx + 0.5) / ss - cx
                        dy = py + (sy + 0.5) / ss - cy
                        col = None
                        if warn_rgb and on_bang(dx, dy):
                            col = warn_rgb
                        elif tick_a is not None and on_tick(dx, dy, tick_a):
                            col = tick
                        elif v > 0 and on_arc(dx, dy, a0, fill_end):
                            col = fill_rgb
                        elif on_arc(dx, dy, a0, a0 + sweep):
                            col = track
                        if col:
                            acc[0] += col[0] * col[3]
                            acc[1] += col[1] * col[3]
                            acc[2] += col[2] * col[3]
                            acc[3] += col[3]
                n = ss * ss
                buf[py * W + ox + px] = [c / n for c in acc]

    raw = bytearray()
    for y in range(H):
        raw.append(0)
        for x in range(W):
            r, g, b, a = buf[y * W + x]
            if a > 0:
                r, g, b = r / a, g / a, b / a
            raw += bytes(int(round(min(1, max(0, c)) * 255)) for c in (r, g, b, a))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ppm = int(72 * scale / 0.0254)   # tells NSImage this is an @2x image
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0))
           + chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    return base64.b64encode(png).decode()


def text_bar(pct, width=20):
    n = int(round(min(100, max(0, pct)) / 100 * width))
    return "█" * n + "░" * (width - n)


# -------------------------------------------------------------------- main ---
def main():
    data, plan, err, kind, fetched_at = fetch()
    now = dt.datetime.now(dt.timezone.utc)

    stale = bool(fetched_at and time.time() - fetched_at > STALE_AFTER_MIN * 60)
    warn = None
    if err and (kind == "auth" or not data):
        warn = WARN_AUTH_COLOR
    elif err and stale:
        warn = WARN_STALE_COLOR

    if not data:
        print("| image=%s" % render_gauges([(0, None), (0, None)], warn=warn))
        print("---")
        print("%s | color=%s" % (err or "No data", warn or "red"))
        print("Refresh | refresh=true sfimage=arrow.clockwise")
        return

    session = data.get("five_hour") or {}
    weekly = data.get("seven_day") or {}
    s_pct, s_reset, s_frac = window_info("five_hour", session, now)
    w_pct, w_reset, w_frac = window_info("seven_day", weekly, now)

    img = render_gauges([(s_pct, s_frac), (w_pct, w_frac)], warn=warn)
    if SHOW_PERCENT_TEXT:
        title = "%d%%  %d%%%s" % (round(s_pct), round(w_pct), " ·" if err else "")
        print("%s | image=%s font=Menlo-Bold size=11" % (title, img))
    else:
        print("| image=%s" % img)   # image only: no title, no trailing space
    print("---")

    hdr = "Claude usage"
    if plan:
        hdr += " — %s plan" % plan.capitalize()
    print("%s | size=13" % hdr)
    if warn:
        age = " (data from %s)" % time.strftime("%H:%M", time.localtime(fetched_at)) if fetched_at else ""
        print("⚠ %s%s | color=%s size=12" % (err, age, warn))
    print("---")

    order = ["five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet",
             "seven_day_cowork", "seven_day_oauth_apps"]
    keys = [k for k in order if isinstance(data.get(k), dict)]
    for k in keys:
        if k not in ("five_hour", "seven_day") and not data[k].get("utilization"):
            continue
        pct, reset, frac = window_info(k, data[k], now)
        col = hexc(level_rgb(pct))
        print("%s | size=12" % LABELS.get(k, k))
        print("%s  %5.1f%% | font=Menlo size=12 color=%s" % (text_bar(pct), pct, col))
        if reset:
            when = reset.strftime("%H:%M") if (reset - now) < dt.timedelta(hours=20) \
                else reset.strftime("%a %d %b, %H:%M")
            print("Resets in %s (%s) | size=11 color=gray" % (human_delta(reset - now), when))
        if frac is not None:
            diff = pct - frac * 100
            pace = "on pace" if abs(diff) < 5 else ("%d pts ahead of pace" % diff if diff > 0
                                                    else "%d pts under pace" % -diff)
            print("%d%% of window elapsed · %s | size=11 color=gray" % (round(frac * 100), pace))
        print("---")

    extra = data.get("extra_usage")
    if isinstance(extra, dict) and extra.get("is_enabled"):
        print("Extra usage | size=12")
        if extra.get("utilization") is not None:
            u = float(extra["utilization"])
            print("%s  %5.1f%% | font=Menlo size=12 color=%s" % (text_bar(u), u, hexc(level_rgb(u))))
        print("---")

    if err:
        print("⚠ %s | color=orange size=11" % err)
    if fetched_at:
        print("Updated %s | size=11 color=gray" % time.strftime("%H:%M:%S", time.localtime(fetched_at)))
    print("Refresh | refresh=true sfimage=arrow.clockwise")
    print("Open usage page on claude.ai | href=%s sfimage=safari" % USAGE_PAGE)
    print("Show raw JSON | bash=/usr/bin/open param1=-t param2=%s terminal=false sfimage=curlybraces"
          % CACHE.replace(" ", "\\ "))


if __name__ == "__main__":
    main()
