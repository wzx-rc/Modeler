"""Assist (v0.36.0): Claude looks at the view and proposes drawings.

Romain, 6 déc 2026 19 h 04 : « l'abonnement Claude Max dispose maintenant de 100$
de crédit API. Renseigne toi donc comment les lier dans le script pour
assister » ; card « Brancher l'API Claude dans PLASMA » : « Bouton Assist ».

One request per click: a capture of the 3D view, what the view shows (scan,
axis, drawings already there) and the user's words go to Claude, which answers
with tool calls: a Tube Path click, a Bevel Path click, a line through points.
Points are pixels of the capture (origin top left). Nothing is made here: the
Maya layer turns the pixels into rays, the session reads the scan there and
shows the proposals; W keeps them, Esc drops them.

No Maya, no network at import: the `anthropic` package is imported only when a
request is made (it lives beside Maya, see VENDOR), so the module is testable
with a fake client.
"""
import base64
import os
import sys

MODEL = "claude-opus-5-5"
MAX_TOKENS = 16000
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# The anthropic package for Maya's Python, installed apart from Maya (survives
# PLASMA updates, touches nothing of Maya): mayapy -m pip install --target <VENDOR> anthropic
# Maya sets HOME to Documents on Windows: the user's folder is USERPROFILE there.
VENDOR = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".plasma_dessin", "vendor")
MAX_PROPOSALS = 12
NO_KEY = "Assist: no API key (set ANTHROPIC_API_KEY, then restart Maya: see LISEZMOI)"

SYSTEM = """You assist a 3D artist doing hard-surface retopology in Maya with PLASMA, a tool where the artist \
draws force lines on a 3D scan and PLASMA fills them with clean quads.

You see one capture of the artist's 3D view. Propose a few drawings that help retopologise what is in view, \
using the tools below. Coordinates are pixels of the capture, origin at the top left, x to the right, y down. \
Put every point ON the scan as seen in the capture (never on the background).

Tools:
- place_tube_path: one click on a tubular part (handle bar, hose, pipe, cable, rod). PLASMA follows the tube \
both ways from the click and fits a round tube. Click in the middle of the tube's visible width, on a straight stretch.
- place_bevel_path: one click on a rounded edge (a fillet between two flat faces). PLASMA reads the rounding \
all along. Click in the middle of the rounding's visible width.
- draw_line: a force line through points on the scan: the outline of a flat face, a crease, a guide where \
edge loops should run. Points at corners and along curves (every 20 to 40 pixels on curves). closed=true for \
a loop.

Rules: prefer few, well-placed drawings over many; at most 12. Do not repeat what the context says is already \
drawn. Give each one a short reason (why), in French. If the view shows nothing to retopologise, call no tool \
and say why in one sentence. After the tool calls, add one short sentence in French for the artist."""

TOOLS = [
    {
        "name": "place_tube_path",
        "description": "Click on a tubular part of the scan (handle, hose, pipe, rod): PLASMA follows it and "
                       "fits a round tube.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Pixel x of the click, in the capture."},
                "y": {"type": "number", "description": "Pixel y of the click (origin top left)."},
                "why": {"type": "string", "description": "Short reason, in French."},
            },
            "required": ["x", "y", "why"],
            "additionalProperties": False,
        },
    },
    {
        "name": "place_bevel_path",
        "description": "Click on a rounded edge (fillet between two flat faces): PLASMA reads the rounding "
                       "all along.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Pixel x of the click, in the capture."},
                "y": {"type": "number", "description": "Pixel y of the click (origin top left)."},
                "why": {"type": "string", "description": "Short reason, in French."},
            },
            "required": ["x", "y", "why"],
            "additionalProperties": False,
        },
    },
    {
        "name": "draw_line",
        "description": "A force line through points on the scan (outline of a flat face, crease, guide).",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "points": {
                    "type": "array",
                    "description": "Pixels [x, y] of the capture, in order, on the scan.",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "closed": {"type": "boolean", "description": "True for a loop."},
                "why": {"type": "string", "description": "Short reason, in French."},
            },
            "required": ["points", "closed", "why"],
            "additionalProperties": False,
        },
    },
]

KINDS = {"place_tube_path": "tube", "place_bevel_path": "bevel", "draw_line": "line"}


class AssistError(Exception):
    """A request that could not be made or answered: its message is for the artist."""


