"""Package tracking: which carrier a tracking number belongs to, its tracking page, and live status
for the carriers that publish it without an account (OnTrac).  No GTK in here, so it can be tested alone."""

import datetime as dt
import json
import re
import urllib.error
import urllib.parse
import urllib.request

# name, tracking page ({n} = number), badge color.  In the order they're offered in menus.
CARRIERS = {
    "ontrac": {"name": "OnTrac", "url": "https://www.ontrac.com/tracking/?number={n}", "color": "#f26722"},
    "ups": {"name": "UPS", "url": "https://www.ups.com/track?loc=en_US&tracknum={n}", "color": "#a0743c"},
    "usps": {"name": "USPS", "url": "https://tools.usps.com/go/TrackConfirmAction?tLabels={n}", "color": "#3d7ad6"},
    "fedex": {"name": "FedEx", "url": "https://www.fedex.com/fedextrack/?trknbr={n}", "color": "#8a5cd6"},
    "dhl": {"name": "DHL", "url": "https://www.dhl.com/us-en/home/tracking/tracking-express.html?tracking-id={n}",
            "color": "#d4a000"},
    "amazon": {"name": "Amazon", "url": "https://track.amazon.com/tracking/{n}", "color": "#ff9900"},
    "other": {"name": "Other", "url": "https://parcelsapp.com/en/tracking/{n}", "color": "#6f8396"},
}
LIVE = {"ontrac"}       # carriers whose status Ideas can read itself

# Checked in this order; the first match wins.
PATTERNS = [
    ("ontrac", r"[CD]\d{14}"),
    ("ontrac", r"1LS[0-9A-Z]{10,24}"),          # LaserShip, now part of OnTrac
    ("ontrac", r"LX\d{8,12}"),
    ("ups", r"1Z[0-9A-Z]{16}"),
    ("amazon", r"TBA\d{12}"),
    ("fedex", r"96\d{20}"),
    ("usps", r"9[1-5]\d{18,24}|[A-Z]{2}\d{9}US|82\d{8}"),
    ("fedex", r"\d{12}|\d{15}|\d{20}"),
    ("dhl", r"\d{10}|JJD\d{9,20}|JD\d{18}|GM\d{16,20}"),
]

# OnTrac event codes, as its own tracking page groups them.
ONTRAC_DELIVERED = {"DN", "DLVD", "CL", "DW", "OK", "FOTO", "DD", "NFRP"}
ONTRAC_DELAYED = {"DI", "RL", "EXFT", "DLAY", "LLNH", "LODK", "MBKD", "RB", "FTCF", "FWED", "MSST", "MR", "MS",
                  "WTDL", "BW", "MC", "HO", "BCLD", "CO", "UTLV", "AN", "NH", "RRDV", "AI", "NDMI", "ACSS", "UG"}
ONTRAC_PENDING = {"XX", "EXRL", "XB", "NS", "NONE", "", "AUTO", "INRL"}
ONTRAC_OUT = {"OFDL", "OD"}

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"


def normalize(number):
    return re.sub(r"[\s-]", "", number or "").upper()


def detect_carrier(number):
    """The carrier a tracking number looks like it belongs to, or None."""
    n = normalize(number)
    for carrier, pattern in PATTERNS:
        if re.fullmatch(pattern, n):
            return carrier
    return None


def tracking_url(carrier, number):
    info = CARRIERS.get(carrier) or CARRIERS["other"]
    return info["url"].format(n=urllib.parse.quote(normalize(number)))


def carrier_name(carrier):
    return (CARRIERS.get(carrier) or CARRIERS["other"])["name"]


class TrackingError(Exception):
    pass


def fetch(carrier, number):
    """Live status, or None for a carrier that only has a web page.  Raises TrackingError.

    Returns {"state": "pending" | "transit" | "out" | "delayed" | "delivered" | "unknown",
             "status", "detail", "where", "eta" (YYYY-MM-DD or None), "delivered_at", "events": [...]}.
    """
    if carrier == "ontrac":
        return fetch_ontrac(normalize(number))
    return None


def _get_json(url, referer):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                               "Origin": referer.rstrip("/"), "Referer": referer})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _date(value):
    """"2026-12-03T00:00:00" (or with a zone) -> "2026-12-03"; anything else -> None."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", value or "")
    return m.group(1) if m else None


def _place(ev):
    return ", ".join(p for p in ((ev.get("City") or "").strip().title(), (ev.get("State") or "").strip()) if p)


def fetch_ontrac(number):
    url = "https://webtrack.ontrac.com/PackageServices/tracking/" + urllib.parse.quote(number)
    try:
        data = _get_json(url, "https://www.ontrac.com/")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"state": "unknown", "status": "Not found yet",
                    "detail": "OnTrac doesn't know this number yet. It usually shows up within a day of the label "
                              "being made.", "where": "", "eta": None, "delivered_at": None, "events": []}
        raise TrackingError(f"OnTrac answered {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TrackingError(f"Couldn't reach OnTrac: {getattr(e, 'reason', e)}") from None
    pkgs = (data or {}).get("Packages") or []
    if not pkgs:
        raise TrackingError("OnTrac sent nothing back for this number")
    p = pkgs[0]
    raw = p.get("Events") or []
    events = [{"time": (ev.get("ZonedEventDateTime") or "")[:16].replace("T", " "),
               "text": (ev.get("Status") or ev.get("EventShortDescription") or "").strip(),
               "detail": (ev.get("EventLongDescription") or "").strip(),
               "where": _place(ev)} for ev in raw]
    first = raw[0] if raw else {}
    code = (first.get("EventCode") or "").upper()
    eta = _date(p.get("ExpectedDeliveryDate"))
    delivered_at = None
    if code in ONTRAC_DELIVERED:
        state, status = "delivered", "Delivered"
        delivered_at = _date(p.get("UtcDeliveryDateTime")) or _date(first.get("ZonedEventDateTime"))
        eta = None
    elif code in ONTRAC_PENDING:
        state, status, eta = "pending", "Label created", None
    elif code in ONTRAC_DELAYED:
        state, status = "delayed", "Delayed"
    elif code in ONTRAC_OUT:
        state, status = "out", "Out for delivery"
    else:
        state, status = "transit", "In transit"
    detail = (first.get("EventLongDescription") or first.get("EventShortDescription") or first.get("Status") or "")
    return {"state": state, "status": status, "detail": detail.strip(), "where": _place(first), "eta": eta,
            "delivered_at": delivered_at, "events": events}


def friendly_date(iso, today=None):
    """"2026-12-03" -> "today" / "tomorrow" / "Thu, Dec 3"."""
    try:
        d = dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    today = today or dt.date.today()
    if d == today:
        return "today"
    if d == today + dt.timedelta(days=1):
        return "tomorrow"
    if d == today - dt.timedelta(days=1):
        return "yesterday"
    return f"{d:%a}, {d:%b} {d.day}" + (f" {d.year}" if d.year != today.year else "")


if __name__ == "__main__":        # ideas_track.py <number> [carrier]: print what Ideas would see
    import sys
    num = sys.argv[1]
    car = sys.argv[2] if len(sys.argv) > 2 else detect_carrier(num) or "other"
    print(carrier_name(car), tracking_url(car, num))
    print(json.dumps(fetch(car, num), indent=1))
