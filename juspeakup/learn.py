"""Notice names and jargon in the corrections people make, so Ju can offer to remember them.

Only small swaps that sound alike count ("Pria" -> "Priya", "cube control" -> "kubectl").
Ordinary words are left alone: turning every "there" into "their" would do harm.
Nothing is remembered unless the person says yes.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from juspeakup.dictate import extras

# Frequent words, and the ones people mix up. A correction *from* one of these is never learned.
COMMON = frozenset("""zero four five six seven eight nine ten eleven twelve twenty thirty forty fifty hundred thousand
million monday tuesday wednesday thursday friday saturday sunday january february march april june july august september
october november december morning evening night a about after again all also am an and any are around as ask at away back bad be because been
before being best better big both but buy by call came can come could day did do does done down each end even ever every
few find first for from gave get give go goes going gone good got great had has have he hear her here hers him his home
hour how i if in into is it its just keep kind knew know last later least left less let like little long look made make
man many may me mean meet men might mine more most much must my need never new next no not now of off often old on once
one only open or other our out over own part past people place plan please put quite read really right run said same saw
say see seen send sent set she should show since so some soon still stop such sure take talk tell than thank that the
their them then there these they thing things think this those though thought three through time to today told tomorrow
too took two under until up us use used very wait want wants was way we week well went were what when where which while
who whole whose why will wish with won wont work would write wrong year yes yesterday yet you your yours
accept affect brake break by buy cell complement compliment council counsel desert dessert dual duel effect except fair
fare flour flower hole knight loose lose mail male meat passed peace piece plain plane principal principle quiet
rain reign role roll scene site sight cite stationary stationery steal steel tail tale threw waist waste weak weather
whether wood""".split())

_WORD = re.compile(r"[^\W_]+(?:[.'’+#&-][^\W_]+)*[+#]*")


def _key(words: list[str]) -> str:
    return re.sub(r"[\W_]", "", "".join(words)).lower()


def corrections(old: str, new: str) -> list[dict[str, str]]:
    """[{'heard', 'wanted'}] worth offering after someone edited `old` into `new` (at most 3)."""
    a, b = _WORD.findall(old), _WORD.findall(new)
    if not a or not b or len(a) > 20000:
        return []
    known = {(h.lower(), w) for h, w in extras.load_dictionary()}
    out: list[dict[str, str]] = []
    ops = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    changed = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    if changed > max(6, len(a) * 0.4):
        return []  # a rewrite, not corrections
    for tag, i1, i2, j1, j2 in ops:
        if tag != "replace":
            continue
        pairs = [(a[i1:i2], b[j1:j2])]
        if i2 - i1 == j2 - j1 > 1:  # several words next to each other, each corrected
            each = [([x], [y]) for x, y in zip(a[i1:i2], b[j1:j2], strict=True)]
            if all(_alike(x, y) for x, y in each):
                pairs = each
        for heard, wanted in pairs:
            if len(heard) > 3 or len(wanted) > 3 or not _worth(heard, wanted, starts=_starts_sentence(new, wanted)):
                continue
            item = {"heard": " ".join(heard), "wanted": " ".join(wanted)}
            if (item["heard"].lower(), item["wanted"]) not in known and item not in out:
                out.append(item)
    return out[:3]


def _alike(heard: list[str], wanted: list[str]) -> bool:
    return SequenceMatcher(None, _key(heard), _key(wanted), autojunk=False).ratio() >= 0.5


def _starts_sentence(text: str, words: list[str]) -> bool:
    m = re.search(re.escape(words[0]), text)
    return bool(m) and (not text[: m.start()].strip() or text[: m.start()].rstrip()[-1] in ".!?\n")


def _worth(heard: list[str], wanted: list[str], starts: bool) -> bool:
    h, w = _key(heard), _key(wanted)
    if len(h) < 3 or len(w) < 2 or h.isdigit() or w.isdigit():
        return False
    if all(x.lower() in COMMON for x in heard):
        return False
    if h == w:  # only capitals or spacing: worth it for names like "JuSpeakUp", not for a sentence start
        if starts and len(wanted) == 1 and wanted[0][1:] == wanted[0][1:].lower():
            return False
        return any(c.isupper() for c in "".join(wanted)) or len(heard) != len(wanted)
    if not _alike(heard, wanted):
        return False
    # a different form of the same word (plan / plans, walk / walked) is grammar, not a mishearing
    if len(heard) == len(wanted) == 1:
        s, lg = sorted((h, w), key=len)
        if lg.startswith(s) and lg[len(s):] in ("s", "es", "d", "ed", "ing", "ly", "er", "r", "ies"):
            return False
        # two everyday lower-case words: more likely a change of mind
        if wanted[0].islower() and w in COMMON:
            return False
    return True


def remember(heard: str, wanted: str) -> None:
    """Add a correction to My words (Settings), replacing an older one for the same word."""
    heard, wanted = (re.sub(r"\s+", " ", re.sub(r"=>|(?:^|\s)#", " ", x)).strip()[:80] for x in (heard, wanted))
    if not heard or not wanted:
        raise ValueError("Nothing to remember")
    p = extras.dictionary_path()
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    lines = [x for x in lines if x.split("=>", 1)[0].strip().lower() != heard.lower() or "=>" not in x]
    line = f"{heard} => {wanted}"
    if line not in lines:
        lines.append(line)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(x for x in lines if x.strip()) + "\n", encoding="utf-8")


def forget(heard: str, wanted: str) -> None:
    """Undo `remember`."""
    p = extras.dictionary_path()
    if p.exists():
        lines = [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip() != f"{heard} => {wanted}"]
        p.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def apply_to(transcript) -> None:
    """Spell My words the person's way in a new recording."""
    words = extras.load_dictionary()
    for s in transcript.segments if words else []:
        s.text = extras.apply_dictionary(s.text, words)
