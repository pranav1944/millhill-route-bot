import os
import httpx
from fastapi import FastAPI, Form
from fastapi.responses import Response
from datetime import datetime, timezone, timedelta

# ============================
# CONFIG – PUT YOUR KEY HERE
# ============================

TFL_APP_KEY = os.environ.get("TFL_APP_KEY", "")

# StopPoint IDs (Northern line)
LONDON_BRIDGE_ID = "940GZZLULNB"
CAMDEN_TOWN_ID = "940GZZLUCTN"
FINCHLEY_CENTRAL_ID = "940GZZLUFYC"

# Your real travel times (minutes)
WALK_TO_LB_MIN = 10
LB_TO_CAMDEN_MIN = 15
LB_TO_FINCHLEY_MIN = 30


app = FastAPI()


# ============================
# TfL helper functions
# ============================

def tfl_get(url: str):
    try:
        with httpx.Client(timeout=8.0) as c:
            r = c.get(url)
            r.raise_for_status()
            return r.json()
    except Exception as e:
        print("TfL error:", e)
        return None


def get_arrivals(stop_id: str):
    if not TFL_APP_KEY:
        return []
    url = f"https://api.tfl.gov.uk/StopPoint/{stop_id}/Arrivals?app_key={TFL_APP_KEY}"
    data = tfl_get(url)
    return data if data else []


def northern_only(arrivals):
    return [a for a in arrivals if a.get("lineId") == "northern"]


def is_mill_hill_east(a):
    dest = a.get("destinationName", "").lower()
    return "mill hill east" in dest


def is_high_barnet_branch(a):
    dest = a.get("destinationName", "").lower()
    # crude but effective: Barnet / Finchley in dest name → High Barnet branch
    return ("barnet" in dest) or ("finchley" in dest)


def mins_from_secs(secs):
    return max(int(round(secs / 60)), 0)


# ============================
# Core route choice logic
# ============================

def compute_best_route_message() -> str:
    now = datetime.now(timezone.utc)

    # 1) Fetch arrivals
    lb_arr = northern_only(get_arrivals(LONDON_BRIDGE_ID))
    camden_arr = northern_only(get_arrivals(CAMDEN_TOWN_ID))
    finchley_arr = northern_only(get_arrivals(FINCHLEY_CENTRAL_ID))

    if not lb_arr and not camden_arr and not finchley_arr:
        return "I can't see any Northern line data right now. Try again in a moment."

    # 2) DIRECT option: Mill Hill East from London Bridge
    direct_wait = None
    direct_summary = "No direct Mill Hill East trains from London Bridge."

    direct_candidates = [a for a in lb_arr if is_mill_hill_east(a)]
    if direct_candidates:
        best = None
        for a in direct_candidates:
            secs = a.get("timeToStation", 0)
            # must be at least WALK_TO_LB_MIN away to reach the station in time
            if secs < WALK_TO_LB_MIN * 60:
                continue
            if best is None or secs < best.get("timeToStation", 999999):
                best = a
        if best:
            direct_wait = mins_from_secs(best["timeToStation"])
            direct_summary = f"Direct: Mill Hill East train in ~{direct_wait} min from London Bridge."

    # 3) CAMDEN option: any MHE train at Camden
    camden_wait = None
    camden_summary = "No Mill Hill East trains at Camden Town."

    # you reach Camden in walk + LB_TO_CAMDEN_MIN
    min_camden_secs = (WALK_TO_LB_MIN + LB_TO_CAMDEN_MIN) * 60
    camden_mhe = [a for a in camden_arr if is_mill_hill_east(a)]
    if camden_mhe:
        best = None
        for a in camden_mhe:
            secs = a.get("timeToStation", 0)
            if secs < min_camden_secs:
                continue
            if best is None or secs < best.get("timeToStation", 999999):
                best = a
        if best:
            camden_wait = mins_from_secs(best["timeToStation"])
            camden_summary = (
                f"Via Camden Town: Mill Hill East train in ~{camden_wait} min "
                f"(you change at Camden)."
            )

    # 4) FINCHLEY option: requires High Barnet branch + MHE at Finchley
    finchley_wait = None
    finchley_summary = "No Mill Hill East trains at Finchley Central."

    has_high_barnet_from_lb = any(is_high_barnet_branch(a) for a in lb_arr)

    min_finchley_secs = (WALK_TO_LB_MIN + LB_TO_FINCHLEY_MIN) * 60
    finchley_mhe = [a for a in finchley_arr if is_mill_hill_east(a)]

    if has_high_barnet_from_lb and finchley_mhe:
        best = None
        for a in finchley_mhe:
            secs = a.get("timeToStation", 0)
            if secs < min_finchley_secs:
                continue
            if best is None or secs < best.get("timeToStation", 999999):
                best = a
        if best:
            finchley_wait = mins_from_secs(best["timeToStation"])
            finchley_summary = (
                f"Via Finchley Central: Mill Hill East train in ~{finchley_wait} min "
                f"(you need a High Barnet branch train from London Bridge)."
            )

    # 5) Choose the smallest wait time
    options = []
    if direct_wait is not None:
        options.append(("DIRECT", direct_wait))
    if camden_wait is not None:
        options.append(("CAMDEN", camden_wait))
    if finchley_wait is not None:
        options.append(("FINCHLEY", finchley_wait))

    if not options:
        return (
            "I found live trains, but none give a realistic Mill Hill East option "
            "with your current walk + travel times. Try again in a few minutes."
        )

    best_route, best_wait = min(options, key=lambda x: x[1])

    if best_route == "DIRECT":
        recommendation = "✅ Recommendation: Take the DIRECT Mill Hill East train from London Bridge."
    elif best_route == "CAMDEN":
        recommendation = "✅ Recommendation: Go via CAMDEN TOWN (change there)."
    else:
        recommendation = "✅ Recommendation: Go via FINCHLEY CENTRAL (change there)."

    msg = (
        "Live route check: London Bridge → Mill Hill East\n"
        f"- Walk to London Bridge assumed: {WALK_TO_LB_MIN} min\n"
        f"- LB → Camden: {LB_TO_CAMDEN_MIN} min, LB → Finchley: {LB_TO_FINCHLEY_MIN} min\n\n"
        f"{direct_summary}\n"
        f"{camden_summary}\n"
        f"{finchley_summary}\n\n"
        f"{recommendation}\n\n"
        "(Times are based on TfL's live countdown `timeToStation`, "
        "plus your walking / travel assumptions.)"
    )

    return msg


# ============================
# FastAPI endpoint
# ============================

@app.post("/twilio/webhook")
async def twilio_webhook(From: str = Form(...), Body: str = Form(...)):
    text = Body.strip().lower()

    if text == "plan":
        reply = compute_best_route_message()
    else:
        reply = (
            "Send *plan* to get the best live route to Mill Hill East "
            "from your office (via London Bridge)."
        )

    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Message>{reply}</Message>
</Response>"""

    return Response(content=twiml, media_type="application/xml")
