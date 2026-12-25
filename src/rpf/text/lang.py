"""Small language guess for filtering: Swedish, English, another language, or unknown for very short texts."""

from __future__ import annotations

import re
from collections import Counter

_STOP = {
    "sv": "och att det är inte jag som på för med en ett av till har den om men så vi kan man var när från hur "
    "mig min mina mitt vad bara också eller nu där här blir varje utan alla måste vill få får ska skall jobbet",
    "en": "the and to of is i it that in for you with on have was but not this be my are at as they so just if "
    "we what your when can or do from about would there how all me out get no has their been had will up "
    "an after each same here were he she them then than because am every time work still even really very don won "
    "didn doesn isn into only again any some more",
    "de": "und der die das ist nicht ich ein eine zu mit auf für den dem es im sich auch wie aber bei wir",
    "da": "og jeg ikke det er at en til af som på med den har vi kan hvad fra blev være noget nogen også hvor",
    "no": "og jeg ikke det er at en til av som på med den har vi kan hva fra ble være noe noen også hvor",
    "nl": "de het een en van ik niet dat is op voor met zijn maar ook aan bij wat naar heb als je",
    "fr": "le la les des et est je ne pas que une un pour dans avec sur mais plus vous nous qui ce il",
    "es": "el la los las que de y es no un una para con por se lo mi pero como más está yo muy",
    "pt": "o a os as que de e não um uma para com por se eu mas como mais está muito você isso",
    "it": "il la di che e non un una per con sono mi ma come più questo gli del della anche",
    "fi": "ja on ei se että en mutta kun niin jos hän olen oli myös kuin vain mitä tämä",
}
_LANGUAGES: dict[str, list[str]] = {}
for _lang, _words in _STOP.items():
    for _word in set(_words.split()):
        _LANGUAGES.setdefault(_word, []).append(_lang)
_TOKEN = re.compile(r"[a-zåäöéèüßæøñçàâêîôû]+")


def guess_language(text: str) -> str:
    """Returns sv, en, other or an empty string when the text is too short to tell."""
    tokens = _TOKEN.findall(text[:1500].lower())
    if not tokens:
        return ""
    hits = Counter(lang for token in tokens for lang in _LANGUAGES.get(token, ()))
    best = max(_STOP, key=lambda k: (hits[k], k == "en", k == "sv"))
    top = hits[best]
    if top < 2 or top / len(tokens) < 0.12:
        if re.search(r"[åäö]", text, re.I) and not re.search(r"[üßæøñç]", text, re.I) and hits["sv"]:
            return "sv"
        return ""
    if best in ("da", "no") and re.search(r"[äö]", text, re.I) and hits["sv"] >= top - 1:
        best = "sv"
    return best if best in ("sv", "en") else "other"
