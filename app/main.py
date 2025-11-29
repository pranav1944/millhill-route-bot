import os
import httpx
from fastapi import FastAPI, Form
from fastapi.responses import Response

# ============================
# CONFIG – TfL key + station IDs
# ============================

# TfL APP KEY comes from environment (set this on Render as TFL_APP_KEY)
TFL_APP_KEY = os.environ.get("TFL_APP_KEY", "")

# StopPoint IDs (Northern line)
LONDON_BRIDGE_ID = "940GZZLULNB"
CAMDEN_TOWN_ID = "940GZZLUCTN"
FINCHLEY_CENTRAL_ID = "940GZZLUFYC"
WATERLOO_ID = "940GZZLUWLO"  # Waterloo (Northern line platforms)

# Your real travel times (minutes)
WALK_TO_LB_MIN = 10

LB_TO_CAMDEN_MIN = 15          # London Bridge → Camden Town
LB_TO_FINCHLEY_MIN = 30        # London Bridge → Finchley Central

LB_TO_WATERLOO_JUB_MIN = 4     # Jubilee LB → Waterloo
WATERLOO_INTERCHANGE_MIN = 4   # walking/change time at Waterloo
WATERLOO_TO_MHE_MIN = 30       # Waterloo → Mill Hill East (Northern)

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
    # 1) Fetch arrivals for all key Northern stops
    lb_arr = northern_only(get_arrivals(LONDON_BRIDGE_ID))
    camden_arr = northern_only(get_arrivals(CAMDEN_TOWN_ID))
    finchley_arr = northern_only(get_arrivals(FINCHLEY_CENTRAL_ID))
    waterloo_arr = northern_only(get_arrivals(WATERLOO_ID))

    if not lb_arr and not camden_arr and not finchley_arr and not waterloo_arr:
        return "I can't see any Northern line data right now. Try again in a moment."

    # ---------- DIRECT OPTION (London Bridge → Mill Hill East) ----------
    direct_wait = None
    direct_summary = "No direct Mill Hill East trains from London Bridge."

    direct_candidates = [a for a in lb_arr if is_mill_hill_east(a)]
    if direct_candidates:
        best = None
        for a in direct_candidates:
            secs = a.get("timeToStation", 0)
            # must have at least WALK_TO_LB_MIN minutes to get to LB
            if secs < WALK_TO_LB_MIN * 60:
                continue
            if best is None or secs < best.get("timeToStation", 999999):
                best = a
        if best:
            direct_wait = mins_from_secs(best["timeToStation"])
            direct_summary = (
                f"Direct: Mill Hill East train in ~{direct_wait} min "
                f"from London Bridge."
            )

    # ---------- CAMDEN OPTION ----------
    camden_wait = None
    camden_summary = "No Mill Hill East trains at Camden Town."

    # time you need from office to Camden (walk + LB→Camden)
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
                f"(change at Camden)."
            )

    # ---------- FINCHLEY OPTION ----------
    finchley_wait = None
    finchley_summary = "No Mill Hill East trains at Finchley Central."

    # must have at least one High Barnet branch train from LB (otherwise you can't reach Finchley)
    has_high_barnet = any(is_high_barnet_branch(a) for a in lb_arr)

    min_finchley_secs = (WALK_TO_LB_MIN + LB_TO_FINCHLEY_MIN) * 60
    finchley_mhe = [a for a in finchley_arr if is_mill_hill_east(a)]

    if has_high_barnet and finchley_mhe:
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
                f"(change at Finchley; needs High Barnet branch)."
            )

    # ---------- WATERLOO OPTION (Jubilee + change + Northern) ----------
    waterloo_wait = None
    waterloo_summary = "No Mill Hill East trains at Waterloo."

    # total time from office to being on Northern platform at Waterloo:
    # walk → LB, Jubilee to Waterloo, change at Waterloo
    min_waterloo_secs = (
        WALK_TO_LB_MIN
        + LB_TO_WATERLOO_JUB_MIN
        + WATERLOO_INTERCHANGE_MIN
    ) * 60

    waterloo_mhe = [a for a in waterloo_arr if is_mill_hill_east(a)]

    if waterloo_mhe:
        best = None
        for a in waterloo_mhe:
            secs = a.get("timeToStation", 0)
            if secs < min_waterloo_secs:
                continue
            if best is None or secs < best.get("timeToStation", 999999):
                best = a
        if best:
            waterloo_wait = mins_from_secs(best["timeToStation"])
            waterloo_summary = (
                f"Via Waterloo: Mill Hill East train in ~{waterloo_wait} min "
                f"(Jubilee to Waterloo, 4 min change, then Northern)."
            )

    # ---------- CHOOSE BEST ROUTE ----------
    options = []
    if direct_wait is not None:
        options.append(("DIRECT", direct_wait))
    if camden_wait is not None:
        options.append(("CAMDEN", camden_wait))
    if finchley_wait is not None:
        options.append(("FINCHLEY", finchley_wait))
    if waterloo_wait is not None:
        options.append(("WATERLOO", waterloo_wait))

    if not options:
        return (
            "I found Northern line data, but no realistic Mill Hill East option "
            "given your walk and travel times. Try again in a few minutes."
        )

    best_route, best_wait = min(options, key=lambda x: x[1])

    if best_route == "DIRECT":
        recommendation = "✅ Recommendation: Take the DIRECT Mill Hill East train from London Bridge."
    elif best_route == "CAMDEN":
        recommendation = "✅ Recommendation: Go via CAMDEN TOWN (change there)."
    elif best_route == "FINCHLEY":
        recommendation = "✅ Recommendation: Go via FINCHLEY CENTRAL (change there)."
    else:  # WATERLOO
        recommendation = "✅ Recommendation: Go via WATERLOO (Jubilee + Northern)."

    # ---------- Final message ----------
    msg = (
        "Live route check: London Bridge → Mill Hill East\n"
        f"- Walk to London Bridge: ~{WALK_TO_LB_MIN} min\n"
        f"- LB → Camden: {LB_TO_CAMDEN_MIN} min\n"
        f"- LB → Finchley: {LB_TO_FINCHLEY_MIN} min\n"
        f"- LB → Waterloo (Jubilee): {LB_TO_WATERLOO_JUB_MIN} min, "
        f"+ {WATERLOO_INTERCHANGE_MIN} min change at Waterloo\n\n"
        f"{direct_summary}\n"
        f"{camden_summary}\n"
        f"{finchley_summary}\n"
        f"{waterloo_summary}\n\n"
        f"{recommendation}\n\n"
        "(Based on live TfL `timeToStation` plus your walk / interchange times.)"
    )

    return msg


# ============================
# FastAPI endpoint for Twilio
# ============================

@app.post("/twilio/webhook")
async def twilio_webhook(From: str = Form(...), Body: str = Form(...)):
    text = Body.strip().lower()

    print("📩 Incoming WhatsApp message")
    print("From:", From)
    print("Body:", Body)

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