def context_text(ctx):
    """What the view shows, in words, for the request (ctx: dict from the Maya layer)."""
    lines = []
    if ctx.get("scan"):
        lines.append("Scan: %s." % ctx["scan"])
    if ctx.get("bbox"):
        lo, hi = ctx["bbox"]
        lines.append("Scan bounding box (%s): x %.1f..%.1f, y %.1f..%.1f, z %.1f..%.1f." % (
            ctx.get("unit", "cm"), lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
    if ctx.get("view"):
        lines.append("View: %s." % ctx["view"])
    done = ctx.get("drawings") or {}
    if done:
        lines.append("Already drawn: %s." % ", ".join("%d %s" % (n, k) for k, n in sorted(done.items())))
    else:
        lines.append("Nothing drawn yet.")
    return " ".join(lines)


def build_request(png, size, ctx, instruction=""):
    """Arguments of client.beta.messages.create for one capture (png bytes,
    size = (width, height) in pixels)."""
    w, h = size
    text = "Capture: %d x %d pixels. %s" % (w, h, context_text(ctx))
    if instruction and instruction.strip():
        text += "\nThe artist asks: %s" % instruction.strip()
    else:
        text += "\nThe artist asks for proposals for what is in view."
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": SYSTEM,
        "tools": TOOLS,
        "output_config": {"effort": EFFORT},
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": base64.standard_b64encode(png).decode("ascii")}},
                {"type": "text", "text": text},
            ],
        }],
    }


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def parse(response, size):
    """(proposals, words) from a response: proposals = [{"kind": "tube" |
    "bevel" | "line", "px": [(x, y), ...], "closed": bool, "why": str}], pixels
    inside the capture only; words = Claude's sentence for the artist."""
    w, h = size
    if getattr(response, "stop_reason", None) == "refusal":
        raise AssistError("Assist: Claude declined this request")
    props, words = [], []
    for block in getattr(response, "content", None) or ():
        kind = getattr(block, "type", None)
        if kind == "text":
            t = (getattr(block, "text", "") or "").strip()
            if t:
                words.append(t)
            continue
        if kind != "tool_use" or getattr(block, "name", None) not in KINDS:
            continue
        inp = getattr(block, "input", None) or {}
        if not isinstance(inp, dict):
            continue
        if block.name == "draw_line":
            raw = inp.get("points") or []
            pts = []
            for p in raw if isinstance(raw, list) else ():
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    x, y = _num(p[0]), _num(p[1])
                    if x is not None and y is not None and 0 <= x < w and 0 <= y < h:
                        pts.append((x, y))
            closed = bool(inp.get("closed")) and len(pts) >= 3
            if len(pts) < 2:
                continue
        else:
            x, y = _num(inp.get("x")), _num(inp.get("y"))
            if x is None or y is None or not (0 <= x < w and 0 <= y < h):
                continue
            pts, closed = [(x, y)], False
        props.append({"kind": KINDS[block.name], "px": pts, "closed": closed,
                      "why": str(inp.get("why") or "")[:200]})
        if len(props) >= MAX_PROPOSALS:
            break
    return props, " ".join(words)


def make_client():
    """The Anthropic client. Credentials as the SDK finds them: the
    ANTHROPIC_API_KEY variable, or an `ant auth login` profile."""
    if VENDOR not in sys.path and os.path.isdir(VENDOR):
        sys.path.append(VENDOR)
    try:
        import anthropic
    except ImportError:
        raise AssistError("Assist: the anthropic package is not installed for Maya (%s)" % VENDOR)
    try:
        return anthropic.Anthropic()
    except Exception:  # noqa: BLE001 - no credentials: said plainly
        raise AssistError(NO_KEY)


def ask(png, size, ctx, instruction="", client=None):
    """One request: (proposals, words). Raises AssistError with a message for
    the artist when it cannot be made or answered."""
    client = client or make_client()
    kwargs = build_request(png, size, ctx, instruction)
    try:
        import anthropic
    except ImportError:
        anthropic = None
    try:
        response = client.beta.messages.create(**kwargs)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a message
        raise AssistError(_why(exc, anthropic))
    return parse(response, size)


def _why(exc, anthropic):
    """A short message for a failed request (typed SDK errors first)."""
    # v0.36.1 (PC test of 0.36.0): without a key the SDK makes the client and
    # fails at the request, with a long text the palette cut
    if "authentication method" in str(exc) or "api_key" in str(exc):
        return NO_KEY
    if anthropic is not None:
        if isinstance(exc, anthropic.AuthenticationError):
            return "Assist: the API key was refused (check ANTHROPIC_API_KEY)"
        if isinstance(exc, anthropic.PermissionDeniedError):
            return "Assist: this API key may not use the model"
        if isinstance(exc, anthropic.RateLimitError):
            return "Assist: too many requests, try again in a minute"
        if isinstance(exc, anthropic.BadRequestError):
            msg = getattr(exc, "message", "") or str(exc)
            if "credit balance" in msg:
                return "Assist: no API credit left this month (Console > Billing)"
            return "Assist: request refused (%s)" % msg[:160]
        if isinstance(exc, anthropic.APIStatusError):
            return "Assist: API error %s, try again later" % getattr(exc, "status_code", "?")
        if isinstance(exc, anthropic.APIConnectionError):
            return "Assist: no connection to the API (network)"
    return "Assist: request failed (%s)" % str(exc)[:160]
