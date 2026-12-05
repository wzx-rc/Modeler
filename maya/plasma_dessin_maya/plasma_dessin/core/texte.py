"""Textes affichés dans le viewport.

Le texte de MUIDrawManager (Viewport 2.0) ne dessine que l'ASCII : un accent
ou un « · » y fait apparaître des carrés puis tout l'alphabet de la police.
Les textes du viewport passent donc par `ascii_text` ; la palette (Qt) garde
les accents.
"""
import unicodedata

_SPECIAL = {
    "·": "-", "•": "-", "«": '"', "»": '"', "“": '"', "”": '"', "‘": "'", "’": "'",
    "–": "-", "—": "-", "…": "...", "×": "x", "°": " deg", "→": "->", "←": "<-",
    "≤": "<=", "≥": ">=", "≈": "~", "±": "+/-", "œ": "oe", "Œ": "OE", "æ": "ae",
    "Æ": "AE", "ß": "ss", "θ": "theta", " ": " ", " ": " ",
}


def ascii_text(text):
    """Le même texte en ASCII pur : accents retirés (é -> e), signes remplacés."""
    if text is None:
        return ""
    text = str(text)
    if text.isascii():
        return text
    out = []
    for ch in text:
        if ord(ch) < 128:
            out.append(ch)
            continue
        if ch in _SPECIAL:
            out.append(_SPECIAL[ch])
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) < 128)
        out.append(base if base else "?")
    return "".join(out)
