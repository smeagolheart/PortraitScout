#!/usr/bin/env python3
"""
portrait_generator.py - turns what Portrait Scout knows about a creature into a prompt and asks an image
generator for candidate portraits.

It is separate from Portrait Scout on purpose. Portrait Scout only calls:

    describe(row, settings)                  -> (subject, character)   text worked out from the game data
    build_prompt(settings, subject, character, extra) -> (prompt, negative prompt)
    Engine(settings).generate(prompt, negative, count, on_image)       -> PNG images

Everything about the LOOK - the prompt template, the styles, and the words for every race, animation, role and
face - is data, in looks.json next to this file; settings.json is your own changes, read over the top of it. Edit
those, not the code. The engine is anything that speaks the Automatic1111 / Forge web API
(POST /sdapi/v1/txt2img). By default that is Portrait Scout's own copy of Forge in ../engine, started in the
background by start_engine.bat; point "url" at another server to use your own instead.

Only the Python standard library is used.
"""
from __future__ import annotations

import atexit
import base64
import colorsys
import json
import os
import hashlib
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "settings.json"
LOOKS_FILE = HERE / "looks.json"


def _load_looks() -> dict:
    """The look of the portraits as Portrait Scout ships it - the prompt, the styles, and the words for every
    race, animation, role, outfit, face and age. It lives in looks.json rather than in this file: the code runs
    the generator, the data says what the pictures should look like. settings.json is read over the top of it,
    key by key, so anything settings.json does not mention comes from here."""
    try:
        return json.loads(LOOKS_FILE.read_text(encoding="utf-8"))
    except OSError as e:
        raise RuntimeError(f"generator/looks.json is missing or cannot be read: {e}") from e
    except ValueError as e:
        raise RuntimeError(f"generator/looks.json is not valid JSON: {e}") from e


DEFAULTS: dict = {
    "_about": "How Portrait Scout talks to an image generator, and where it puts what it makes. The LOOK of the "
              "portraits - the prompt, the styles and every word for races, animations, roles and faces - is not "
              "here: it is data, in looks.json beside this file. settings.json is read over the top of both.",
    "face_bank": {
        "_about": "Start from: a picture starts from a real face (img2img) so that faces differ - the model paints "
                  "nearly one face per description whatever the seed. folder = where the faces are, beside "
                  "Portrait Scout unless a full path: one folder per race (human, elf, dwarf...), human used for any "
                  "race without its own, child only for children. strength = how far from the face the picture may "
                  "go. steps = the steps a picture from the bank is painted in: the engine runs steps x strength of "
                  "them, so 6 at 0.68 costs what 4 plain ones do, and 4 steps leave nothing between keeping the "
                  "photo (0.7) and ignoring it (0.75). A folder may hold male and female folders; the picture's "
                  "gender picks one. scale = how big the face is painted against the bank picture (the bank's are a "
                  "little bigger than a painted head and shoulders). skip = races left to their words, with no "
                  "start picture at all unless they have a folder of their own. Empty on purpose: a race put "
                  "here gets one face for every creature of it, because the engine paints nearly the same face "
                  "from the same words whatever the seed - which is the whole reason for the bank. Duergar, "
                  "svirfneblin and gibberlings were listed here, on the grounds that a human photograph holds a "
                  "dwarf to human proportions and shaves his beard; two dozen deep gnomes wearing one face is "
                  "the worse of the two, and bank_fill paints the beard, the bald head and the broader face "
                  "back on. A beast, a ghost or the undead needs no entry: bank_fits turns those down already.",
        "monster": {"offset": -0.07, "blur": 0, "hulk_strength": 0.85, "hulk_steps": 8, "edit": 0.85},
        "_monster": "An orc, goblin or hobgoblin from the bank. offset = how much less far than a person its "
                    "picture is painted: a person's bank face is a photograph and has to become a painting, so "
                    "too little paint leaves it soft, while a monster's face is made by the words whatever "
                    "happens and paint spent on it only rubs out the bone structure the bank was there for. "
                    "Tuning the person's strength moves the monster with it. strength and steps here override "
                    "the pair outright. hulk_strength and hulk_steps are for an ogre, whose frame is repainted "
                    "rather than kept. edit is the second pass that makes the face a monster - with one pass "
                    "the words do it, and the bank face comes through more.",
        "scale_by_race": {"dwarf": 0.7}, "broad": ["dwarf"], "body_wide": 1.18,
        "beard_edit": {"strength": 1.0, "steps": 4},
        "_beard_edit": "A long beard on a bank face is painted on afterwards, as Change it does: painted over the "
                       "photo's chin first, only its eyes were left and every dwarf came out one face. off: true "
                       "to paint it in one pass again.",
        "drop": ["narrow face with high sharp cheekbones", "a pointed chin", "a mostly human face touched with elven blood"],
        "_drop": "Started from a bank face, a picture leaves out the words that would paint a face of their own over "
                 "it: these, and the face shape, nose, mouth and brows of feature_terms and vary_terms. The race's "
                 "picks stay (a gnome's nose, a dwarf's face), and so do age, expression, eyes, hair and marks.",
        "folder": "faces", "strength": 0.68, "steps": 6, "scale": 0.8, "skip": [],
    },
    "candidates": 2,
    "payload": {
        "_about": "Sent to the engine as is (Forge / Automatic1111 txt2img fields).",
        "steps": 25, "sampler_name": "DPM++ 2M", "scheduler": "SGM Uniform", "cfg_scale": 1, "distilled_cfg_scale": 1.6,
        "width": 656, "height": 1024, "seed": -1, "batch_size": 1,
        "override_settings": {"sd_model_checkpoint": "flux1-dev-bnb-nf4-v2.safetensors"},
    },
    "engine": {
        "_about": "No generator and no models come with Portrait Scout. url = where the generator's API is "
                  "(anything that speaks the Automatic1111 / Forge API). If nothing answers there and autostart is "
                  "true, 'start' is run (from the Portrait Scout folder; {port} is taken from url) and stopped again "
                  "when Portrait Scout closes. To use a generator you already run, set autostart to false and put its "
                  "address in url; 'start' is then never used.",
        "url": "http://127.0.0.1:7861",
        "autostart": True,
        "show_window": False,
        "_show_window": "true: the generator gets a window of its own, so you can watch what it prints (and nothing "
                        "is written to engine.log, because it goes to that window instead).",
        "start": "generator\\start_engine.bat {port}",
        "start_timeout_seconds": 600,
        "vram": "Normal",
        "_vram": "Video memory, set in Setup: Normal, Low (8-12 GB: the model in parts, slower), Very low (about "
                 "6 GB, slower still) or No graphics card (the processor does it all: very slow, and wants plenty of "
                 "RAM). Used from the engine's next start.",
        "image_timeout_seconds": 900,
    },
    "output_folder": "generated",
    "portrait_bmp": {
        "_about": "Size of the .bmp made when you press 'Use this' (the picture is cropped to this shape from the "
                  "middle, then shrunk). 169x266 is the size the HPS portrait project uses for speakers.",
        "width": 169, "height": 266,
        "zoom": 1.0, "top": 0.0,
        "_zoom": "zoom = how much closer the .bmp is than the generated picture (1 = whole picture, 1.25 = a quarter closer, "
                 "which matches the framing of the HPS portraits). top = where the crop starts, as a fraction of the picture's height "
                 "(0 = very top). The crop is centered left to right.",
    },
}
_SEED: dict = json.loads(json.dumps(DEFAULTS))                       # what a new settings.json starts as: your
DEFAULTS.update(_load_looks())                                       # own settings, not a frozen copy of the
_LOOKS_AT: dict = {"at": None}                                       # when looks.json was last read
#                                                                      words - those stay live in looks.json


class GeneratorError(Exception):
    """Something the user can fix (engine missing, not answering...). The message is shown as it is."""


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


#: What looks.json alone decides. An old settings.json (written before the words moved out of this file) holds
#: frozen copies of these, and a copy would quietly shadow looks.json forever - so they are ignored on load and
#: set aside once, into the project's temp folder, in case anything in them is worth lifting over by hand.
_LOOK_KEYS = frozenset(DEFAULTS) - frozenset(_SEED)


def _drop_look_keys(had: dict) -> dict:
    """Keep settings.json to what it is for - the engine, the picture, where things are saved."""
    stale = {k: v for k, v in had.items() if k.lstrip("_") in _LOOK_KEYS or k in _LOOK_KEYS}
    if not stale:
        return had
    kept = {k: v for k, v in had.items() if k not in stale}
    try:
        tmp = HERE.parent / "temp"
        tmp.mkdir(exist_ok=True)
        (tmp / "settings.words-set-aside.json").write_text(json.dumps(stale, indent=2), encoding="utf-8")
        SETTINGS_FILE.write_text(json.dumps(kept, indent=2), encoding="utf-8")
    except OSError:
        pass                                                 # read-only folder: still ignore them in memory
    return kept


def _looks_fresh() -> None:
    """Read looks.json again when it has changed on disk.

    It used to be read once, as the module was imported, while settings.json was read on every call - so an
    edit to the one file that decides how the pictures look did nothing at all until Portrait Scout was
    restarted, and it was easy to conclude the wording lived somewhere else. A half-written file leaves what
    we already have in place."""
    try:
        at = LOOKS_FILE.stat().st_mtime_ns
    except OSError:
        return
    if _LOOKS_AT.get("at") == at:
        return
    try:
        DEFAULTS.update(_load_looks())
    except RuntimeError:
        return                                                   # being saved right now: keep the last good read
    _LOOKS_AT["at"] = at


def load_settings() -> dict:
    """settings.json merged over the defaults; the file is written on first use so there is something to edit.
    The words come from looks.json only: see _drop_look_keys."""
    _looks_fresh()
    if not SETTINGS_FILE.exists():
        try:
            SETTINGS_FILE.write_text(json.dumps(_SEED, indent=2), encoding="utf-8")
        except OSError:
            pass
        return json.loads(json.dumps(DEFAULTS))
    try:
        had = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if "use_creature_colours" in had:                        # written before the spelling was settled
            had.setdefault("use_creature_colors", had.pop("use_creature_colours"))
        return _merge(DEFAULTS, _drop_look_keys(had))
    except (OSError, ValueError) as e:
        raise GeneratorError(f"generator/settings.json could not be read: {e}") from e


# ------------------------------------------------------------------------------------------- description
_HUMANOID = {"human", "elf", "half elf", "dwarf", "halfling", "gnome", "half orc", "tiefling", "drow", "aasimar",
             "duergar", "genasi", "orc", "goblin", "kobold", "ogre", "gnoll", "hobgoblin"}


def term_names(settings: dict, which: str) -> List[str]:
    """The choices offered for 'age_terms' or 'look_terms', in the order they are written in settings.json."""
    return [k for k in (settings.get(which) or {}) if not k.startswith("_")]


BY_ROLE = "By role"


def roles(settings: dict) -> dict:
    """role_terms without its notes: {"Fighter": {"who": ..., "outfit": ..., "also": [...]}, ...}"""
    return {k: v for k, v in (settings.get("role_terms") or {}).items()
            if not str(k).startswith("_") and isinstance(v, dict)}


def find_role(words: object, settings: dict) -> str:
    """The role an animation name says ("CLERIC_FEMALE_ELF" -> "Cleric"), or "". The first role word in the name
    wins: a 'Harlot Fighter' is a courtesan and a 'Nobleman Fighter' a noble, both of them sprites of their own."""
    seq = [str(w).lower() for w in words] if isinstance(words, (list, tuple)) else \
        re.findall(r"[a-z]+", str(words).lower())
    table = roles(settings)
    for w in seq:
        for name, v in table.items():
            if w == name.lower() or w in {str(a).lower() for a in (v.get("also") or [])}:
                return name
    return ""


def sprite(anim: str, settings: dict) -> dict:
    """The sprite_terms entry for an animation name, the longest match first, or {}."""
    aw = set(re.findall(r"[a-z]+", anim.lower()))
    best: Tuple[int, dict] = (0, {})
    for k, v in (settings.get("sprite_terms") or {}).items():
        ks = set(re.findall(r"[a-z]+", str(k).lower()))
        if not str(k).startswith("_") and isinstance(v, dict) and ks and ks <= aw and len(ks) > best[0]:
            best = (len(ks), v)
    return best[1]


NOTHING_PICKED = {"", "none", "no", "auto", "any", "by race", "by role", "nothing"}


def term(settings: dict, table: str, key: str) -> str:
    """What a picked choice is worth in words: the table's wording for it, or - when something was typed in that
    the table has never heard of - those words themselves. Auto, Any, None and the like are worth nothing."""
    k = str(key or "").strip()
    if k.lower() in NOTHING_PICKED:
        return ""
    t = (settings.get(table) or {}).get(k)
    return str(t) if t is not None else k


def outfit_text(settings: dict, outfit: str, gender: str = "", color: str = "", trim: str = "") -> str:
    """An outfit's words with the creature's colors put in, or dropped when there are none."""
    t = (settings.get("outfit_terms") or {}).get(outfit, "")
    if isinstance(t, dict):
        t = t.get(gender) or t.get("male") or next(iter(t.values()), "")
    t = str(t or "")
    if not t:
        return ""
    t = t.replace("{color}", color).replace("{trim}", f" with {trim} trim" if trim else "")
    t = re.sub(r"\b(\w+) \1\b", r"\1", t, flags=re.I)             # "a plain faded faded blue tunic": the
    return " ".join(t.split()).replace(" ,", ",")                #   garment says faded and so does the color


def _face_key(row: dict) -> str:
    """What a creature's face is drawn from: its own creature file. A shared portrait is not proof of one person -
    a stock picture like FARM is worn by twenty unrelated commoners - so it is only used when there is no creature
    file at all, and the name only when there is neither."""
    cres = row.get("cre_list") or row.get("cres") or []
    if cres:
        return "c:" + str(cres[0]).upper()
    for k in ("large_name", "small_name"):
        v = str(row.get(k) or "").strip()
        if v:
            return "p:" + v.upper()
    nm = str(row.get("name") or "").strip().upper()
    return "n:" + nm if nm and nm != "ANY PORTRAIT" else ""        # the stand-in name is not a creature


def face_key(row: dict) -> str:                                    # noqa: F811 - the variant wraps the plain key
    """As _face_key, plus the creature's 'face_variant' when one has been asked for, so a face can be re-rolled
    and still be the same every time afterwards."""
    k = _face_key(row)
    v = str(row.get("face_variant") or "").strip()
    return f"{k}#{v}" if k and v not in ("", "0") else k


def creature_seed(key: str) -> int:
    """A seed that is the same every time for the same creature (python's hash() is salted per run, so not that)."""
    if not key:
        return -1
    return int(hashlib.md5(key.encode("utf-8", "replace")).hexdigest()[:8], 16)


_BALD = ("bald", "balding", "hairless")
_SUBRACE = {"drow": "elf", "duergar": "dwarf", "svirfneblin": "gnome"}   # a kind the race field can only call
#                                                                  by its parent race
_NAME_BLIND = frozenset(("shadow",))    # the Shadow Thieves are a guild of people, not forty-five living shadows
_OF_WHAT = re.compile(r"\bof\s+(?:the\s+)?\w+", re.I)   # ...and "of the Dragon" names a cult, not a dragon
_VAGUE_RACES = frozenset(("human", "fairy", "demonic", "monster", "animal", "mammal", "no race", "undead",
                          "giant", "golem", "elemental", "statue"))
_COVERED_HEAD = ("helm", "hood", "coif", "cowl", "turban", "veil")
_HAIR_COLOR = re.compile(r"\b(greying|graying|grey|gray|white|black|blond|blonde|red|auburn|brown|silver)\s+"
                          r"(?=hair|mane|curls|locks)", re.I)


def features(key: str, settings: dict, has_hair: bool = False, bald: bool = False) -> str:
    """One face, nose and hair for this creature, and sometimes a distinguishing mark - always the same ones.
    has_hair: the creature file gives a hair color, so it has hair - don't draw it bald.
    bald: its sprite is bald, whatever the file says - draw it bald.
    How much of it is said depends on face_detail: the engine paints the nose it wants whatever is asked for,
    so by default only the hair is sent. Everything is still drawn, so the detail setting never moves a face."""
    if not key:
        return ""
    detail = str(settings.get("face_detail") or "light").strip().lower()
    if detail == "off":
        return "a bald head" if bald else ""                  # a sprite with no hair is not a made-up feature
    terms = settings.get("feature_terms") or {}
    rng = random.Random(creature_seed(key))
    out = []
    for slot in ("face", "nose", "hair"):
        pool = [t for t in (terms.get(slot) or []) if str(t).strip()]
        if slot == "hair" and has_hair and not bald:
            kept = [t for t in pool if not any(w in str(t).lower() for w in _BALD)]
            pool = kept or pool                                  # unless bald is all there is
        if pool:
            pick = rng.choice(pool)                              # drawn either way, so the mark below is unmoved
            if detail == "full" or slot == "hair":               # light: the hair, which the engine does paint
                out.append("a bald head" if slot == "hair" and bald else pick)
    marks = [t for t in (terms.get("mark") or []) if str(t).strip()]
    try:
        chance = float(settings.get("feature_mark_chance", 0.35))
    except (TypeError, ValueError):
        chance = 0.35
    if marks and rng.random() < chance and detail == "full":  # a mole is a pixel across at portrait size
        out.append(rng.choice(marks))
    return ", ".join(out)


_FACIAL_HAIR = re.compile(r"\b(beard|bearded|stubble|mustache|moustache|whiskers|goatee|sideburns)\b", re.I)


def _no_facial_hair(text: str) -> str:
    """A look's words without the beard: "thin gray hair and straggly beard" -> "thin gray hair"."""
    out = []
    for clause in (c.strip() for c in text.split(",")):
        if not _FACIAL_HAIR.search(clause):
            out.append(clause)
            continue
        keep = [b for b in re.split(r"\s+and\s+|\s+with\s+", clause) if not _FACIAL_HAIR.search(b)]
        if keep:
            out.append(" and ".join(keep))
    return ", ".join(c for c in out if c)


_HIS = ((r"\bman\b", "woman"), (r"\bmen\b", "women"), (r"\bhis\b", "her"),
        (r"\bhim\b", "her"), (r"\bhe\b", "she"), (r"\bbrother\b", "sister"), (r"\bfellow\b", "woman"))


def _her_words(text: str) -> str:
    """A race written as a man, said of a woman: "shark-headed man" -> "shark-headed woman". Only whole words,
    so human, shaman and manticore are left alone."""
    for pat, now in _HIS:
        text = re.sub(pat, now, text, flags=re.I)
    return text


def womanly(desc: str) -> str:
    """A woman's description without beards or stubble, whatever wrote them in - a saved description from before
    the looks were fixed said "thin gray hair and straggly beard" of an old elf woman, and every picture had one."""
    if not re.search(r"\b(female|woman|girl|lady)\b", desc or "", re.I):
        return desc
    return _no_facial_hair(desc)


def youthen(prompt: str, desc: str, settings: dict) -> str:
    """A young character in a style that asks for a weathered, wrinkled face comes out forty. Said first, and with
    the style's aging words taken out (young_drop), Klein paints the age asked for. A child is said the same way."""
    low = desc.lower()
    if re.search(r"^(a )?child\b|\bchild (male|female)\b|^(girl|boy)\b", low):
        who = "girl" if re.search(r"\b(female|girl)\b", low) else "boy" if re.search(r"\b(male|boy)\b", low) else "child"
        for w in (settings.get("young_drop") or []):
            prompt = re.sub(r"\s*" + re.escape(str(w)) + r",?", "", prompt, flags=re.I)
        lead = str(settings.get("child_lead") or "").replace("{person}", who)
        return (lead + " " + prompt).strip() if lead else prompt
    if not re.search(r"^(young|a young)\b|\byoung (male|female|man|woman)\b|\babout twenty years old\b", low):
        return prompt
    who = "woman" if re.search(r"\b(female|woman)\b", low) else "man" if re.search(r"\b(male|man)\b", low) else "person"
    for w in (settings.get("young_drop") or []):
        prompt = re.sub(r"\s*" + re.escape(str(w)) + r",?", "", prompt, flags=re.I)
    lead = str(settings.get("young_lead") or "").replace("{person}", who)
    return (lead + " " + prompt).strip() if lead else prompt


def _weighted(rnd: object, pool: object, skip: tuple = ()) -> str:
    """One pick from {"brown": 40, "red": 3, ...} by weight; a plain list counts every entry the same."""
    if isinstance(pool, dict):
        items = [(str(k), float(v)) for k, v in pool.items() if not str(k).startswith("_") and str(k) not in skip
                 and isinstance(v, (int, float)) and v > 0]
    else:
        items = [(str(k), 1.0) for k in (pool or []) if str(k) not in skip]
    if not items:
        return ""
    return str(rnd.choices([k for k, _ in items], weights=[w for _, w in items])[0])   # type: ignore[attr-defined]


_RACE_UNWRITTEN = "{race}, with the head and face of a {race}"
#   "and not of a person" used to follow. The model cannot act on a negation - at CFG 1 with no negative
#   prompt "not" is just another word - and five knights of an unwritten race came back five ordinary men.
#   What it was really doing was keeping the face bank away, which bank_unwritten now says outright.

_BEASTLY = re.compile(r"\b(were\w*|lycanthrope|wolf|wolf's|fur|furred|muzzle|snout|fangs|beak|feathers?|"
                      r"tentacles?|hyena|gnoll|lizard|fish|scales|scaled|insect|mandibles|rat|animal|beast|"
                      r"not of a person|skeleton|skull|bones|undead spirit|mind flayer|beholder|golem|elemental|"
                      r"slime|ooze|dragon|wyvern|spider|cat|dog|hound|horse|bear|boar|deer|stag|rabbit|squirrel|chicken|cow|calf|"
                      r"bird|owl|raven|eagle|snake|bat|beetle|panther|leopard|tiger|lion|ape|baboon|monkey|"
                      r"imp|mephit|quasit|"
                      r"ghoul|ghast|zombie|mummy|lich|revenant|wight|corpse|undead)\b")
#   the undead too: a grizzled age, a heavy jowly face and an ear ring made a ghoul an old man


_UNDEAD = re.compile(r"\b(ghoul|ghast|zombie|mummy|lich|revenant|wight|corpse|undead|skeleton|skull|spectre|ghost|"
                     r"wraith|vampire)\b")
_TINY_FIEND = re.compile(r"\b(imp|mephit|quasit|homunculus)\b")   # knee-high and winged: no face bank
_FACED_UNDEAD = re.compile(r"\b(undead|zombie|ghoul|ghast|wight|revenant|corpse|rotting|rotted|rotten|"
                           r"decayed|decaying|putrid)\b")          # dead, but with a face still on it
_FACELESS = re.compile(r"\b(skeleton|skeletal|skull|bones|bony|lich|mummy|spectre|specter|ghost|wraith|"
                       r"spirit|apparition|phantom|wisp)\b")       # nothing a photograph of a face can help
_MONSTROUS = re.compile(r"\b(goblin|hobgoblin|xvart|orc|ogre|ogrillon|half-ogre|troll|githyanki|gnoll|bugbear|"
                        r"minotaur|yuan-ti|demon|devil|tanar'ri)\b")
#   a face given in full by its race: a person's nose, eyes, skin tone and haircut on it make it a man painted red


def _vary_face(rnd: object, settings: dict, desc: str = "") -> str:
    """A face in words, drawn at random, for one picture of a Generate: age, face, nose, mouth, eyes, hair and
    sometimes a mark. Whatever the description already says is left out - its age, its hair color, its eyes -
    so it is never contradicted."""
    terms = settings.get("vary_terms") or {}
    low = desc.lower()
    if _MONSTROUS.search(low) and terms.get("monster"):            # (fangs or hide do not make it a beast)
        mt = terms.get("monster") or {}                         # a goblin's face kept a goblin's: told apart by
        bits = []                                                # build, age, temper and the marks of a hard life
        long_ = bool(re.search(r"\b(huge|enormous|long|elongated)\b[^,]{0,30}\bface\b", low))   # a sprite's own
        ears_ = bool(re.search(r"\bears\b[^,]{0,60}\b(top of|upward|crown)\b", low))     # long face
        for k, skip in (("age", r"\b(young|old|aged|grizzled|prime)\b"),     # still varies, within its length; ears
                        ("long_face" if long_ else "face", ""),            # on top get no ear marks, or a second
                        ("expression", ""),                                # pair is drawn at the sides
                        ("mark", ""), ("detail", "")):              # face and temper said first win over the race's
            pool = mt.get(k) or (mt.get("face") if k == "long_face" else None)
            if pool and ears_:
                pool = ({w: n for w, n in pool.items() if not re.search(r"\bears?\b", w)} if isinstance(pool, dict)
                        else [w for w in pool if not re.search(r"\bears?\b", w)])
            if pool and not (skip and re.search(skip, low)):
                bits.append(_weighted(rnd, pool) if isinstance(pool, dict) else rnd.choice(pool))   # type: ignore[attr-defined]
        clothes = vary_clothes(rnd, settings, desc)
        face = ", ".join(b for b in bits if b)
        face = "!" + face if face else ""                        # ! = right after the race's name, not after its words
        return f"{face} || {clothes}" if clothes else face
    if _BEASTLY.search(low) or _MONSTROUS.search(low):          # a werewolf given a person's eyes, hair, nose and
        undead = bool(_UNDEAD.search(low))                       # skin tone comes out a man: told apart by its own
        mt = terms.get("undead" if undead else "beast") or {}    # kind of words instead - temper, age, marks
        bits = []
        for k, skip in (("age", r"\b(young|old|aged|grizzled|ancient)\b"), ("expression", ""), ("mark", ""), ("detail", "")):
            pool = mt.get(k)
            if pool and not (skip and re.search(skip, low)):
                bits.append(_weighted(rnd, pool) if isinstance(pool, dict) else rnd.choice(pool))   # type: ignore[attr-defined]
        clothes = vary_clothes(rnd, settings, desc)
        face = ", ".join(b for b in bits if b)               # after the race's own words: what it is comes first
        return f"{face} || {clothes}" if clothes else face

    def pick(k: str) -> str:
        if isinstance(terms.get(k), dict):                       # {"a calm look": 30, ...}: by weight
            return _weighted(rnd, terms.get(k))
        pool = [str(x) for x in (terms.get(k) or [])]
        return rnd.choice(pool) if pool else ""                                       # type: ignore[attr-defined]
    out = []
    if not re.search(r"\b(young|elderly|teen|child|twenties|thirties|forties|fifties|sixties|years)\b|"
                     r"^(very |middle-)?(old|aged)\b|\bold,?\s+(male|female|man|woman)\b", low):   # not "an old scar"
        out.append(pick("age"))
    youngish = bool(re.search(r"\b(young|teen|twenty|twenties|thirty|thirties|child|girl|boy|nine)\b", low + " " + " ".join(out)))
    woman = bool(re.search(r"\b(female|woman|girl|lady|she|her)\b", low))
    for k in ("face", "nose", "mouth"):
        if k not in low or k == "face" and "face" not in low:
            got = pick(k)
            for _ in range(8):                                   # a young face is not weathered or jowly
                if not (youngish and re.search(r"weather|gaunt|lined|jowl|wrinkl|sagging|haggard", got)):
                    break
                got = pick(k)
            out.append(got)
    if "eyes" not in low:
        out.append(pick("eyes"))
    own_hair = [str(x).lower() for x in ((settings.get("feature_terms") or {}).get("hair") or []) if str(x).strip()]
    styled = any(h in low for h in own_hair) or any(re.sub(r"\b(hair|dark|light|[a-z]+-?(brown|gray|grey|white|black|blond|blonde|red))\b|"
                        r"\b(red|black|gray|grey|blond|blonde|brown|auburn|white|silver|sandy|ginger|golden|"
                        r"copper|chestnut|fair|raven|flaxen|platinum|steel|and|a|an)\b", "", c).strip(" -")
                 for c in low.split(",") if re.search(r"\bhair\b", c))   # the creature's own hairstyle is said
    if not styled and not re.search(r"\b(bald|shaven head|hairless|helmet|hood)\b", low):
        hair = pick("hair_female" if woman and terms.get("hair_female") else "hair")
        has_color = bool(re.search(r"\b(red|black|gray|grey|blond|blonde|brown|auburn|white|silver|sandy|ginger|"
                                       r"golden|copper|chestnut|fair|dark|raven|flaxen|platinum)\s+hair\b|"
                                       r"\bhair dyed\b", low))          # the creature file's color wins
        if hair and not has_color:
            said_age = low + " " + " ".join(out)                 # the person's age, not "an old scar"
            oldish = not youngish and bool(re.search(
                r"\b(elderly|ancient|fifty|fifties|sixty|sixties|seventy)\b|"
                r"\bold,?\s+(male|female|man|woman|\w+\s+(male|female))\b|^(very )?old\b", said_age))
            col = _weighted(rnd, terms.get("old_hair_color" if oldish and terms.get("old_hair_color") else "hair_color"),
                            () if oldish else ("gray", "white") if youngish else ())
            hair = re.sub(r"\bhair\b", f"{col} hair", hair, count=1) if "hair" in hair else f"{col} hair, {hair}"
        out.append(hair)
    if not re.search(r"\b(child|girl|boy)\b", low):              # pockmarks and scars are for grown-ups
        out.append(pick("mark"))
    if "brow" not in low:
        out.append(pick("brows"))
    if "skin" not in low and re.search(r"\b(human|half elf|halfling|man|woman|boy|girl)\b", low):
        out.append(f"{_weighted(rnd, terms.get('skin'))} skin" if terms.get("skin") else "")
    if not re.search(r"\b(grin|smil|frown|snarl|scowl|expression|look|smirk|stare|squint)", low):
        out.insert(0, pick("expression"))                    # the strongest of them all: a face moves with it
    face = ", ".join(x for x in out if x)
    clothes = vary_clothes(rnd, settings, desc)
    return f"{face} || {clothes}" if clothes else face



_POSED = re.compile(r"\b(turned|three-quarter|profile|side view|looking (left|right|away|over)|glancing|tilted)\b")


def vary_words(rnd: object, settings: dict, desc: str = "") -> str:
    """A face in words for one picture (see _vary_face), and now and then a slight turn of the head from
    vary_terms' pose list - most portraits face straight ahead, as the game's do, so only a few turn."""
    words = _vary_face(rnd, settings, desc)
    pose = _weighted(rnd, (settings.get("vary_terms") or {}).get("pose") or {})
    if not pose or _POSED.search(desc.lower()):
        return words
    face, sep, clothes = words.partition(" || ")
    face = f"{face}, {pose}" if face.strip("! ") else (f"!{pose}" if face.startswith("!") else pose)
    return f"{face} || {clothes}" if sep else face


_CLOTH_COLORED = re.compile(
    r"\b(red|blue|green|brown|gray|grey|black|white|yellow|orange|purple|gold|silver|tan|ochre|undyed|dyed|"
    r"crimson|maroon|teal|olive|russet|indigo)\b[\w\s-]{0,30}?\b(wool|linen|velvet|leather|cloak|robes?|tunic|kirtle|"
    r"gown|doublet|tabard|surcoat|gambeson|vestments|rags|clothes|armor)\b", re.I)
_ARMORED = re.compile(r"\b(mail|plate|gambeson|helmet|helm|metal armor)\b", re.I)   # leather is not: a pauldron
#                                                                  or gorget on a thief's leathers paints plate


def vary_clothes(rnd: object, settings: dict, desc: str = "") -> str:
    """Clothes in words for one picture: a color when the description gives none, and a detail - patched
    sleeves, a shawl, a belt. Klein paints the same outfit for the same words, so it has to be told apart too."""
    terms = settings.get("vary_terms") or {}
    if not re.search(r"\b(wool|linen|velvet|leather|cloak|robes?|tunic|kirtle|gown|doublet|tabard|surcoat|gambeson|"
                     r"vestments|rags|clothes|armor|mail)\b", desc, re.I):
        return ""                                            # nothing worn to vary: a beast, a spirit
    out = []
    if not _CLOTH_COLORED.search(desc) and terms.get("cloth_color"):
        c_ = _weighted(rnd, terms.get("cloth_color"))
        out.append("undyed clothes" if c_ == "undyed" else f"clothes dyed {c_}" if c_ else "")
    pool = [str(x) for x in (terms.get("cloth_detail_armor" if _ARMORED.search(desc) else "cloth_detail") or [])]
    low_ = desc.lower()                                          # no second hood on a hooded thief, no scarf on a scarf
    pool = [x for x in pool if not any(w in low_ for w in ("hood", "scarf", "kerchief", "cloak", "mantle", "collar")
                                       if w in x.lower())] or pool
    if pool:
        out.append(rnd.choice(pool))                                                  # type: ignore[attr-defined]
    return ", ".join(x for x in out if x)


def vary_merge(desc: str, words: str, settings: Optional[dict] = None) -> str:
    """The description with one picture's Vary words put in: the face right after the race, where Klein looks
    hardest (said last, much of it was ignored), and the clothes at the end, after the outfit they change.
    The race's own words are kept together: a dwarf's beard pushed behind a dozen face words came out shaven."""
    face, _, clothes = (words or "").partition("||")
    face, clothes = face.strip().strip(","), clothes.strip().strip(",")
    if face.startswith("!"):                                     # a monster's: first, where Klein looks hardest -
        face = face[1:].strip()                                  # behind a dozen fixed words it changed nothing
        head, sep, rest = (desc or "").partition(",")
        out = f"{head}, {face}" + (f",{rest}" if sep else "")
        return out + (", " + clothes if clothes else "")
    if face and settings:
        texts = [str(v) for k in ("race_terms", "race_terms_female")
                 for kk, v in (settings.get(k) or {}).items() if not str(kk).startswith("_") and v]
        hit = max((t for t in texts if t and t in (desc or "")), key=len, default="")
        if hit:
            at = desc.index(hit) + len(hit)
            spr = re.match(r"(,\s*(wearing [^,]*|a plain headscarf|a [^,]*\bhood\b[^,]*|[a-z ]+ eyes))+", desc[at:])   # the race's
            #                                                      eyes and the sprite's own gear go with it
            if spr:
                at += spr.end()
            extras = sorted({str(c) for v in (settings.get("race_picks") or {}).values() if isinstance(v, dict)
                             for pool in v.values() if isinstance(pool, dict) for c in pool if c}
                            | {str(v) for k, v in (settings.get("beard_terms") or {}).items()
                               if v and not str(k).startswith("_")}, key=len, reverse=True)
            moved = True
            while moved:                                         # a dwarf's beard, a drow's eyes: the race's own too
                moved = False
                for x in extras:
                    if desc[at:].startswith(", " + x):
                        at += len(x) + 2
                        moved = True
                        break
            out = desc[:at].rstrip(", ") + ", " + face + desc[at:]
            return out + (", " + clothes if clothes else "")
    parts = [c.strip() for c in (desc or "").split(",")]
    if face and parts and parts[0]:
        at = next((i for i, c in enumerate(parts) if re.search(r"\b(male|female|man|woman|boy|girl)\b", c)), 0)
        at = at if ":" in parts[at] else at + 1              # "clean-shaven male human: a huge, round face" is
        parts.insert(at, face)                               # one body: the face words go before it, not inside
    elif face:
        parts = [face]
    if clothes:
        parts.append(clothes)
    return ", ".join(p for p in parts if p)


_SPRITE_RACES = ("half elf", "half orc", "elf", "dwarf", "halfling", "gnome", "human")


def race_key(row: dict, settings: dict) -> str:
    """What race a creature's words should be written from, weighing everything the install says about it: the
    race field, the sprite it walks about as, the colors it was given, and its name. Each line below is one
    piece of evidence beating a weaker one. row["race_fixed"] skips the lot - a race picked by hand on the
    Propose tab is the last word, or picking Dwarf where the name says Orc Guard would keep the orc's tusks."""
    race = str(row.get("race") or "").strip()
    anim = str(row.get("anim") or "").strip()
    aw = set(re.findall(r"[a-z]+", anim.lower()))
    races = {k: v for k, v in settings.get("race_terms", {}).items() if not k.startswith("_")}
    rkey = race.lower().replace("-", " ").replace("_", " ")
    rkey = re.sub(r"^half ?(orc|elf|ogre)$", r"half \1", rkey)      # RACE.IDS writes HALFORC, HALFELF
    if row.get("race_fixed"):                                        # chosen by hand: no more guessing
        return rkey if rkey not in ("no race", "norace", "none") else ""
    anim_race = next((k for k in _SPRITE_RACES if set(k.split()) <= aw), "")
    if rkey in ("no race", "norace", "none"):                        # RACE.IDS NO_RACE: say nothing, or
        rkey = ""                                                    # "the head and face of a no race"
    if not rkey or rkey.startswith("race "):                         # no usable race: look in the animation name
        rkey = anim_race
    elif rkey == "human" and anim_race and anim_race != "human":     # human is the race byte's default, so a sprite
        rkey = anim_race                                             # picked on purpose is the better evidence.
    elif anim_race and rkey not in _SPRITE_RACES and find_role(anim, settings) and \
            (_BEASTLY.search(rkey) or _UNDEAD.search(rkey) or rkey not in races):
        rkey = anim_race                                             # a "golem" walking about as a gnome cleric
    kind = next((k for k in races if k and k not in _SPRITE_RACES and set(k.split()) <= aw), "")
    if kind in _NAME_BLIND and find_role(anim, settings):          # a Shadow Thief is a man in black
        kind = ""
    if kind and _SUBRACE.get(kind) == rkey:                         # the "Drow Female" sprite on a file that says
        rkey = kind                                                  # ELF: the race field has no room for drow
    if kind and (rkey not in races or rkey in _VAGUE_RACES):         # a sirine's file says FAIRY and only its
        rkey = kind                                                  # sprite says sirine; the sprite wins there
    said_kind = str((row.get("colors") or {}).get("kind") or "")    # DrowSkin and the like: the surest of all
    if said_kind in races and said_kind != rkey and (not rkey or rkey in _VAGUE_RACES or rkey in _SPRITE_RACES
                                                     or _SUBRACE.get(said_kind) == rkey):
        rkey = said_kind                                             # a drow filed as an elf - but a goblin
        #                                                              wearing a kobold's colors is still a goblin
    name_ = _OF_WHAT.sub(" ", str(row.get("name") or "").lower())    # "Cult of the Dragon Necromancer" is a man
    named = set(re.findall(r"[a-z]+", name_))                        # of that cult, not a dragon: what a creature
    #                                                                  is named after is not what it is. A Goblin
    #                                                                  Sorcerer and a Coldhearth Lich are still
    #                                                                  read from their names - only what follows
    #                                                                  "of" is set aside
    kind = next((k for k in sorted((x for x in races if x and set(x.split()) <= named),
                                   key=lambda x: -len(x.split())) if k not in _NAME_BLIND), "")
    if (kind and kind != rkey and (rkey in _VAGUE_RACES or rkey in _SPRITE_RACES or kind.endswith(" " + rkey))
            and not (rkey.startswith("half ") and kind == rkey.split()[-1])):   # a half-elf is not an elf
        #                                                              "Dust Mephit" filed as a mephit is a dust
        #                                                              mephit: the name sharpens its own race
        rkey = kind                                                  # a creature called Drow whose file says ELF
    #                                                                  is a drow: the kinds the race field has no
    #                                                                  room for live in the name instead
    #   Only this way round: a half-elf, tiefling or werewolf has no sprite of its own and borrows one, so a
    #   non-human file race keeps what it says however the creature walks around the map.
    spr0 = sprite(anim, settings)
    if spr0.get("race") and rkey not in _SPRITE_RACES:             # Mia the lycanthrope walks around as a human
        rkey = str(spr0["race"])                                     # girl: the sprite shows what she looks like
    return rkey


def describe(row: dict, settings: dict, age: str = "", look: str = "", outfit: str = "",
             mood: str = "", scars: str = "", grime: str = "", beard: str = "") -> Tuple[str, str]:
    """(subject, character) from a Portrait Scout row: gender, race and the animation name (which says what the
    speaker wears: 'Cleric Female Elf', 'Peasant Woman', 'Fat Man'). Nothing here is certain - it is a starting
    point the user can edit before generating.
    The parts, each saying one thing: race and body, Age, Look (the face), Mood (the expression), Role (who they
    are - from the animation name unless one is picked) and Outfit (what they wear - the role's own unless one
    is picked), with the creature's own colors put into the outfit."""
    race = str(row.get("race") or "").strip()
    anim = str(row.get("anim") or "").strip()
    sex = str(row.get("sex") or "").strip().lower()
    aw = set(re.findall(r"[a-z]+", anim.lower()))
    gender = "female" if aw & {"female", "woman", "girl"} else "male" if aw & {"male", "man", "boy"} else \
             "female" if sex == "female" else "male" if sex == "male" else ""   # the sprite's gender first
    races = {k: v for k, v in settings.get("race_terms", {}).items() if not k.startswith("_")}
    rkey = race_key(row, settings)                                   # the race the words are written from, from
    spr0 = sprite(anim, settings)                                    # every piece of evidence the install gives
    child = bool(spr0.get("child")) or age == "Child"
    race_txt = races.get(rkey, "")
    if gender == "female":                                           # a woman of some races needs her own words:
        her_ = str((settings.get("race_terms_female") or {}).get(rkey) or "")
        race_txt = her_ or _her_words(race_txt)                      # her own words where a race has them; else
        #                                                              the race's own, said of a woman: nine of
        #                                                              them are written as men ("shark-headed
        #                                                              man"), which read as "female ... man"
    beard_pick = term(settings, "beard_terms", beard)
    picks_ = (settings.get("race_picks") or {}).get(rkey)
    spr_said_ = str((sprite(anim, settings) or {}).get("text") or "").lower()   # what the sprite shows wins:
    if (sprite(anim, settings) or {}).get("skin_colors") and ((row.get("colors") or {}).get("skin")
                                                            or (row.get("colors") or {}).get("skin_any")) \
            and settings.get("use_creature_colors", True):           # its skin is the creature's own color (an
        spr_said_ += ", skin"                                        # ogre is red in one game file, sallow in
    #                                                                  another): not the race's own skin
    if isinstance(picks_, dict) and race_txt:                        # no pick for a part it already says                        # a drow's red eyes, a dwarf's braided beard:
        rng_ = random.Random(creature_seed(face_key(row)) ^ 0x5EED) if face_key(row) else random.Random()
        for slot_, pool_ in picks_.items():                          # one creature's own, the same every time
            if str(slot_).startswith("_") or not isinstance(pool_, dict):
                continue
            got_ = _weighted(rng_, pool_)                            # drawn either way, so the next slot is unmoved
            if slot_ == "beard" and (gender == "female" or beard_pick) or not got_ or slot_ in race_txt \
                    or re.search(rf"\b{re.escape(str(slot_))}\b", spr_said_):
                continue
            race_txt = f"{race_txt}, {got_}"
    for part_ in ("skin", "ears", "face"):                         # the sprite's skin, ears, face - not the race's
        if race_txt and re.search(rf"\b{part_}\b", spr_said_):    # usual ones (an orog is red, not orc-green,
            race_txt = re.sub(rf",\s*[^,]*\b{part_}\b[^,]*", "", race_txt)   # its ears on top of its head)
    if race_txt and (sprite(anim, settings) or {}).get("bald"):     # a bald sprite: the race's hair goes too
        race_txt = re.sub(r",\s*[^,]*\bhair\b[^,]*", "", race_txt)
    if beard_pick and gender != "female" and race_txt:              # picked by hand: with the race, said early
        race_txt = re.sub(r",\s*[^,]*\bbeard\b[^,]*", "", race_txt)   # instead of the race's own
        race_txt = f"{race_txt}, {beard_pick}"
    if not race_txt and rkey:                                        # a race nobody has written a line for: the
        tmpl_ = settings.get("race_unwritten")                       # model paints a human unless it is told
        tmpl_ = _RACE_UNWRITTEN if tmpl_ is None else str(tmpl_)     # otherwise. Only ever for a race with no
        race_txt = rkey if (rkey in _HUMANOID or not tmpl_) else tmpl_.replace("{race}", rkey)
        #                                                              line of its own in race_terms: write one
        #                                                              for djinni and this is never reached
    if rkey and rkey not in _HUMANOID and rkey not in races and (not gender or _BEASTLY.search(rkey)):
        #                                                              a wolf, male or not, wears no tunic: its
        #                                                              file's colors are a sprite's, not clothes
        subject = anim.lower() or rkey                               # a wolf, a golem...: say what it is
        w_ = subject.split()
        if len(w_) > 1 and w_[0] == rkey:                           # "Wolf Winter" is a winter wolf
            subject = " ".join(w_[1:] + w_[:1])
        return subject, subject
    age_txt = "child" if child else (settings.get("age_terms") or {}).get(age, age.lower()) if age else \
        ("young" if aw & {"boy", "girl", "child"} else "")       # a grown person is what it paints anyway:
    #                                                            only an age that is not the default is worth saying
    said_sex = bool(re.search(r"\b(man|woman|men|women|girl|boy|lad|lass)\b", race_txt.split(",")[0], re.I))
    lead_sex = "" if said_sex else gender                            # "female shark-headed woman" says it twice
    subject = " ".join(x for x in (lead_sex, race_txt.split(",")[0]) if x) or "person"
    if child:                                                        # a child, never "female": the face bank's
        subject = f'{race_txt.split(",")[0]} child'.strip()           # child folder says which
    lead, _, extra = age_txt.partition(",")                          # "old, lined face" -> "old male human, lined face"
    if child:                                                        # "female human" paints a grown woman's body:
        parts = [" ".join(x for x in (lead.strip(), race_txt) if x)]   # just a child; the start face is a girl's
        #                                                              or a boy's (faces/child/female, male)
    else:
        parts = [" ".join(x for x in (lead.strip(), lead_sex, race_txt) if x) or "person"]   # a name and nothing else
    if extra.strip():
        parts.append(extra.strip())
    manlike = rkey in ("", "human", "elf", "half elf", "dwarf", "halfling", "gnome", "half orc", "tiefling",
                       "drow", "aasimar", "duergar", "genasi", "svirfneblin")
    col = dict(row.get("colors") or {}) if settings.get("use_creature_colors", True) else {}
    for slot_ in ("skin", "hair"):                               # a random set in the file (OgreSkin): the game
        any_ = [w for w in str(col.pop(slot_ + "_any", "") or "").split("|") if w]   # paints any of its colors;
        if any_ and not col.get(slot_):                          # one of them, the same for this creature always
            rng_c = random.Random(creature_seed(face_key(row)) ^ 0xC010) if face_key(row) else random.Random()
            col[slot_] = rng_c.choice(any_)
    spr = sprite(anim, settings)
    bald = bool(spr.get("bald"))                                 # the sprite is bald; the file does not know it
    spr_txt = str(spr.get("text") or "")
    if spr_txt and spr.get("front"):                             # what the body is goes with the race itself,
        head, _, tail = spr_txt.partition(":")                   # "very fat, bald male human: a huge round face"
        parts[0] = f"{head.strip()} {parts[0]}" + (f": {tail.strip()}" if tail.strip() else "")
    elif spr_txt:                                                # a helmet: with the race, so the hair under it
        parts[0] = f"{parts[0]}, {spr_txt}"                      # goes unsaid
    if manlike and not rkey and spr_txt and (_BEASTLY.search(spr_txt.lower())   # NO_RACE in the creature file,
                                             or "not a person" in spr_txt.lower()):   # but the sprite says what
        manlike = False                                          # it is: a bird, an empty suit of armor
    feat = features(face_key(row), settings, bool(col.get("hair")), bald) if manlike else ""
    if child and feat:                                              # a child has no battle scars or broken nose
        feat = ", ".join(c for c in feat.split(", ") if not re.search(
            r"\b(scar|burn|pockmark\w*|missing|notched|cauliflower|broken|crooked jaw|receding|balding|bald|graying)\b", c))
    if gender == "female" and feat:                                # a bald head under a peasant woman's headscarf
        feat = ", ".join(c for c in feat.split(", ")               # came out a bearded old man
                         if not re.search(r"\b(bald|balding|receding|widow's peak)\b", c))
    #                                                            a neat side parting on a gnoll helps nobody
    if feat:                                                     # the race says it already: a halfling's button
        said_r = race_txt.lower()                                # nose and curls, a dwarf's broad face - the
        covered = {"face": "face" in said_r, "nose": "nose" in said_r,   # face draw must not argue with them
                   "hair": bool(re.search(r"\b(hair|curls|braids|topknot|bald|beard|mane)\b", said_r))}
        terms_ = settings.get("feature_terms") or {}
        feat = ", ".join(c for c in feat.split(", ")
                         if not any(covered[k] and c in (terms_.get(k) or []) for k in covered))
    style_ = str(col.pop("hair_style", "") or "")                # picked by hand under Colors...: it stands in
    if style_:                                                   # for whatever hair the face draw gave
        feat = ", ".join([c for c in feat.split(", ")
                          if c and not re.search(r"\b(hair|hairline|curls|braids|topknot|bald|mane)\b", c, re.I)]
                         + [style_])
    hair_said = False
    if col.get("hair"):
        feat = _HAIR_COLOR.sub("", feat)                        # the file says what color it is; the draw only
        at = re.search(r"\bhair\b", feat)                      # says what it does. One clause, not two: "short
        if at and not any(w in feat.lower() for w in _BALD):     # neat hair, silver-white hair" is the same hair
            adj = re.sub(r"\s*hair\s*$", "", str(col["hair"])).strip()
            if adj and "hair" not in adj:                         # "hair dyed green" stays a clause of its own
                feat = feat[:at.start()] + adj + " " + feat[at.start():]
                hair_said = True
    said = parts[0].lower()                                      # what the race already covers
    covered = not manlike or any(w in said for w in ("fur", "scale", "hide", "feather", "pelt", "undead",
                                                     "ghostly", "translucent", "skeleton", "bones", "rotting",
                                                     "bandages", "shadow", "mist"))
    #   the color bytes are a sprite's palette: on a face with no skin and no hair - a mind flayer's tentacles,
    #   a doppelganger's blank gray - they are nonsense. What it wears still comes through.
    #                                                            not a face with skin and
    col = {k: v for k, v in col.items() if k != "kind"}          # a label, not something to say
    for slot in ("skin", "hair"):                                # hair on it. Right behind the race: at the end
        if slot == "hair" and hair_said:                         # of a long description the model ignores color
            continue
        own_ = slot == "skin" and bool((sprite(anim, settings) or {}).get("skin_colors"))   # a sprite colored
        if not col.get(slot) or slot in said or (covered and not own_):                     # by its file
            continue
        if slot == "hair" and (bald or any(w in feat.lower() for w in _BALD)     # no hair color on a bald head, nor
                               or any(w in said for w in _COVERED_HEAD)):   # under a helm the sprite never takes off
            continue
        parts.append(col[slot])
    spirit = any(w in race_txt.lower() for w in ("ghostly", "translucent", "mist", "darkness"))
    #                                                            nothing is wearing armor inside a spirit, and the
    #                                                            sprite's class says only which BAM was borrowed
    bare = {str(x).lower().replace("-", " ") for x in (settings.get("bare_races") or []) if not str(x).startswith("_")}
    beast = rkey in bare                                         # a sahuagin's class says which BAM it borrowed,
    #                                                              not that it is wearing a soldier's kit
    dressed = "outfit" in spr                                   # the sprite says what it wears
    role = "" if spirit or beast or (dressed and not spr.get("outfit")) else find_role(anim, settings)
    if role:
        parts.append(str(roles(settings)[role].get("who") or role.lower()))
    feat_at = 0
    if feat and not (bald and "bald" in " ".join(parts[:3]).lower()):
        parts.insert(1, feat)                                # right behind the race, not at the end: this is the
        feat_at = 1
        #                                                      face that tells one creature from another, and Flux
        #                                                      weighs the front of a prompt hardest. Said last,
        #                                                      after a long race line, a role and clothes, it was
        #                                                      barely painted - every deep gnome came out alike
    outfits = settings.get("outfit_terms") or {}
    picked = outfit if outfit in outfits and outfit != BY_ROLE else ""
    if outfit and outfit not in outfits and str(outfit).strip().lower() not in NOTHING_PICKED:
        picked = outfit                                          # typed in by hand: that is what it wears
    wear = picked or (str(spr.get("outfit") or "") if dressed else
                      str(roles(settings)[role].get("outfit") or "") if role else "")
    major, minor = (col.get("major", ""), col.get("minor", "")) if col else ("", "")
    if not wear and major and not (spirit or beast or dressed) \
            and not _BEASTLY.search(race_txt.lower()):           # no role, but the sprite has colored clothes:
        wear = "Plain"                                           # a bare color is painted as a modern shirt.
    #                                                              Not on something furry or scaled: a werewolf's
    #                                                              file carries cloth colors like anyone's, and
    #                                                              bare_races is five races long - the race's own
    #                                                              words are the better test

    fb_ = str(settings.get("outfit_fallback") or "").strip()     # nothing anywhere says what this one wears:
    if not wear and fb_ and not (spirit or beast or dressed) \
            and rkey and (manlike or _MONSTROUS.search(rkey)):   # no role in the animation name, no clothes on
        wear = fb_                                               # the sprite, no cloth color in the file. The
    #                                                              bank face then sat over a shapeless brown
    #                                                              blur, because the words said nothing about
    #                                                              anything below the chin and there was nothing
    #                                                              to paint there. Only people and the manlike
    #                                                              monsters - an orc, a goblin, an ogre, a troll;
    #                                                              a dragon or an elemental wears nothing
    free_wear = bool(wear) and wear not in outfits and str(wear).strip().lower() not in NOTHING_PICKED
    if wear and (picked or free_wear or not (spirit or beast)):
        worn_ = str(wear) if free_wear else outfit_text(settings, wear, gender, major, minor if minor != major else "")
        cold_ = str(settings.get("outfit_cold") or "")           # Icewind Dale: the cold goes on the clothes a
        if worn_ and cold_:                                      # creature actually wears, so an elemental, a
            worn_ += ", " + cold_                                # dragon or an empty suit of plate is left out
        parts.append(worn_)
    metal_ = str(col.get("metal") or "")                     # "fittings" painted plate armor. Only on
    fit_ = str(settings.get("outfit_metal") or "")           # something that wears clothes: a mephit, a wolf
    ok_ = {str(x).lower() for x in (settings.get("metal_words") or [])}   # or a spirit has nothing to buckle.
    if wear and metal_ and fit_ and (not ok_ or metal_.lower() in ok_):   # The creature file's metal slot is
        parts.append(fit_.replace("{color}", metal_))        # a palette index like any other and often holds
    #                                                          a plain hue, so this said "red metal buckles and
    #                                                          clasps" about one time in four, until metal_words
    #                                                          made it name a metal or say nothing at all
    look_txt = term(settings, "look_terms", look)
    if gender == "female" and look_txt:                      # the looks were written for men: a woman keeps
        look_txt = _no_facial_hair(look_txt)                 # the lines and the gray, not the beard
    mood_txt = term(settings, "mood_terms", mood)
    scar_txt = term(settings, "scar_terms", scars or ("" if child else str(settings.get("scar_default") or "")))
    grime_txt = term(settings, "grime_terms", grime or ("" if child else str(settings.get("grime_default") or "")))
    if not manlike and covered:                              # a gnoll's fur, a spectre's mist: no skin to mark
        scar_txt = grime_txt = ""
    for t in (mood_txt, grime_txt, scar_txt, look_txt):      # near the front, not at the end: Flux weighs the
        if t:                                                # front of a prompt hardest, and a scar said last is
            parts.insert(feat_at + 1, t)                     # mostly not painted at all. Behind the drawn face,
    #                                                          which is what tells one creature from another
    return subject, ", ".join(p for p in parts if p)


CURRENT_LOOK = "Current look"


def style_names(settings: dict) -> List[str]:
    """The looks the user can choose from. The top-level 'prompt' is only a fallback now, so it is not offered."""
    return [k for k, v in (settings.get("styles") or {}).items() if not k.startswith("_") and isinstance(v, dict)]


def style_text(settings: dict, style: str = "") -> Tuple[str, str]:
    """The prompt template and negative prompt of a style, as they are now - what the user edits."""
    look = (settings.get("styles") or {}).get(style or str(settings.get("style", "")))
    if isinstance(look, dict) and look.get("prompt"):
        return str(look["prompt"]), str(look.get("negative_prompt", settings.get("negative_prompt", "")))
    return str(settings.get("prompt", "")), str(settings.get("negative_prompt", ""))


def style_zoom(settings: dict, style: str = "") -> Optional[float]:
    """How much the .bmp should be cropped in for this look, when the look says so."""
    look = (settings.get("styles") or {}).get(style or str(settings.get("style", "")))
    try:
        return max(1.0, min(2.5, float(look["zoom"]))) if isinstance(look, dict) and look.get("zoom") else None
    except (TypeError, ValueError):
        return None


def baseline_background() -> str:
    return str(DEFAULTS["background"])


def baseline_text(style: str = "") -> Optional[Tuple[str, str]]:
    """What this style said before anyone edited it, or None for a style of the user's own making."""
    look = (DEFAULTS["styles"] or {}).get(style)
    if isinstance(look, dict):
        return str(look["prompt"]), str(look.get("negative_prompt", DEFAULTS["negative_prompt"]))
    if style in ("", CURRENT_LOOK, str(DEFAULTS["style"])):
        return str(DEFAULTS["prompt"]), str(DEFAULTS["negative_prompt"])
    return None


def save_background(settings: dict, style: str, background: str) -> None:
    """Keep an edited background, and nothing else, in settings.json: in the style when the style has a
    background of its own, otherwise the one every look shares."""
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
    except (OSError, ValueError) as e:
        raise GeneratorError(f"generator/settings.json could not be read: {e}") from e
    if not isinstance(raw, dict):
        raw = {}
    look = (settings.get("styles") or {}).get(style)
    if isinstance(look, dict) and look.get("background"):
        look["background"] = background
        rl = raw.setdefault("styles", {}).setdefault(style, {})
        if isinstance(rl, dict):
            rl["background"] = background
    else:
        raw["background"] = settings["background"] = background
    try:
        SETTINGS_FILE.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    except OSError as e:
        raise GeneratorError(f"generator/settings.json could not be written: {e}") from e


def save_style(settings: dict, style: str, prompt: str, negative: str, zoom: float = 0, background: str = "") -> None:
    """Keep an edited prompt in settings.json (and in the settings already loaded)."""
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
    except (OSError, ValueError) as e:
        raise GeneratorError(f"generator/settings.json could not be read: {e}") from e
    if not isinstance(raw, dict):
        raw = {}
    if background and background != str(settings.get("background", "")):
        raw["background"] = settings["background"] = background      # shared by every look
    if style in ("", CURRENT_LOOK):
        raw["prompt"], raw["negative_prompt"] = prompt, negative
        settings["prompt"], settings["negative_prompt"] = prompt, negative
    else:
        for d in (raw.setdefault("styles", {}), settings.setdefault("styles", {})):
            look = d.get(style)
            new = {**(look if isinstance(look, dict) else {}), "prompt": prompt, "negative_prompt": negative}
            if zoom:
                new["zoom"] = round(float(zoom), 2)
            if negative == str(settings.get("negative_prompt", "")):  # the shared one: let the style keep following it
                new.pop("negative_prompt", None)
            d[style] = new
    try:
        SETTINGS_FILE.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    except OSError as e:
        raise GeneratorError(f"generator/settings.json could not be written: {e}") from e


def save_patch(settings: dict, patch: dict) -> None:
    """Change a few settings (engine address, picture size, steps...) in settings.json and in the loaded settings."""
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
    except (OSError, ValueError) as e:
        raise GeneratorError(f"generator/settings.json could not be read: {e}") from e
    if not isinstance(raw, dict):
        raw = {}
    try:
        SETTINGS_FILE.write_text(json.dumps(_merge(raw, patch), indent=2), encoding="utf-8")
    except OSError as e:
        raise GeneratorError(f"generator/settings.json could not be written: {e}") from e
    settings.update(_merge(settings, patch))


def pick_palette(settings: dict, text: str, own: Optional[List[str]] = None) -> str:
    """{random} in the background text -> one of the color schemes, chosen fresh each time: the style's own
    'background_palettes' when it has them, else the shared list. A winter look wants cold ones, and the
    shared list is warm earth on purpose."""
    if "{random}" not in text:
        return text
    choices = [p for p in (own or settings.get("background_palettes") or []) if str(p).strip()]
    return text.replace("{random}", random.choice(choices) if choices else "muted color")


def fill_prompt(template: str, subject: str, character: str, extra: str = "", background: str = "") -> str:
    """A prompt template with the creature's description (and the background) put in. An empty background takes the
    whole sentence about it out, rather than leaving 'Behind the head, .' in the prompt."""
    character = ", ".join(x.strip().strip(",") for x in (character, extra) if x and x.strip())
    if not background.strip():
        parts = re.split(r"(?<=[.!?])\s+", template)
        template = " ".join(p for p in parts if "{background}" not in p)
    return (template.replace("{subject}", subject.strip()).replace("{character}", character)
            .replace("{background}", background.strip()).strip())


def style_background(settings: dict, style: str = "") -> str:
    """What goes behind the head for this look: the style's own, or the one shared by all of them."""
    look = (settings.get("styles") or {}).get(style or str(settings.get("style", "")))
    if isinstance(look, dict) and look.get("background"):
        return str(look["background"])
    return str(settings.get("background", ""))


def style_palettes(settings: dict, style: str = "") -> Optional[List[str]]:
    """A style's own color schemes for {random}, if it has any."""
    look = (settings.get("styles") or {}).get(style or str(settings.get("style", "")))
    if isinstance(look, dict) and look.get("background_palettes"):
        return [str(x) for x in look["background_palettes"]]
    return None


def build_prompt(settings: dict, subject: str, character: str, extra: str = "", style: str = "") -> Tuple[str, str]:
    tmpl, negative = style_text(settings, style)
    bg = pick_palette(settings, style_background(settings, style), style_palettes(settings, style))
    return fill_prompt(tmpl, subject, character, extra, bg), negative


# ------------------------------------------------------------------------------------------- engine
_DECK_LOCK = threading.Lock()
_FACE_EXT = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp")   # .jfif is a JPEG under another name


def bank_root(settings: dict) -> Path:
    """The face bank folder: beside Portrait Scout unless the settings give a full path."""
    fb = settings.get("face_bank") or {}
    p = Path(str(fb.get("folder") or "faces"))
    return p if p.is_absolute() else Path(__file__).resolve().parent.parent / p


def bank_scale(settings: dict, text: str = "") -> float:
    """How big a bank face is painted, against the bank picture: below 1 for a little more head and shoulders.
    A stout race's own (face_bank.scale_by_race: a dwarf's head at a human's size sat on a body too small).

    Not far below 1. At 0.62 the photo ended at 0.55 of the frame height, so 45% of the start picture was fill,
    and a small head on an enormous body came back painted."""
    fb = settings.get("face_bank") or {}
    try:
        base = float(fb.get("scale", 0.9))
        for race_, sc_ in (fb.get("scale_by_race") or {}).items():
            if not str(race_).startswith("_") and re.search(rf"\b{re.escape(str(race_))}\b", str(text or "").lower()):
                base = float(sc_)
                break
        return max(0.5, min(1.0, base))
    except (TypeError, ValueError):
        return 0.9


def bank_strength(settings: dict) -> float:
    try:
        return max(0.05, min(1.0, float((settings.get("face_bank") or {}).get("strength", 0.68))))
    except (TypeError, ValueError):
        return 0.68


_BEARD_SUBJ = re.compile(r"\b(man|woman|male|female|boy|girl|lad|lass|dwarf|dwarves|elf|elven|human|gnome"
                         r"|halfling|orc|person|figure|warrior|priest|cleric|mage|smith|guard|soldier"
                         r"|captain|monk|knight|barbarian)\b", re.I)


def bank_trim(settings: dict, text: str) -> str:
    """The words for a picture that starts from a bank face, without the ones that paint a face of their own
    over the photo's - a face shape, a nose, a mouth, brows, and the blemishes of the mark lists (freckles, a
    pockmarked face, a mole on the cheek, an old scar on the chin). Fought over, the photo lost and every face
    came out the model's one face again; held to, the photo came back blotched with marks nobody asked for.
    What makes the race (a gnome's nose, a dwarf's face, ears, horns, skin) stays, and so do age, expression,
    eyes, hair, and whatever is in scar_terms - that slot is the one place to put a line the face should
    carry."""
    ft, vt = settings.get("feature_terms") or {}, settings.get("vary_terms") or {}
    phrases: List[str] = [str(x) for x in ((settings.get("face_bank") or {}).get("drop") or [])]
    for src, keys in ((ft, ("face", "nose", "mark")), (vt, ("face", "nose", "mouth", "brows", "mark"))):
        for k in keys:
            v = src.get(k) or []
            phrases += [str(x) for x in (v if isinstance(v, list) else list(v)) if str(x).strip()]
    own_: List[str] = [str(x) for x in (ft.get("mark") or []) if str(x).strip()]   # what one creature always has:
    for picks_ in (settings.get("race_picks") or {}).values():   # its mark ("one eye paler" was on every candidate)
        if isinstance(picks_, dict):                             # and its race's face and cheeks - the photo
            for slot_ in ("face", "cheeks"):                     # gives each candidate its own instead
                own_ += [str(x) for x in (picks_.get(slot_) or {}) if str(x).strip()]
    phrases = sorted(set(phrases + own_), key=len, reverse=True)
    out = []
    for side in str(text or "").split("||"):                    # the face and the clothes halves of Vary words
        parts = [x for x in (y.strip() for y in side.split(",")) if x]
        joined = ", ".join(parts)
        for p in phrases:                                        # whole phrases only, at comma boundaries
            joined = re.sub(r"(^|, )" + re.escape(p) + r"(?=,|$)", "", joined).strip(", ")
        if beard_edit(settings, joined):                         # painted on afterwards (beard_edit): the first
            joined = beard_split(joined)[0]                      # pass keeps the photo's own mouth and chin
        lead = "!" if side.strip().startswith("!") and not joined.startswith("!") else ""
        out.append(lead + joined)
    return " || ".join(x for x in out if x) if "||" in str(text or "") else out[0]


_BEARD_CLAUSE = re.compile(r"(?:^|, )((?:a |an )?[^,]*\bbeard\b[^,]*(?:, (?:bound with )?metal rings)?)", re.I)


def beard_split(text: str) -> Tuple[str, str]:
    """(the words without their long beard, the beard) - or (the words, "") when no long beard is asked for.
    The beard is the whole phrase, commas and all: from the "a ..." that starts it ("a long, full, bushy beard")
    to its tail ("..., bound with metal rings", "..., worked into thin braids tipped with metal beads")."""
    text = str(text or "")
    if not bank_beard(text):
        return text, ""
    m = re.search(r"\bbeard\b", text, re.I)
    if not m:
        return text, ""
    art = max(text.rfind(", a ", 0, m.start()), text.rfind(", an ", 0, m.start()))
    if art >= 0:
        start = art + 2
    else:                                                        # no article of its own ("braided red beard"):
        cut = text.rfind(", ", 0, m.start())                     # its clause starts at the comma before it, and
        start = 0 if cut < 0 or (re.match(r"an? ", text) and not _BEARD_SUBJ.search(text[:cut])) else cut + 2
        #                        ...only at the very start when nothing before it names a person - otherwise
        #                        "a dwarf man, braided red beard" ate the dwarf and the portrait lost its race
    end = text.find(",", m.end())
    end = len(text) if end < 0 else end
    while True:                                                  # its tail goes with it
        t_ = re.match(r",\s*((?:bound with|metal rings|worked into|braided|tipped with|tied with|with |each )[^,]*)", text[end:])
        if not t_:
            break
        end += t_.end()
    return (text[:start].rstrip(", ") + text[end:]).strip(", "), text[start:end].strip(", ")


_HAIR_COLOR = re.compile(r"\b((?:dark |light |pale |graying |grizzled |iron-|salt-and-pepper |snow-|silvery? |steel )?"
                         r"(?:white|gray|grey|silver|black|brown|blond|blonde|red|auburn|ginger|copper|sandy|chestnut|"
                         r"golden|fair))\s+hair\b", re.I)


def beard_color(text: str) -> str:
    """The color a beard painted on afterwards should have: the hair's. An old one's white or gray wins over the
    creature file's color ("thin white hair" from Ancient and "black hair" from its file: white) - painted with no
    color at all, an ancient dwarf got a fine blond beard."""
    found = [m.group(1).lower() for m in _HAIR_COLOR.finditer(str(text or ""))]
    old = [c for c in found if re.search(r"white|gray|grey|silver|salt|grizzled|iron", c)]
    if old:
        return old[0]
    if re.search(r"\b(ancient|very old|elderly|aged|old)\b", str(text or "").lower()) and not found:
        return "gray"
    return found[0] if found else ""


def beard_edit(settings: dict, text: str) -> Optional[Tuple[str, float, int]]:
    """A long beard painted on afterwards, like Change it does it: the first pass keeps the bank face's own
    mouth, chin and jaw - painted over with a beard shape before, only the eyes were the photo's and every
    dwarf came out one face. (prompt, strength, steps), or None for no long beard."""
    _rest, beard = beard_split(text)
    if not beard:
        return None
    fb = (settings.get("face_bank") or {}).get("beard_edit") or {}
    if fb.get("off"):
        return None
    who = "her" if re.search(r"\b(female|woman)\b", str(text or "").lower()) else "him"
    color = beard_color(text)
    if color and not re.search(rf"\b{re.escape(color.split()[-1])}\b", beard, re.I):
        beard = re.sub(r"\b(beard)\b", f"{color} beard", beard, count=1)   # "a long braided white beard"
    long_ = re.sub(r"\s*,?\s*,", ",", re.sub(r"\s*\breaching halfway down (his|her) chest\b", "", beard)).strip(", ")
    long_ = re.sub(r"\s*,?\s*,", ",", re.sub(r"\s*\breaching halfway down (his|her) chest\b", "", beard)).strip(", ")
    same_ = f", the same color as {'her' if who == 'her' else 'his'} hair"
    words = (f"Give {who} {long_}: a very long beard{same_}, that covers the chin and neck and reaches halfway down "
             f"the chest" if "halfway" in beard else f"Give {who} {beard}{same_}")
    keep = str((settings.get("edit_terms") or {}).get("keep") or "Keep everything else exactly the same.")
    try:
        return (f"{words}. {keep}", float(fb.get("strength", 1.0)), int(fb.get("steps", 4)))
    except (TypeError, ValueError):
        return (f"{words}. {keep}", 1.0, 4)


def monster_strength(settings: dict, base: Optional[float] = None) -> float:
    """How far a monster's picture may travel from its bank face, given what a person gets (base).

    The two want opposite things. A person's bank face is a photograph and has to become a painting, so too
    little paint leaves it soft and photographic - the blurred monks. A monster's face is made by the words
    whatever happens, so paint spent on it only rubs out the one thing the bank was there for, the bone
    structure that tells one orc from the next. So a monster is painted less far than a person by
    face_bank.monster.offset, and follows whenever the person's strength is tuned. An absolute
    face_bank.monster.strength overrides the pair of them."""
    m = (settings.get("face_bank") or {}).get("monster") or {}
    if m.get("strength") is not None:
        try:
            return max(0.3, min(1.0, float(m["strength"])))
        except (TypeError, ValueError):
            pass
    try:
        off = float(m.get("offset", -0.07))
    except (TypeError, ValueError):
        off = -0.07
    b = bank_strength(settings) if base is None else float(base)
    return max(0.3, min(1.0, b + off))


def bank_monster(settings: dict, text: str, race: str = "") -> Optional[Tuple[float, int, float]]:
    """(strength, steps, blur) for a monster with a face like a person's - an orc, ogre, goblin, hobgoblin,
    xvart - started from the bank. None for anything else (a person, a beast, the undead, a kobold's snout).

    Painted at a person's own strength and steps unless the settings say otherwise. It used to be painted
    harder and longer, on the grounds that a photograph's features had no business on an orc - but a harder
    paint does not keep the face's shape, it loses it, and what came back was one orc nine times over however
    much the words around it varied. Nine faces in gives nine faces out. The second pass (monster_edit) is
    what makes each of them an orc, and it is told to keep the face it was given. A hulk - a head sunk between
    massive shoulders - is still repainted hard, because the frame itself has to change."""
    low = re.sub(r"\bnot (?:a |an |of a )?[\w-]+|\b[\w]+-like\b|\bpig snout\b|\bon (?:his|her|its|the) skull\b", "", str(text or "").lower())   # "not a kobold",
    #                                                                  "a snout-like nose": no kobold, no snout
    rc = str(race or "").lower()
    if not (_MONSTROUS.search(low) or _MONSTROUS.search(rc)):
        return None
    if _TINY_FIEND.search(low) or _TINY_FIEND.search(rc):            # an imp is not an orc: nothing of a
        return None                                                  # person's face belongs on it
    bare_ = _FACED_UNDEAD.sub("", low)                               # a rotting orc still has a face to start
    #   from, where a skeleton has none. Refusing on the word "undead" meant an undead elf took a bank face
    #   (it is not monstrous, so it never came through here) and an undead orc took none - and painted from
    #   the words alone, every one of them came back the same orc
    if _FACELESS.search(low) or _NOT_A_FACE.search(bare_) or _UNDEAD.search(bare_) or incorporeal(low):
        return None
    m = (settings.get("face_bank") or {}).get("monster") or {}
    if m.get("off"):
        return None
    hulk = bool(re.search(r"\bsmall head sunk\b|\bmassive hunched shoulders\b", low))
    try:
        return ((max(0.3, min(1.0, float(m.get("hulk_strength", 0.85)))) if hulk
                 else monster_strength(settings)),
                max(1, min(60, int(m.get("hulk_steps" if hulk else "steps",
                                         8 if hulk else bank_steps(settings))))),
                max(0.0, float(m.get("blur", 0))), hulk)
    except (TypeError, ValueError):
        return ((0.85 if hulk else bank_strength(settings)),
                8 if hulk else bank_steps(settings), 0.0, hulk)


_EDIT_SKIN = {"half-ogre": "sallow olive skin", "orc": "green skin", "orog": "dull reddish-orange skin", "hobgoblin": "dark reddish-brown skin", "goblin": "sallow yellow-green skin", "xvart": "bright blue skin", "githyanki": "jaundiced yellow skin"}


def monster_edit(settings: dict, text: str, race: str = "", anim: str = "") -> Optional[Tuple[str, float, int]]:
    """The second pass for a monster from the face bank: the first keeps the bank face (a person, but every one
    different), this one makes it the monster in words, keeping the face's own shape. Painted straight from the
    words, every orc or half-ogre comes out one face. (prompt, strength, steps), or None."""
    mon = bank_monster(settings, text, race)
    if not mon or mon[3]:
        return None
    m = (settings.get("face_bank") or {}).get("monster") or {}
    try:
        amt = float(m.get("edit", 0.85))
    except (TypeError, ValueError):
        amt = 0.85
    if amt <= 0:
        return None
    low = str(text or "").lower()
    kind = "half-ogre" if re.search(r"\bhalf.?ogre\b", (anim + " " + low).lower()) else \
        (_MONSTROUS.search(low) or _MONSTROUS.search(str(race or "").lower()))
    kind = kind if isinstance(kind, str) else kind.group(0) if kind else "monster"
    tpl = str((settings.get("monster_edits") or {}).get(kind) or "")
    if tpl:
        skin_ = re.search(r"[^,:]*\bskin\b[^,]*", low)
        sk_ = skin_.group(0).strip() if skin_ else _EDIT_SKIN.get(kind, "coarse skin")
        who_ = "woman" if re.search(r"\b(female|woman)\b", low) else "man"
        return (f"Make this {who_} {tpl.replace('{skin}', sk_)}. Paint the neck, shoulders and clothing in full "
                f"sharp detail - cloth, leather, fur or bare hide, with folds, seams and edges, never a soft haze "
                f"or a flat smudge. Keep the same person: {'her' if who_ == 'woman' else 'his'} own face shape and "
                f"features, any helmet or headgear, and the pose, framing, lighting and painting style.",
                amt, max(1, int(m.get("steps", 8))))
    rk = "ogre" if kind == "half-ogre" else kind
    words = [w.strip() for w in str((settings.get("race_terms") or {}).get(rk) or "").split(":")[-1].split(",")[1:] if w.strip()]
    words = [w for w in words if not re.search(r"\b(not|human|close up|tiny head|gigantic)\b", w)][:4]
    skin = re.search(r"[^,]*\bskin\b[^,]*", low)
    if skin and not any("skin" in w for w in words):
        words.append(skin.group(0).split(":")[-1].strip())
    who = "woman" if re.search(r"\b(female|woman)\b", low) else "man"
    feats = ", ".join(words) or "a coarse brutish face"
    return (f"Make this {who} a coarse brutish {kind}: {feats}. Paint the neck, shoulders and clothing in full "
            f"sharp detail - cloth, leather, fur or bare hide, with folds, seams and edges, never a soft haze or a "
            f"flat smudge. Keep the same person: his own face shape and features, any helmet or headgear, and the "
            f"pose, framing, lighting and painting style."
            .replace("his own", "her own" if who == "woman" else "his own"),
            amt, max(1, int(m.get("steps", 8))))


def bank_steps(settings: dict) -> int:
    try:
        return max(1, min(60, int((settings.get("face_bank") or {}).get("steps", 6))))
    except (TypeError, ValueError):
        return 6


_CHILDISH = re.compile(r"\b(nine years old|(?<!not )a (?:small )?child\b|(?<!not a )(?<!not a small )child\b|boy|girl|kid)\b")
#                                                                  "child male human" from Age, not "not a child"


_NOT_A_FACE = re.compile(r"\b(were\w*|lycanthrope|muzzle|snout|beak|tentacles?|mandibles|hyena|gnoll|lizard\w*|"
                         r"insect\w*|not of a person|skeleton|undead spirit|mind flayer|beholder|golem|elemental|"
                         r"slime|ooze|dragon|wyvern|animal|beast|kobold|ghoul|ghast|zombie|mummy|lich|revenant|"
                         r"wight|corpse|undead|spectre|specter|ghost|wraith)\b")
#   narrower than _BEASTLY: a fur-trimmed cloak or a raven brooch is still a person's face


def bank_unwritten(settings: dict, race: str = "") -> bool:
    """Whether this race has no line of its own in race_terms and is not one of the manlike races.

    Nobody has said what it looks like, so a photograph of a man is a poor guess: it could be a drider or a
    will-o-wisp. This used to be told by the words "not of a person" in the unwritten-race template, which
    meant the model was sent a negation it cannot act on - at CFG 1 with no negative prompt "not" is just
    another word, and five Slayer Knights of Xvim came back five ordinary men. The flag and the prompt are
    separate things now: this says what the bank should do, and the template says what the model is told."""
    rk = race_key({"race": race}, settings)
    if not rk or rk in _HUMANOID:
        return False
    return not str((settings.get("race_terms") or {}).get(rk) or "").strip()


def bank_fits(text: str, race: str = "") -> bool:
    """Whether a person's photo is a fair start: not for beasts, monsters, the undead or ghosts, whose faces the
    words have to make on their own."""
    low, rc = text.lower(), str(race or "").lower()
    if rc and not re.search(rf"\b{re.escape(rc)}\b", low):          # Mia the lycanthrope walks about as a human
        rc = ""                                                      # girl, and is described as one
    if rc and (_BEASTLY.search(rc) or _MONSTROUS.search(rc) or _UNDEAD.search(rc) or _NOT_A_FACE.search(rc)):
        return False
    if _BANK_LOOK.search(low):                                     # a photo's hair, shirt and clean chin win over
        return False                                                 # the words: a bald, bearded, bare-chested
    return not (_NOT_A_FACE.search(low) or _MONSTROUS.search(low) or _TINY_FIEND.search(low) or incorporeal(low))   # beggar came out combed


_BANK_LOOK = re.compile(r"\b(?!x)x\b")                             # nothing for now: bald, beards, bare chests and
#                                                                  ponytails are painted in by bank_fill


_TAGS_CACHE: dict = {}


def bank_tags(settings: dict) -> dict:
    """What every face in the bank looks like, measured from the dataset's own parsing maps by
    generator/bank_tools.py: hair color and length, facial hair, skin tone. Empty when the index has
    not been built - bank_pick then deals blind, as it always did."""
    root = bank_root(settings)
    f = root / "_index" / "bank_tags.json"
    try:
        st = f.stat().st_mtime_ns
    except OSError:
        return {}
    if _TAGS_CACHE.get("at") != st:
        try:
            _TAGS_CACHE.update(at=st, tags=json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}
    return _TAGS_CACHE.get("tags") or {}


_HAIR_WORDS = (
    ("blonde", r"\b(blonde?(?:[- ]hair(?:ed)?)?|golden[- ]hair(?:ed)?|flaxen|straw[- ]colou?red|"
               r"fair[- ]haired|yellow[- ]hair(?:ed)?)\b"),
    ("red", r"\b(red[- ]hair(?:ed)?|redhead|ginger|auburn|copper[- ]hair(?:ed)?|russet[- ]hair(?:ed)?|"
            r"rust[- ]hair(?:ed)?|fiery hair)\b"),
    ("gray", r"\b(gr[ae]y[- ]hair(?:ed)?|white[- ]hair(?:ed)?|silver[- ]hair(?:ed)?|hoary|"
             r"snowy[- ]hair(?:ed)?|gr[ae]ying|salt[- ]and[- ]pepper)\b"),
    ("black", r"\b(black[- ]hair(?:ed)?|raven[- ]hair(?:ed)?|jet[- ]black hair|coal[- ]black hair)\b"),
    ("brown", r"\b(brown[- ]hair(?:ed)?|chestnut[- ]hair(?:ed)?|brunette|mousy|dark[- ]brown hair)\b"),
)
_LONG_HAIR = re.compile(r"\b(long hair|long,? [a-z]+ hair|flowing hair|mane|braid|braids|braided|"
                        r"plait|plaits|hair (?:falls|spills|hangs) |waist[- ]length|shoulder[- ]length)\b")
_SHORT_HAIR = re.compile(r"\b(short hair|cropped|close[- ]cropped|shorn|buzzed|shaved head|bald)\b")
_HAS_BEARD = re.compile(r"\b(beard|bearded|whisker|whiskers|stubble|moustache|mustache|goatee|"
                        r"side[- ]whiskers|muttonchops)\b")
_NO_BEARD = re.compile(r"\b(clean[- ]shaven|shaven|beardless|smooth[- ]chinned)\b")
_OLDISH = re.compile(r"\b(old|elder|elderly|aged|ancient|venerable|wizened|grandmother|grandfather|"
                     r"greybeard|graybeard)\b")
_DARK_SKIN = re.compile(r"\b(dark[- ]skinned|brown[- ]skinned|black[- ]skinned|ebony|dusky|"
                        r"deep brown skin|rashemi|calishite|chultan|turami)\b")
_PALE_SKIN = re.compile(r"\b(pale|fair[- ]skinned|ashen|wan|milk[- ]white|pallid|northern)\b")


def bank_wants(text: str) -> dict:
    """The few things about a description that a photograph can actually settle before the painting
    starts: hair color and length, facial hair, age in the hair, skin tone. Everything else is left
    to the words."""
    low = str(text or "").lower()
    w: dict = {}
    for name, pat in _HAIR_WORDS:
        if re.search(pat, low):
            w["hair"] = name
            break
    if "hair" not in w and _OLDISH.search(low):
        w["hair"] = "gray"                                     # an old man with no color named is grey
    if _LONG_HAIR.search(low):
        w["long"] = True
    elif _SHORT_HAIR.search(low):
        w["long"] = False
    if _NO_BEARD.search(low):
        w["beard"] = False
    elif _HAS_BEARD.search(low):
        w["beard"] = True
    if _DARK_SKIN.search(low):
        w["dark"] = True
    elif _PALE_SKIN.search(low):
        w["dark"] = False
    return w


def bank_match(tag: dict, wants: dict) -> float:
    """How well one measured face answers a description. Hair color counts most - it is the thing a
    repaint fights hardest - then length, then the chin, then skin. A face that contradicts nothing
    scores 0, so a bank with no index behaves exactly as before."""
    if not tag or not tag.get("src"):
        return 0.0
    score = 0.0
    if "hair" in wants:
        score += 3.0 if bank_hair_color(tag) == wants["hair"] else -2.0
    if "long" in wants:
        long_ = float(tag.get("below") or 0.0) >= 0.02
        score += 2.0 if long_ == wants["long"] else -1.5
    if "beard" in wants:
        has = (tag.get("bz") if tag.get("bz") is not None else 0.0) > 25
        score += 2.0 if has == wants["beard"] else -1.5
    if "dark" in wants:
        skin = tag.get("skin") or [255, 255, 255]
        dark = (sum(skin) / 3.0) < 110
        score += 1.5 if dark == wants["dark"] else -1.0
    return score


def bank_hair_color(tag: dict) -> str:
    """A measured hair color as one of the words bank_wants uses."""
    hair = tag.get("hair") or (0, 0, 0)
    r, g, b = [c / 255.0 for c in hair]
    hue, _, sat = colorsys.rgb_to_hls(r, g, b)
    hue *= 360.0
    if float(tag.get("gray") or 0) > 0.72 and float(tag.get("val") or 0) > 95:
        return "gray"
    if float(tag.get("val") or 0) < 55:
        return "black"
    if 12 <= hue <= 45 and sat > 0.25 and float(tag.get("val") or 0) > 95:
        return "blonde"
    if hue < 22 and sat > 0.30:
        return "red"
    return "brown"


def bank_best(tags: dict, group: str, deck: List[str], wants: dict) -> int:
    """Which card to take off the deck. With nothing asked for, the top one - the deck is shuffled, so
    that is the old blind deal. With something asked for, the best-answering card still in the deck,
    which keeps the no-face-twice-until-all-are-dealt rule intact."""
    if not wants or not tags or not deck:
        return -1
    best_i, best_s = len(deck) - 1, -1e9
    for i in range(len(deck) - 1, -1, -1):
        s_ = bank_match(tags.get(f"{group.replace('_', '/', 1)}/{deck[i]}") or {}, wants)
        if s_ > best_s:
            best_i, best_s = i, s_
            if best_s >= 8.5:                                    # nothing could answer better
                break
    return best_i


def bank_pick(settings: dict, race: str = "", text: str = "") -> Optional[Path]:
    """The next face from the bank for this race: its own folder if there is one, else human (a child only from a
    child folder). Dealt like cards from a shuffled deck, so no face comes back until all have been used.
    None when nothing fits."""
    root = bank_root(settings)
    if not bank_fits(text, race) and not bank_monster(settings, text, race):
        return None
    child = bool(_CHILDISH.search(text.lower())) if text else False
    race_ = re.sub(r"[^a-z\-]", "", str(race or "").lower())
    names = ["child"] if child else [n for n in (race_, "human") if n]
    low = text.lower()
    sex = "female" if re.search(r"\b(female|woman|girl|lady)\b", low) else \
          "male" if re.search(r"\b(male|man|boy)\b", low) else random.choice(("male", "female"))
    skip_ = {str(x).lower() for x in ((settings.get("face_bank") or {}).get("skip") or [])}
    if race_ in skip_ and not (root / race_).is_dir():
        return None
    for nm in dict.fromkeys(names):
        d = root / nm
        if (d / sex).is_dir():                                       # a face of the picture's own gender: the
            d, nm = d / sex, f"{nm}_{sex}"                           # start face's gender is the one painted
        if not d.is_dir():
            continue
        with _DECK_LOCK:
            tags_, nm_ = bank_tags(settings), nm                 # a face that already looks the part
            wants_ = bank_wants(text) if tags_ else {}           # beats one the words have to repaint
            deck_f = root / f"deck_{nm}.json"
            try:
                deck = [str(x) for x in json.loads(deck_f.read_text(encoding="utf-8"))]
            except (OSError, ValueError, TypeError):
                deck = []
            for _ in range(2):
                if not deck:                                         # all dealt (or a new bank): shuffle again
                    deck = [f.name for f in d.iterdir() if f.is_file() and f.suffix.lower() in _FACE_EXT]
                    random.shuffle(deck)
                while deck:
                    name = deck.pop(bank_best(tags_, nm_, deck, wants_))
                    if (d / name).is_file():
                        try:
                            deck_f.write_text(json.dumps(deck), encoding="utf-8")
                        except OSError:
                            pass
                        return d / name
    return None


def edit_prompt(settings: dict, expression: str = "", change: str = "") -> str:
    """The words for an edit of a finished picture: its expression changed (a name from edit_terms'
    expressions, or words), or any change in words, with everything else kept."""
    et = settings.get("edit_terms") or {}
    keep = str(et.get("keep") or "Keep everything else exactly the same.")
    if expression:
        words = str((et.get("expressions") or {}).get(expression) or expression)
        return f"Change the person's facial expression to {words}. {keep}"
    change = change.strip().rstrip(".")
    return f"{change[:1].upper()}{change[1:]}. {keep}"


def bank_bald(text: str) -> bool:
    """Whether the words ask for a bald or shaven head: bank_fill then paints over the photo's hair."""
    return bool(re.search(r"\b(bald|shaven head|hairless head|bare scalp)\b", str(text or "").lower()))


def bank_wide(text: str) -> float:
    """How much wider a bank face is made for the words: a fat man's from a thin man's photo."""
    low = str(text or "").lower()
    return 1.35 if re.search(r"\b(very fat|obese|enormously fat|grossly fat)\b", low) else 1.0   # plump or a
    #                                                                  double chin is left to the words: covering the
    #                                                                  photo's cheeks covers who it is (halflings all
    #                                                                  came out one face)


def bank_bare(text: str) -> bool:
    """Whether the words ask for a bare chest or bare shoulders: bank_fill then paints skin below the chin."""
    return bool(re.search(r"\b(bare-chested|shirtless|no shirt|bare chest|shoulders bare|bare shoulders)\b",
                          str(text or "").lower()))


def bank_nose(text: str) -> float:
    """How much bigger a bank face's nose is made for the words: a gnome's long, pointed or hooked one."""
    low = str(text or "").lower()
    if not re.search(r"\bgnomes?\b", low):                           # a gnome's only: a human's "long, thin nose"
        return 1.0                                                   # from the face words is the photo's to keep
    return 1.5 if re.search(r"\b(very large|very long|long|hooked|crooked|pointed)\b[^,]{0,15}\bnose\b",
                            low) else 1.0


def bank_ears(text: str) -> bool:
    """Whether the words ask for big pointed ears (a gnome's): bank_fill then paints them on."""
    if not re.search(r"\bgnomes?\b", str(text or "").lower()):       # a gnome's only: an elf's or a drow's come
        return False                                                 # out of the words well enough
    return bool(re.search(r"\b(big|large|long)\b[^,]{0,10}\bears\b[^,]{0,20}\b(point|points|pointed)\b|"
                          r"\b(big|large|long)\b[^,]{0,25}\bpointed ears\b", str(text or "").lower()))


def bank_beard(text: str) -> bool:
    """Whether the words ask for a long beard (a dwarf's, a wizard's): bank_fill then paints over the photo's
    chin and neck, which would otherwise keep a short one."""
    return bool(re.search(r"\b(long|very long|braided|forked|chest|waist)\b[^,]*\bbeard\b|\bbeard\b[^,]*\b(chest|waist)\b",
                          str(text or "").lower()))


def bank_body(settings: dict, face: str = "", text: str = "") -> Optional[bytes]:
    """A painted head-and-shoulders picture from faces/_bodies for bank_fill, of the face's gender when the
    face's path says it (male_*.png, female_*.png), any of them otherwise; None when there are none. A broad
    race (face_bank.broad: dwarves) takes the broader men's shoulders whatever its gender - a dwarf woman on a
    bodice came out narrow, not stout."""
    if not (settings.get("face_bank") or {}).get("body", True):
        return None                                              # no body at all: shoulders of plain noise, and
    d = bank_root(settings) / "_bodies"                          # whatever the words say to wear
    parts = {x.lower() for x in Path(face).parts}
    sex = "female" if "female" in parts else "male" if "male" in parts else ""
    low_ = str(text or "").lower()
    if sex == "female" and any(re.search(rf"\b{re.escape(str(b_))}\b", low_)
                               for b_ in ((settings.get("face_bank") or {}).get("broad") or [])):
        sex = "male"
    only = [str(x).lower() for x in ((settings.get("face_bank") or {}).get("bodies") or []) if not str(x).startswith("_")]
    try:
        got = [f for f in d.iterdir() if f.suffix.lower() in _FACE_EXT and (not sex or f.stem.startswith(sex + "_"))]
        if only:                                                 # face_bank.bodies: which of them to use. Five
            kept = [f for f in got if f.stem.lower() in only]    # of the eight wear a laced front, and the
            got = kept or got                                    # painting puts it on whoever starts from one
        if not got:
            return None
        raw = random.choice(got).read_bytes()
    except OSError:
        return None
    fb_ = settings.get("face_bank") or {}
    if sex == "female":
        raw = _wider(raw, float(fb_.get("body_wide", 1.0)), float(fb_.get("body_from", 0.45)))
    return _softer(raw, float(fb_.get("body_soft", 0.02)))


def _softer(data: bytes, by: float) -> bytes:
    """A body picture with its detail taken off, keeping its light and dark.

    The body is there for the shape of a pair of shoulders and the way the light falls on folds - not for the
    garment itself, which the words are meant to decide. Five of the eight pictures wear a laced front, and
    once the face was painted smaller there was enough of the body showing for that lacing to come through
    every portrait: the same stitched placket down the middle of a priest, a farmhand and an orc alike. Blurred
    by about a fiftieth of the width, the lacing and the quilting go and the folds stay."""
    if by <= 0:
        return data
    try:
        import io as _io
        from PIL import Image, ImageFilter
        im = Image.open(_io.BytesIO(data)).convert("RGB")
        im = im.filter(ImageFilter.GaussianBlur(max(1.0, im.size[0] * by)))
        keep = _io.BytesIO()
        im.save(keep, "PNG")
        return keep.getvalue()
    except Exception:  # noqa: BLE001 - the sharp body is better than none
        return data


def _wider(data: bytes, by: float, start: float = 0.45) -> bytes:
    """A body picture broadened below the chin, so the shoulders under the face carry the head.

    The women's bodies are painted on a narrow bodice, which left a head too big for what it sat on. Stretching
    the whole picture sideways does not mend that: it widens the face by the same amount, so the head and the
    shoulders stay in the same proportion and only the face grows fat. So the stretch starts below the head
    (start: how far down the picture that is) and grows toward the foot of the frame, where the shoulders are.
    The head is left exactly as it was."""
    if by <= 1.0:
        return data
    try:
        import io as _io
        from PIL import Image
        im = Image.open(_io.BytesIO(data)).convert("RGB")
        w, h = im.size
        out = im.copy()
        y0 = int(h * min(0.9, max(0.0, start)))
        for y in range(y0, h):
            t = ((y - y0) / max(1, h - y0)) ** 0.6                    # a wedge: widest at the shoulders
            f = 1.0 + (by - 1.0) * t
            if f <= 1.002:
                continue
            row = im.crop((0, y, w, y + 1)).resize((max(w + 2, int(w * f)), 1), Image.LANCZOS)
            off = (row.size[0] - w) // 2
            out.paste(row.crop((off, 0, off + w, 1)), (0, y))
        keep = _io.BytesIO()
        out.save(keep, "PNG")
        return keep.getvalue()
    except Exception:  # noqa: BLE001 - the plain body is better than none
        return data


def bank_faceonly(settings: dict) -> bool:
    """Whether a start picture is the bank's face alone on a plain ground: face_bank.face_only."""
    return bool((settings.get("face_bank") or {}).get("face_only", True))


def bank_spread(settings: dict) -> float:
    """How wide the shoulder shape under a bank face is, in frame widths: face_bank.shoulders."""
    try:
        return max(1.0, min(6.0, float((settings.get("face_bank") or {}).get("shoulders", 2.0))))
    except (TypeError, ValueError):
        return 2.0


def bank_swap(data: bytes, body: bytes, scale: float = 1.0) -> bytes:
    """A bank face's head set straight onto a finished picture, and nothing else touched.

    For restyling a portrait into a new man. bank_fill is the wrong tool there: it is built for a bank photo with
    nothing around it, so it shrinks the face and paints its own shoulders and backdrop over everything outside,
    reading the picture underneath only as light and dark. Over a finished portrait that gave a head at two
    thirds size with the old jaw and beard surviving below it as folds, which the painting finished as a second
    chin under the neck. Here the head goes over the head, at the head's own size, on a soft oval: the hood, the
    shoulders, the clothes, the light and the background all stay as they were painted."""
    try:
        import io
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        im = Image.open(io.BytesIO(body)).convert("RGB")
        face = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001 - no Pillow, a picture it cannot read
        return body
    w, h = im.size
    if face.size != (w, h):                                          # the bank's geometry is in fractions of the
        face = face.resize((w, h), Image.LANCZOS)                     # frame, so a resize keeps the eyes in place
    s_ = w * max(0.6, min(1.3, float(scale or 1.0)))
    cx, eye_y = w / 2.0, 0.335 * h                                   # where the bank puts the eyes
    head = Image.new("L", (w, h), 0)
    #   A shade wider and lower than the face_only oval: it has to cover the head already in the picture, beard
    #   and jaw included, or what is left of the old one reads as a chin below the new one
    ImageDraw.Draw(head).ellipse((cx - 0.46 * s_, eye_y - 0.68 * s_, cx + 0.46 * s_, eye_y + 0.58 * s_), fill=255)
    head = head.filter(ImageFilter.GaussianBlur(max(6, int(0.10 * s_))))
    top = int(0.06 * h)                                              # the oval's crown runs past the top of the
    if top > 1:                                                      # frame, and the photo's own dark edge came
        ramp = Image.linear_gradient("L").resize((w, top), Image.BILINEAR)   # in above the hair as a black band.
        band = Image.new("L", (w, h), 255)                           # Fade the top of it out: whatever is at the
        band.paste(ramp, (0, 0))                                     # very edge stays the picture's own
        head = ImageChops.multiply(head, band)
    out = Image.composite(face, im, head)
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def bank_fill(data: bytes, body: Optional[bytes] = None, scale: float = 1.0, beard: bool = False,
              bald: bool = False, wide: float = 1.0, bare: bool = False, nose: float = 1.0,
              ears: bool = False, blur: float = 0.0, chin: bool = False, spread: float = 2.0,
              face_only: bool = False) -> bytes:
    """A bank face with the blurred padding around it painted over. The faces were cut from photos that end at
    the chin, so the bottom of each and often its sides are a smooth blur - and a picture started from a blur
    keeps it: the bottom half washed out, or the face in a soft circle. The blur (smooth areas reaching the
    edge) gets a dark shoulders-and-neck shape in the collar's color and brush-sized light and dark over a
    blurred copy of the picture, which the painting turns into clothes and background. With body (a painted
    head-and-shoulders picture, faces/_bodies), its light and dark - folds, straps, a hood's edge - go over
    that shape instead: real painted shapes come back as clothes, where a soft fill came back as blur and a
    made-up texture as blocks."""
    try:
        import io
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        im = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001
        return data
    w, h = im.size
    if chin:                                                         # a child: a bigger head on a smaller body, and
        scale = max(scale, 0.9)                                      # a boy's plain tunic folds - a woman's bodice
        body = None                                                  # painting gave girls a grown woman's figure
        try:
            bd_ = sorted((Path(__file__).resolve().parent.parent / "faces" / "_bodies").glob("male_*.png"))
            if bd_:
                body = random.choice(bd_).read_bytes()
        except OSError:
            body = None
    eye_y = 0.335 * h                                                # where the bank puts the eyes
    s_ = w * scale
    if face_only:                                                    # only the face from the bank: the head cut
        #                                                              out on a soft oval and set on a plain
        #                                                              painterly ground. Nothing of the photo's
        #                                                              own background, no blurred tail, no
        #                                                              painted body - every one of those had to
        #                                                              be painted over, and what the painting
        #                                                              did with them instead was the trouble
        cx = w / 2
        head_ = Image.new("L", (w, h), 0)
        ImageDraw.Draw(head_).ellipse((cx - 0.44 * s_, eye_y - 0.62 * s_, cx + 0.44 * s_, eye_y + 0.50 * s_), fill=255)
        head_ = head_.filter(ImageFilter.GaussianBlur(max(4, int(0.08 * s_))))
        ground = Image.new("RGB", (w, h), (104, 99, 94))             # a neutral ground: the Background words
        try:                                                         # say what color it should become
            from PIL import ImageOps
            bds_ = sorted((Path(__file__).resolve().parent.parent / "faces" / "_backdrops").glob("*.png"))
            if bds_:
                bl_ = ImageOps.autocontrast(Image.open(random.choice(bds_)).convert("L").resize((w, h), Image.LANCZOS))
                bl_ = Image.blend(Image.new("L", (w, h), 128), bl_, 0.5)
                ground = ImageChops.add(ground, Image.merge("RGB", (bl_, bl_, bl_)), 1.0, -128)
        except Exception:  # noqa: BLE001 - the plain ground
            pass
        filled = ground
        m = ImageChops.invert(head_).resize((max(3, w // 8), max(3, h // 8)), Image.BOX)
        yb = int(eye_y + 0.50 * s_)                                  # the chin, for the beard below it
        hair = im.crop((int(0.42 * w), max(0, int(eye_y - 0.42 * s_)), int(0.58 * w),
                        max(1, int(eye_y - 0.35 * s_)))).resize((1, 1), Image.BOX).getpixel((0, 0))
    else:
        sw, sh = max(3, w // 8), max(3, h // 8)
        sm = im.convert("L").filter(ImageFilter.FIND_EDGES).resize((sw, sh), Image.BOX).point(lambda v: 255 if v < 2 else 0)
        sm = sm.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
        for box in ((0, 0, sw, 1), (0, sh - 1, sw, sh), (0, 0, 1, sh), (sw - 1, 0, sw, sh)):
            sm.paste(255, box)                                           # the edge filter's own border is not detail
        px = sm.load()
        m = Image.new("L", (sw, sh), 0)
        mp = m.load()
        todo = [(x, y) for x in range(1, sw - 1) for y in (1, sh - 2)] + [(x, y) for y in range(1, sh - 1) for x in (1, sw - 2)]
        while todo:                                                      # smooth blocks joined to the edge
            x, y = todo.pop()
            if not (0 <= x < sw and 0 <= y < sh) or mp[x, y] or not px[x, y]:
                continue
            mp[x, y] = 255
            todo += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
        if not any(m.getextrema()) and scale >= 1.0:
            return data
        if 0.5 < scale < 1.0:                                            # the face smaller, its eyes where they were:
            at = ((w - round(w * scale)) // 2, round(0.335 * h * (1 - scale)))   # the bank's faces are a little
            size = (round(w * scale), round(h * scale))                  # bigger than a painted head and shoulders
            canvas = im.filter(ImageFilter.GaussianBlur(40))
            canvas.paste(im.resize(size, Image.LANCZOS), at)
            im = canvas
            mm = Image.new("L", (w, h), 255)                             # the blur found before shrinking, shrunk with
            inner = m.resize((w, h), Image.NEAREST).resize(size, Image.NEAREST)        # it: everything around is fill,
            ImageDraw.Draw(inner).rectangle((0, 0, size[0] - 1, size[1] - 1), outline=255, width=max(8, w // 24))
            mm.paste(inner, at)                                          # and its own edge too: no box around the head
            m = mm.resize((sw, sh), Image.BOX).point(lambda v: 255 if v > 127 else 0)
            mp = m.load()
        yb = next((y for y in range(sh - 1, -1, -1) if sum(1 for x in range(sw) if not mp[x, y]) > sw * 0.25), sh - 1) * 8
        eye_y = 0.335 * h                                                # where the bank puts the eyes
        hair = im.crop((int(0.42 * w), max(0, int(eye_y - 0.42 * w * scale)), int(0.58 * w),
                        max(1, int(eye_y - 0.35 * w * scale)))).resize((1, 1), Image.BOX).getpixel((0, 0))   # the crown
        if beard or bare or chin:                                        # a long beard: the photo's chin and neck go
            ym = int(eye_y + (0.2 if beard else 0.32 if chin else 0.34) * w * scale)   # too, from the mouth down, or the painting
            #                                                              (chin: a child's photo - its bright T-shirt
            #                                                              came back as a pale band under the chin)
            #                                                              (a bare chest: from under the chin, or the
            #                                                              photo's collar stays)
            m.paste(255, (0, ym // 8, sw, sh))                           # keeps a short one
            mp = m.load()
            yb = min(yb, ym + 40)
        m = m.filter(ImageFilter.MaxFilter(5))                           # over the photo's hard edge, not up to it
        mp = m.load()
        base = im.filter(ImageFilter.GaussianBlur(30))
        back = (im.crop((0, 0, w, int(eye_y))).resize((w, h), Image.BILINEAR) if chin else im).filter(
            ImageFilter.GaussianBlur(80 if chin else 70))                # the background: a child's from above its
        #                                                                  shoulders only - its photo's pale shirt
        #                                                                  smeared beside the narrow shoulders
        try:                                                             # with a painted backdrop's light and brush
            from PIL import ImageOps                                     # strokes on it: a plain blur is painted back
            bds_ = sorted((Path(__file__).resolve().parent.parent / "faces" / "_backdrops").glob("*.png"))   # as haze
            if bds_:
                bl_ = ImageOps.autocontrast(Image.open(random.choice(bds_)).convert("L").resize((w, h), Image.LANCZOS))
                bl_ = Image.blend(Image.new("L", (w, h), 128), bl_, 0.55)
                back = ImageChops.add(back, Image.merge("RGB", (bl_, bl_, bl_)), 1.0, -128)
        except Exception:  # noqa: BLE001 - no backdrops: the plain blur
            pass
        #                                                                  a photo's pale shirt blurred in came back as
        #                                                                  a washed-out smear beside the shoulders
        sc = im.crop((w // 3, max(0, yb - 40), 2 * w // 3, max(1, yb - 5))).resize((1, 1), Image.BOX).getpixel((0, 0))
        sc = tuple(int(v * 0.75) for v in sc)                            # the collar's color, darker - but not so
        if sum(sc) / 3 < 70:                                             # dark that the whole lower half of the
            lift = 70 / max(1.0, sum(sc) / 3)                            # picture is one near-black field with
            sc = tuple(min(255, int(v * lift)) for v in sc)              # nothing in it for the painting to take
        #                                                                  hold of. Photographed collars run from
        #                                                                  39 to 108 of 255 before this, and the
        #                                                                  body's own shading darkens it again
        if bare:                                                         # a bare chest: skin, from the chin down
            sc = im.crop((int(0.46 * w), int(eye_y + 0.06 * w * scale), int(0.54 * w), int(eye_y + 0.13 * w * scale))
                         ).resize((1, 1), Image.BOX).getpixel((0, 0))
            body = None
        d = ImageDraw.Draw(base)
        sp_ = 1.0 if chin else max(1.0, float(spread or 1.0))           # how wide the shoulder shape is, in frames.
        sx0, sx1 = (1.0 - sp_) / 2, (1.0 + sp_) / 2                     # It was 1.1 wide and 1.2 frames tall - taller
        #                                                                 than wide, so what stood above the chin was
        #                                                                 a steep dome, and on top of the neck stub a
        #                                                                 mushroom. The model painted the mushroom:
        #                                                                 a dark rounded mass in front of the chest,
        #                                                                 like the back of somebody's head. Wider than
        #                                                                 the frame, the same ellipse crosses it as a
        #                                                                 shallow slope - a pair of shoulders
        ell = (int(sx0 * w), yb - 10, int(sx1 * w), yb + int(1.2 * h))
        d.ellipse(ell, fill=sc)
        d.rectangle((int(0.35 * w), yb - 60, int(0.65 * w), yb + 20), fill=sc)
        base = base.filter(ImageFilter.GaussianBlur(12))
        shape = Image.new("L", (w, h), 0)                                # where the shoulders go: the body picture's
        ds = ImageDraw.Draw(shape)                                       # folds there only - its arches and walls
        ds.ellipse(ell, fill=255)                                        # behind would come
        ds.rectangle((int(0.35 * w), yb - 60, int(0.65 * w), yb + 20), fill=255)          # back as a background
        shape = shape.filter(ImageFilter.GaussianBlur(16))
        filled = None
        if body:
            try:
                from PIL import ImageOps
                lum = ImageOps.autocontrast(Image.open(io.BytesIO(body)).convert("L").resize((w, h), Image.LANCZOS))
                lum = lum.point(lambda v: min(255, int(v * 1.6)))
                lum = Image.blend(lum, Image.new("L", (w, h), 230), 0.35)   # folds, not a whole outfit to copy
                filled = Image.composite(ImageChops.multiply(base, Image.merge("RGB", (lum, lum, lum))), back, shape)
            except Exception:  # noqa: BLE001
                filled = None
        if filled is None:
            lum = Image.effect_noise((w // 40 + 2, h // 40 + 2), 40).resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(14))
            nz = Image.blend(Image.new("RGB", (w, h), (128, 128, 128)), Image.merge("RGB", (lum, lum, lum)), 0.6)
            filled = Image.composite(ImageChops.add(base, nz, 1.0, -128), back, shape)
        if beard:                                                        # a beard down the chest, in the hair's color,
            bw, by = int(0.3 * w * scale), int(eye_y + 0.16 * w * scale)  # combed in long strands
            bm = Image.new("L", (w, h), 0)
            ImageDraw.Draw(bm).ellipse((w // 2 - bw, by, w // 2 + bw, by + int(0.45 * h)), fill=255)
            bm = bm.filter(ImageFilter.GaussianBlur(14))
            strands = Image.effect_noise((w // 5 + 1, h // 60 + 1), 22).resize((w, h), Image.BICUBIC)
            col = Image.new("RGB", (w, h), tuple(int(v * 0.75) for v in hair))
            col = ImageChops.add(col, Image.merge("RGB", (strands, strands, strands)), 1.0, -128)
            filled = Image.composite(col, filled, bm)
    mask = m.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(24))
    out = Image.composite(filled, im, mask)
    s_ = w * scale
    skin_ = im.crop((int(0.46 * w), int(eye_y + 0.06 * s_), int(0.54 * w), int(eye_y + 0.13 * s_))
                    ).resize((1, 1), Image.BOX).getpixel((0, 0))
    if wide > 1.0:                                                   # a fat face: full cheeks, jowls and a double
        fw = 0.27 * s_ * wide                                        # chin in the skin's color round the photo's
        fat = Image.new("L", (w, h), 0)                              # own eyes, nose and mouth
        ImageDraw.Draw(fat).ellipse((int(w / 2 - fw), int(eye_y - 0.02 * s_), int(w / 2 + fw), int(eye_y + 0.52 * s_)), fill=110)
        keep = Image.new("L", (w, h), 0)
        ImageDraw.Draw(keep).ellipse((int(w / 2 - 0.25 * s_), int(eye_y - 0.16 * s_), int(w / 2 + 0.25 * s_), int(eye_y + 0.36 * s_)), fill=255)
        fat = ImageChops.subtract(fat.filter(ImageFilter.GaussianBlur(12)), keep.filter(ImageFilter.GaussianBlur(16)))
        jowl = Image.new("RGB", (w, h), skin_)
        sh_ = Image.radial_gradient("L").resize((int(2 * fw), int(0.7 * s_)))
        lay = Image.new("L", (w, h), 0)
        lay.paste(sh_, (int(w / 2 - fw), int(eye_y - 0.05 * s_)))
        jowl = ImageChops.subtract(jowl, Image.merge("RGB", (lay, lay, lay)).point(lambda v: v // 5))
        out = Image.composite(jowl, out, fat)
    if nose > 1.0:                                                   # a gnome's long nose: the photo's own, made
        nb = (int(w / 2 - 0.09 * s_), int(eye_y + 0.02 * s_), int(w / 2 + 0.09 * s_), int(eye_y + 0.25 * s_))
        part = out.crop(nb)                                          # bigger, hung from the same bridge
        pw, ph = int(part.width * (1 + (nose - 1) * 0.6)), int(part.height * nose)
        part = part.resize((pw, ph), Image.LANCZOS)
        pm = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(pm).ellipse((0, 0, pw - 1, ph - 1), fill=255)
        out.paste(part, (w // 2 - pw // 2, nb[1]), pm.filter(ImageFilter.GaussianBlur(max(3, pw // 10))))
    if ears:                                                         # big ears tapering to points, out and up
        em = Image.new("L", (w, h), 0)
        de = ImageDraw.Draw(em)
        for sx in (-1, 1):
            x0 = w / 2 + sx * 0.27 * s_
            de.polygon([(x0, eye_y - 0.04 * s_), (x0 + sx * 0.06 * s_, eye_y + 0.18 * s_),
                        (x0 + sx * 0.2 * s_, eye_y - 0.24 * s_)], fill=255)
        em = em.filter(ImageFilter.GaussianBlur(5))
        earc = Image.new("RGB", (w, h), tuple(int(v * 0.9) for v in skin_))
        out = Image.composite(earc, out, em)
    if bald:                                                         # the photo's hair painted over with a bare
        skin = skin_                                                 # scalp in its own skin color, or the hair wins
        hw = 0.29 * s_ * min(wide, 1.15)
        dome = Image.new("L", (w, h), 0)
        ImageDraw.Draw(dome).ellipse((int(w / 2 - hw), int(eye_y - 0.43 * s_), int(w / 2 + hw), int(eye_y + 0.05 * s_)), fill=255)
        dome = ImageChops.multiply(dome, Image.linear_gradient("L").resize((w, h)).point(   # down to the brow
            lambda v, top=int(255 * (eye_y - 0.1 * s_) / h): 255 if v < top else max(0, 255 - (v - top) * 12)))
        dome = dome.filter(ImageFilter.GaussianBlur(10))
        shade = Image.radial_gradient("L").resize((int(2 * hw), int(0.6 * s_)))    # light on top, darker round
        scalp = Image.new("RGB", (w, h), skin)
        sh_full = Image.new("L", (w, h), 128)
        sh_full.paste(shade, (int(w / 2 - hw), int(eye_y - 0.46 * s_)))
        scalp = ImageChops.subtract(scalp, Image.merge("RGB", (sh_full, sh_full, sh_full)).point(lambda v: v // 4), 1, 16)
        hair_ = ImageChops.difference(out, Image.new("RGB", (w, h), skin)).convert("L").point(   # only where there
            lambda v: 255 if v > 38 else 0).filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(8))   # is
        dome = ImageChops.multiply(dome, hair_)                      # hair: a head already bald keeps its own scalp
        #                                                              (painted over, it came back a blurred patch)
        fh_ = out.crop((int(w / 2 - 0.1 * s_), int(eye_y - 0.2 * s_), int(w / 2 + 0.1 * s_), int(eye_y - 0.08 * s_)))
        tex_ = fh_.convert("L").resize((max(1, fh_.width // 2), max(1, fh_.height // 2))).resize(   # the forehead's own
            (w, h), Image.BICUBIC)                                   # skin texture on it, not a flat patch
        tex_ = Image.blend(Image.new("L", (w, h), 128), tex_.point(lambda v, m=int(sum(fh_.convert("L").getdata()) /
                                                                              max(1, fh_.width * fh_.height)): 128 + (v - m)), 0.8)
        scalp = ImageChops.add(scalp, Image.merge("RGB", (tex_, tex_, tex_)), 1.0, -128)
        out = Image.composite(scalp, out, dome)
    if blur > 0:                                                     # a monster's: the face's shape and light,
        out = out.filter(ImageFilter.GaussianBlur(blur))             # not a person's features, and a sallow,
        olive_ = ImageChops.multiply(out, Image.new("RGB", (w, h), (150, 150, 95))).point(lambda v: min(255, int(v * 1.5)))
        out = Image.blend(out, olive_, 0.6)                          # coarser cast: the second pass takes it further
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def bank_hulk(data: bytes, text: str = "", rnd: Optional[random.Random] = None) -> bytes:
    """A start picture for a hulking brute (an ogre): the bank face small and high, a huge body below it in the
    face's skin color - wider or narrower, a bigger or smaller belly, a vest, robes or nothing as the words
    say - so the painting comes out a small head sunk between massive shoulders, every one built a little
    differently and with a face of its own."""
    try:
        import io
        from PIL import Image, ImageDraw, ImageFilter
        face = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001
        return data
    rnd = rnd or random.Random()
    low = str(text or "").lower()
    w, h = face.size
    skin = face.crop((int(.46 * w), int(.36 * h), int(.54 * w), int(.42 * h))).resize((1, 1), Image.BOX).getpixel((0, 0))
    c = face.filter(ImageFilter.GaussianBlur(80))
    dr = ImageDraw.Draw(c)
    wide = rnd.uniform(0.25, 0.45)                                   # how far past the frame the shoulders go
    top = rnd.uniform(0.17, 0.24)                                    # how high they hunch
    dr.ellipse((int(-wide * w), int(top * h), int((1 + wide) * w), int(1.5 * h)), fill=tuple(int(v * 0.85) for v in skin))
    belly = rnd.uniform(0.0, 0.12)
    dr.ellipse((int((0.05 - belly) * w), int(0.6 * h), int((0.95 + belly) * w), int(1.25 * h)),
               fill=tuple(int(v * 0.92) for v in skin))
    if "robe" in low:                                                # an ogre mage's robes, pale, over it all
        x0 = rnd.uniform(0.08, 0.2)
        dr.rectangle((int(x0 * w), int((top + 0.12) * h), int((1 - x0) * w), h), fill=(150, 140, 130))
    elif "bare chest" not in low or "vest" in low:                   # a vest down the front
        x0 = rnd.uniform(0.18, 0.26)
        dr.rectangle((int(x0 * w), int(rnd.uniform(0.5, 0.58) * h), int((1 - x0) * w), h), fill=(70, 48, 32))
    c = c.filter(ImageFilter.GaussianBlur(14))
    sc = rnd.uniform(0.38, 0.46)                                     # the head: small, high, its own
    small = face.resize((int(w * sc), int(h * sc)), Image.LANCZOS)
    m = Image.new("L", small.size, 0)
    ImageDraw.Draw(m).ellipse((int(.2 * small.width), int(.05 * small.height), int(.8 * small.width), int(.62 * small.height)), fill=255)
    at = ((w - small.width) // 2 + int(rnd.uniform(-0.03, 0.03) * w), int((top + 0.02) * h - 0.335 * h * sc))
    c.paste(small.filter(ImageFilter.GaussianBlur(5)), at, m.filter(ImageFilter.GaussianBlur(8)))
    buf = io.BytesIO()
    c.save(buf, "PNG")
    return buf.getvalue()


def fit_init(data: bytes, width: int, height: int) -> bytes:
    """A start picture made the size being painted (cut to the same shape, not stretched), as PNG. A portrait
    from the game is far smaller and a little narrower; the bank's faces are already the right size."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001 - no PIL, or not a picture: send it as it is
        return data
    if im.size == (width, height):
        return data
    k = max(width / im.width, height / im.height)
    im = im.resize((max(width, round(im.width * k)), max(height, round(im.height * k))), Image.LANCZOS)
    x, y = (im.width - width) // 2, (im.height - height) // 4
    im = im.crop((x, y, x + width, y + height))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


VRAM_CHOICES = ("Normal", "Low", "Very low", "No graphics card")
#   What the list says. Nobody knows whether their card is "Low"; everybody knows how many gigabytes it has,
#   since that is what the shop and the card's own box say. The settings file keeps the names above.
VRAM_LABELS = {"Normal": "16 GB or more", "Low": "8-12 GB card", "Very low": "6 GB card",
               "No graphics card": "No graphics card"}


def vram_label(choice: str) -> str:
    """What to show for a stored Video memory choice."""
    return VRAM_LABELS.get(str(choice or "Normal"), str(choice or "Normal"))


def vram_choice(label: str) -> str:
    """The stored Video memory choice behind a shown label."""
    for k, v in VRAM_LABELS.items():
        if v == label:
            return k
    return str(label or "Normal")


def vram_args(choice: str, start: str = "") -> str:
    """The engine switch for Setup's Video memory choice: Forge Neo's and the older Forge's names differ.
    Normal: none - Forge loads a model in parts by itself when it does not fit."""
    neo = "neo" in str(start or "").lower()
    return {"Low": "--lowvram" if neo else "--always-low-vram",
            "Very low": "--novram" if neo else "--always-no-vram",
            "No graphics card": ("--cpu" if neo else "--always-cpu") + " --skip-torch-cuda-test"   # or it stops at
            }.get(str(choice or ""), "")                                                          # launch, no CUDA


class Engine:
    """An image generator behind the Automatic1111 / Forge web API. Started on demand, stopped at exit."""

    def __init__(self, settings: dict, log: Callable[[str], None] = lambda s: None) -> None:
        self.s = settings
        self.e = settings.get("engine", {})
        self.url = str(self.e.get("url", "http://127.0.0.1:7861")).rstrip("/")
        self.log = log
        # progress(fraction or None, text): fraction 0..1 of the whole job, None while it cannot be measured
        self.progress: Callable[[Optional[float], str], None] = lambda frac, text: None
        self.proc: Optional[subprocess.Popen] = None
        self.canceled = threading.Event()                           # set by cancel(): stop after the current picture
        self.keep = False                                            # True: leave the engine running when the program exits
        atexit.register(lambda: None if self.keep else self.stop())

    def _call(self, path: str, payload: Optional[dict] = None, timeout: float = 10) -> dict:
        req = urllib.request.Request(self.url + path, data=json.dumps(payload).encode("utf-8") if payload is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
        return json.loads(body) if body else {}

    def alive(self) -> bool:
        try:
            self._call("/sdapi/v1/samplers", timeout=4)
            return True
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def survey(self) -> dict:
        """What the generator at this address says about itself: its models, samplers, schedulers and the
        model it is painting with now.

        For plugging in a generator of your own. Typing a checkpoint name by hand means typing it exactly as
        that generator lists it, and finding out it was wrong at the end of a picture; asking it is better than
        guessing. Each answer is taken on its own, since an older or smaller one may not offer all of them."""
        out: dict = {"models": [], "samplers": [], "schedulers": [], "model": "", "errors": []}

        def names(path: str, keys: Tuple[str, ...]) -> List[str]:
            got = self._call(path, timeout=8)
            if not isinstance(got, list):
                return []
            found = []
            for x in got:
                if isinstance(x, dict):
                    found += [str(x[k]) for k in keys if x.get(k)][:1]
                elif x:
                    found.append(str(x))
            return found
        for key, path, keys in (("samplers", "/sdapi/v1/samplers", ("name",)),
                                ("schedulers", "/sdapi/v1/schedulers", ("label", "name")),
                                ("models", "/sdapi/v1/sd-models", ("title", "model_name"))):
            try:
                out[key] = names(path, keys)
            except Exception as e:  # noqa: BLE001 - one it does not offer must not sink the rest
                out["errors"].append(f"{key}: {e.__class__.__name__}")
        try:
            opts = self._call("/sdapi/v1/options", timeout=8)
            out["model"] = str((opts or {}).get("sd_model_checkpoint") or "") if isinstance(opts, dict) else ""
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"options: {e.__class__.__name__}")
        return out

    def start(self) -> None:
        """Make sure the engine answers; start our own copy if allowed."""
        if self.alive():
            return
        cmd = str(self.e.get("start") or "").strip()
        if not self.e.get("autostart", True) or not cmd:
            raise GeneratorError(f"Nothing is answering at {self.url}. No image generator comes with Portrait Scout: "
                                 "start your own with its API on, or put its address in engine.url in "
                                 "generator/settings.json (engine.autostart and engine.start can start it for you).")
        root = HERE.parent
        port = self.url.rsplit(":", 1)[-1].split("/")[0]
        cmd = cmd.replace("{port}", port)
        first = cmd.split()[0]
        if not (root / first).exists() and not Path(first).exists():
            raise GeneratorError(f"The engine start command was not found: {first}")
        if "start_engine.bat" in cmd and not (root / "engine" / "webui").is_dir():
            raise GeneratorError("No image engine is installed. Portrait Scout does not come with one, nor with any "
                                 "models: they are many gigabytes and separately licensed. Put a copy of Forge in the "
                                 "'engine' folder (generator/README.md says how, and which two model files to add), or "
                                 "point engine.url in generator/settings.json at a generator you already run.")
        edir = root / ("engine-neo" if "neo" in cmd.lower() else "engine")
        mark = edir / ".portrait_scout_started"                      # a first start installs Forge's packages
        first_start = edir.is_dir() and not mark.exists()
        self.log("Starting the image engine for the first time: Forge installs its packages and sets itself up. "
                 "Please wait - this takes a while, once; later starts are quick..." if first_start else
                 "Starting the image engine (loading the model can take a minute or two)...")
        show = bool(self.e.get("show_window"))                       # a window of its own, to watch it work
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | (0 if show else
                                                                          getattr(subprocess, "CREATE_NO_WINDOW", 0))
        logf = None if show else open(root / "generator" / "engine.log", "w", encoding="utf-8", errors="replace")
        try:
            env = dict(os.environ)                                   # Setup's Video memory choice, as the
            vram_ = vram_args(str(self.e.get("vram") or ""), cmd)    # engine's own switch for it
            if vram_:
                env["PS_ENGINE_ARGS"] = (env.get("PS_ENGINE_ARGS", "") + " " + vram_).strip()
            self.proc = subprocess.Popen(cmd, cwd=str(root), shell=True, stdout=logf, env=env,
                                         stderr=subprocess.STDOUT if logf else None,
                                         stdin=subprocess.DEVNULL, creationflags=flags,
                                         start_new_session=(os.name != "nt"))
        except OSError as e:
            raise GeneratorError(f"The engine could not be started: {e}") from e
        began = time.time()
        deadline = began + max(float(self.e.get("start_timeout_seconds", 600)), 3600 if first_start else 0)
        while time.time() < deadline:
            if self.alive():
                self.log("Image engine is ready.")
                if first_start:
                    try:
                        mark.write_text("Portrait Scout started this engine once; later starts are quick.\n",
                                        encoding="utf-8")
                    except OSError:
                        pass
                return
            if self.proc.poll() is not None:
                raise GeneratorError("The image engine stopped while starting. See generator/engine.log for why.")
            last = ""
            try:                                                     # what the engine is printing right now
                tail = (root / "generator" / "engine.log").read_text(encoding="utf-8", errors="replace")[-600:]
                last = next((x.strip() for x in reversed(tail.splitlines()) if x.strip()), "")[:90]
            except OSError:
                pass
            took = int(time.time() - began)
            self.progress(None, (f"First start, setting up - please wait... {took // 60}:{took % 60:02d}"
                                 if first_start else f"Starting the image engine... {took} s")
                          + (f"   [{last}]" if last else ""))
            time.sleep(2)
        raise GeneratorError("The image engine did not answer in time. See generator/engine.log.")

    def stop(self, force: bool = False) -> None:
        """Stop the engine if this program started it. force: also one left running by an earlier session
        (asks it to quit over its API; works for engines started with --api-server-stop, as start_engine.bat does)."""
        p, self.proc = self.proc, None
        if p is None or p.poll() is not None:
            if force and self.alive():
                try:
                    self._call("/sdapi/v1/server-kill", {}, timeout=5)
                except urllib.error.HTTPError as e:
                    raise GeneratorError("This engine was not started by Portrait Scout's start_engine.bat (or by an older "
                                         "version of it), so it cannot be stopped from here. Close it yourself this once: "
                                         "end the python.exe that is using the graphics card in Task Manager.") from e
                except (urllib.error.URLError, OSError, ValueError):
                    pass                                             # it quits without answering
                for _ in range(10):
                    if not self.alive():
                        break
                    time.sleep(1)
            return
        try:
            if os.name == "nt":                                      # the .bat starts python: end the whole tree
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                import signal
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except OSError:
            pass

    def cancel(self) -> None:
        """Stop generating without stopping the engine: tell it to drop the picture it is painting, and make the
        loop stop before the next one. Whatever is already finished is kept."""
        self.canceled.set()
        for path in ("/sdapi/v1/interrupt", "/sdapi/v1/skip"):       # Forge drops the picture in hand
            try:
                self._call(path, {}, timeout=5)
            except Exception:  # noqa: BLE001 - it may not be listening; the loop stops either way
                pass

    def generate(self, prompt: str, negative: str, count: int,
                 on_image: Callable[[int, bytes], None] = lambda i, b: None,
                 seed: Optional[int] = None, init: Optional[bytes] = None,
                 strength: float = 0.77, steps: Optional[int] = None,
                 then_edit: Optional[Tuple[str, float, int]] = None) -> List[bytes]:
        """`count` candidate images (PNG bytes), one request each so they can be shown as they arrive. With `init`
        (an image's bytes) each one starts from that picture instead of from noise (img2img), `strength` being how
        far it may move away from it."""
        self.start()
        self.canceled.clear()
        payload = {k: v for k, v in self.s.get("payload", {}).items() if not k.startswith("_")}
        payload.update(prompt=prompt, negative_prompt=negative, n_iter=1)
        route = "/sdapi/v1/txt2img"
        if init:
            payload.update(init_images=[base64.b64encode(fit_init(init, int(payload.get("width") or 656),
                                                                   int(payload.get("height") or 1024))).decode("ascii")],
                           denoising_strength=max(0.05, min(1.0, float(strength))), resize_mode=0)
            route = "/sdapi/v1/img2img"
            if steps:
                payload["steps"] = int(steps)
        base = int(seed) if seed is not None else -1                 # the creature's own seed, so a re-run matches
        out: List[bytes] = []
        count = max(1, int(count))
        for i in range(count):
            if self.canceled.is_set():                              # Stop was pressed: the ones already made stay
                self.log(f"Stopped after {len(out)} of {count}.")
                break
            if base >= 0:
                payload["seed"] = (base + i) % 2147483647
            self.log(f"Generating candidate {i + 1} of {count}...")
            self.progress(i / count, f"Candidate {i + 1} of {count}: starting...")
            stop = threading.Event()

            def watch(i: int = i, stop: threading.Event = stop) -> None:
                began = time.time()
                while not stop.wait(1.0):                            # ask the engine how far it is, once a second
                    try:
                        pr = self._call("/sdapi/v1/progress?skip_current_image=true", timeout=4)
                    except (urllib.error.URLError, OSError, ValueError):
                        continue
                    stt = pr.get("state") or {}
                    step, steps = int(stt.get("sampling_step") or 0), int(stt.get("sampling_steps") or 0)
                    frac = min(1.0, max(0.0, float(pr.get("progress") or 0)))
                    if stop.is_set():
                        break
                    if step:                                         # Forge reports a token 1% while it loads
                        self.progress((i + frac) / count, f"Candidate {i + 1} of {count}: step {step} of {steps}" if steps
                                      else f"Candidate {i + 1} of {count}: {int(frac * 100)}%")
                    else:
                        took = int(time.time() - began)
                        self.progress(i / count, f"Candidate {i + 1} of {count}: loading the model... {took} s"
                                      + (" (the first load reads the whole model from disk; later ones are quicker)"
                                         if took > 45 else ""))
            threading.Thread(target=watch, daemon=True).start()
            try:
                res = self._call(route, payload, timeout=float(self.e.get("image_timeout_seconds", 900)))
            except urllib.error.HTTPError as e:
                stop.set()
                detail = e.read().decode("utf-8", "replace")[:400]
                raise GeneratorError(f"The engine refused the request ({e.code}): {detail}") from e
            except (urllib.error.URLError, OSError) as e:
                stop.set()
                raise GeneratorError(f"The engine stopped answering: {e}") from e
            stop.set()
            imgs = res.get("images") or []
            if not imgs:
                raise GeneratorError("The engine returned no image.")
            data = base64.b64decode(imgs[0].split(",", 1)[-1])
            if then_edit and not self.canceled.is_set():            # a second pass, told in words what to change
                ep_ = {k: v for k, v in payload.items() if k not in ("init_images", "denoising_strength", "steps")}
                ep_.update(prompt=then_edit[0], init_images=[base64.b64encode(data).decode("ascii")],
                           denoising_strength=float(then_edit[1]), steps=int(then_edit[2]), resize_mode=0)
                self.progress((i + 0.9) / count, f"Candidate {i + 1} of {count}: second pass...")
                try:
                    r2_ = self._call("/sdapi/v1/img2img", ep_, timeout=float(self.e.get("image_timeout_seconds", 900)))
                    im2_ = r2_.get("images") or []
                    if im2_:
                        data = base64.b64decode(im2_[0].split(",", 1)[-1])
                except (urllib.error.URLError, OSError, ValueError):
                    pass                                             # the first pass stands
            out.append(data)
            on_image(i, data)
            self.progress((i + 1) / count, f"Candidate {i + 1} of {count} done")
        return out


_INCORPOREAL = ("ghostly", "translucent", "apparition", "spectre", "specter", "wraith", "ghost",
                "undead spirit", "made of mist", "column of pale gray smoke", "living shadow")


def incorporeal(text: str) -> bool:
    """Whether a description is of something with no solid body. The model paints these as a pale, solid person
    however they are worded, so the fading is done afterwards instead."""
    t = (text or "").lower()
    return any(w in t for w in _INCORPOREAL)


def ghost_image(data: bytes, depth: float = 0.55) -> bytes:
    """Fade a painted figure into its own background, dissolving from the chest up, and leave the eyes burning.
    This is the see-through no prompt gets out of the model: it will not paint a transparent person, so the
    picture is made transparent once it exists. depth 0 returns the picture untouched."""
    if depth <= 0:
        return data
    try:
        import io
        from PIL import Image, ImageChops, ImageFilter
    except ImportError:
        return data                                              # no Pillow: the portrait is simply not faded
    try:
        depth = min(1.5, depth)                                  # past 1 it keeps going: smokier, and higher up
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        over = max(0.0, depth - 1.0)                             # how far past "all of it" the slider has gone
        wash = im.filter(ImageFilter.GaussianBlur(max(8, int(w // 9 * (1 + over)))))   # what is behind her
        base = max(0.0, 1.0 - depth * 0.6)                       # solid at the brow, gone by the bottom - and
        y0, y1 = 0.42 - over * 0.34, 0.97                        # the dissolve starts higher the further it goes

        def fade(v: int) -> int:
            y = v / 255.0
            a = base if y <= y0 else 0.0 if y >= y1 else base * (y1 - y) / (y1 - y0)
            return int(round(a * 255))
        mask = Image.linear_gradient("L").resize((w, h)).point(fade)
        out = Image.composite(im, wash, mask)

        gray = im.convert("L")                                   # the eyes: the brightest spots in the top half
        hist, total, cut = gray.histogram(), w * h, 255
        seen = 0
        for v in range(255, -1, -1):                             # the brightest 2% of the picture
            seen += hist[v]
            if seen >= total * 0.02:
                cut = v
                break
        spots = gray.point(lambda v: 255 if v >= max(cut, 170) else 0)
        top = Image.new("L", (w, h), 0)
        top.paste(255, (0, 0, w, int(h * 0.55)))
        glow = ImageChops.multiply(spots, top).filter(ImageFilter.GaussianBlur(max(1, w // 90)))
        out = Image.composite(im, out, glow)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()
    except (OSError, ValueError):
        return data


SKIN_TINTS = {                                                   # name: (hue in degrees, how much color)
    "Green": (110, 1.30), "Gray": (210, 0.55), "Ashen white": (200, 0.35), "Blue": (220, 1.25),
    "Red-orange": (18, 1.55), "Yellow-brown": (40, 1.30), "Purple-gray": (280, 0.75), "Sea green": (150, 1.20),
}


def suggest_tint(text: str) -> str:
    """Which tint the description is asking for, if any - so the button opens on the right color."""
    t = (text or "").lower()
    for word, name in (("ashen", "Ashen white"), ("charcoal", "Gray"), ("gray skin", "Gray"), ("gray skin", "Gray"),
                       ("green skin", "Green"), ("sea-green", "Sea green"), ("sea green", "Sea green"),
                       ("orange-red skin", "Red-orange"), ("red skin", "Red-orange"), ("blue skin", "Blue"),
                       ("purple-gray", "Purple-gray"), ("yellow-brown", "Yellow-brown"), ("sirine", "Green"),
                       ("orc", "Green"), ("hobgoblin", "Red-orange"), ("drow", "Gray")):
        if word in t:
            return name
    return ""


SPOT_TINTS = {                           # name: (hue in degrees, how colorful to make it, how bright; -1 = leave)
    "Leave": (0, 0, -1), "Amber": (35, 185, -1), "Green": (110, 165, -1), "Blue": (215, 175, -1),
    "Pale blue": (205, 85, -1), "Violet": (280, 160, -1), "Red": (5, 205, -1), "Gold": (45, 195, -1),
    "Copper": (20, 165, -1), "Teal": (175, 160, -1), "Pink": (330, 150, -1), "Silver": (210, 25, 200),
    "Black": (0, 0, 35), "White": (0, 0, 235),
    "Match skin": (-1, 90, -1),              # the face's own hue, read off the picture: for an ear the engine
}                                            # has painted translucent orange, a gem that fights the face...
EYE_TINTS = SPOT_TINTS                   # it began as an eye color; it works on anything you click
GLOW_TINTS = {                           # name: (the hot middle, the light it throws)
    "Fire": ((255, 236, 186), (255, 132, 28)),
    "Hellfire": ((255, 196, 150), (218, 34, 18)),
    "Witchlight": ((214, 255, 212), (58, 224, 92)),
    "Ghost blue": ((214, 246, 255), (64, 170, 255)),
    "Gold": ((255, 246, 198), (236, 176, 36)),
    "Violet": ((238, 212, 255), (158, 70, 240)),
    "Cold white": ((255, 255, 255), (198, 220, 236)),
    "Shadow": ((8, 6, 10), (26, 20, 30)),                        # the other way: eye sockets as pits
}
PAINT_TINTS = {                          # face paint: woad, ochre, ash - what a tribe has to hand
    "Woad blue": (44, 72, 142), "Red ochre": (152, 52, 32), "Black": (26, 23, 23), "White": (226, 220, 204),
    "Green": (52, 98, 52), "Yellow ochre": (192, 150, 62), "Ash": (150, 146, 140),
}
PAINT_STYLES = ("None", "Cheek stripes", "Eye band", "Slash", "Center line", "Dots", "Chin lines")
BLOOD_TINTS = {                          # name: (deep in the cut, raw at its edge, the bruise around it)
    "Blood": ((104, 18, 16), (178, 52, 40), (96, 44, 74)),
    "Dark blood": ((62, 12, 12), (120, 30, 26), (70, 34, 58)),
    "Fresh blood": ((150, 22, 20), (214, 70, 54), (112, 50, 80)),
    "Black ichor": ((22, 18, 24), (58, 50, 62), (40, 36, 52)),
    "Green ichor": ((26, 84, 40), (74, 158, 86), (44, 78, 62)),
    "Blue ichor": ((24, 54, 112), (64, 110, 186), (46, 50, 96)),
    "Gold ichor": ((132, 96, 18), (206, 166, 58), (96, 74, 40)),
}


def _shade(rgb: Tuple[int, int, int], val: float, sat: float, lift: int = 0) -> Tuple[int, int, int]:
    """The same color darker or lighter, and less of it: for a scar cut out of the skin it lies in."""
    import colorsys
    h_, s_, v_ = colorsys.rgb_to_hsv(*(max(0, min(255, c)) / 255 for c in rgb))
    v_ = max(0.0, min(1.0, v_ * val + lift / 255))
    s_ = max(0.0, min(1.0, s_ * sat))
    r_, g_, b_ = colorsys.hsv_to_rgb(h_, s_, v_)
    return int(r_ * 255), int(g_ * 255), int(b_ * 255)
LIP_TINTS = {                                                    # name: (hue in degrees, how much color)
    "Leave": (0, 0.0), "Red": (6, 1.70), "Dark red": (2, 1.35), "Berry": (340, 1.45), "Pink": (352, 1.25),
    "Pale": (20, 0.55), "Gray": (210, 0.45), "Green": (110, 1.30), "Black": (0, 0.20),
}


def stretch_image(data: bytes, points: Optional[List[Tuple[float, float]]] = None, amount: float = 0.0,
                  size: float = 0.12, cells: int = 30) -> bytes:
    """Pull what was clicked away from the middle of the picture, with a taper: an ear drawn out to a point, a
    jaw lengthened, a horn pulled up. Minus pulls it back in, which rounds off an ear that came out too elven.
    The direction is outward from the center of the picture, so the two ears of a face go opposite ways from
    one setting; a mark near the middle is pulled straight up instead."""
    if not points or abs(amount) < 0.01:
        return data
    try:
        import io
        import math
        from PIL import Image
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        gx = max(8, int(cells))
        gy = max(8, int(cells * h / max(1, w)))
        pts = []
        for fx, fy in points[:8]:
            cx, cy = fx * w, fy * h
            ax, ay = cx - w / 2.0, cy - h * 0.42                 # out from the middle of a face, not of a frame
            far = math.hypot(ax, ay)
            if far < w * 0.08:                                   # too near the middle to have an outward: up
                ax, ay = 0.0, -1.0
            else:
                ax, ay = ax / far, ay / far
            r = max(8.0, size * w)
            pts.append((cx, cy, r, max(-1.0, min(1.0, amount)), ax, ay))

        def moved(x: float, y: float) -> Tuple[float, float]:
            for cx, cy, r, st, ax, ay in pts:
                d = math.hypot(x - cx, y - cy)
                if d < r:
                    f = (1.0 - d / r) ** 2 * st * r * 0.45       # strongest under the click, nothing at the edge
                    x, y = x - ax * f, y - ay * f                # paint taken from behind it, so the tip draws out
            return x, y
        mesh = []
        for j in range(gy):
            for i in range(gx):
                x0, y0 = i * w / gx, j * h / gy
                x1, y1 = (i + 1) * w / gx, (j + 1) * h / gy
                nw, sw, se, ne = moved(x0, y0), moved(x0, y1), moved(x1, y1), moved(x1, y0)
                mesh.append(((int(x0), int(y0), int(x1), int(y1)),
                             (nw[0], nw[1], sw[0], sw[1], se[0], se[1], ne[0], ne[1])))
        buf = io.BytesIO()
        im.transform(im.size, Image.MESH, mesh, Image.BICUBIC).save(buf, "PNG")
        return buf.getvalue()
    except (OSError, ValueError):
        return data


def flip_image(data: bytes) -> bytes:
    """The picture mirrored left to right. The engine favors one three-quarter turn of the head, so a crowd of
    them all face the same way; flipping some of them breaks that up."""
    try:
        import io
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(data)).convert("RGB")
        buf = io.BytesIO()
        ImageOps.mirror(im).save(buf, "PNG")
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - no Pillow, or a picture it will not open
        return data


def warp_image(data: bytes, points: Optional[List[Tuple[float, float]]] = None, amount: float = 0.0,
               size: float = 0.17, cells: int = 30) -> bytes:
    """Push a face out of shape where it was clicked: + swells, - pinches. The engine paints everybody
    good-looking and no wording moves it - a broken nose comes out straight - so the shape is changed in the
    picture afterwards. Done by bending a grid over the picture, which keeps the paint intact."""
    if not points or abs(amount) < 0.01:
        return data
    try:
        import io
        import math
        from PIL import Image
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        gx = max(8, int(cells))
        gy = max(8, int(cells * h / max(1, w)))
        pts = [(fx * w, fy * h, max(8.0, size * w), max(-1.0, min(1.0, amount))) for fx, fy in points[:8]]

        def moved(x: float, y: float) -> Tuple[float, float]:
            for cx, cy, r, s in pts:
                dx, dy = x - cx, y - cy
                d = math.hypot(dx, dy)
                if 0.001 < d < r:
                    f = (1.0 - d / r) ** 2 * s                   # strongest under the click, nothing at the edge
                    x, y = x - dx * f, y - dy * f                # taking paint from nearer the middle swells it
            return x, y
        mesh = []
        for j in range(gy):
            for i in range(gx):
                x0, y0 = i * w / gx, j * h / gy
                x1, y1 = (i + 1) * w / gx, (j + 1) * h / gy
                nw, sw, se, ne = moved(x0, y0), moved(x0, y1), moved(x1, y1), moved(x1, y0)
                mesh.append(((int(x0), int(y0), int(x1), int(y1)),
                             (nw[0], nw[1], sw[0], sw[1], se[0], se[1], ne[0], ne[1])))
        buf = io.BytesIO()
        im.transform(im.size, Image.MESH, mesh, Image.BICUBIC).save(buf, "PNG")
        return buf.getvalue()
    except (OSError, ValueError):
        return data


def _scar_path(cx: float, cy: float, ang: float, half: float, rnd: object, bend: float = 0.10,
               rough: float = 0.025, n: int = 28) -> Tuple[List[Tuple[float, float, float]], Tuple[float, float]]:
    """The line a scar or a cut follows: never ruler-straight - a slight bow one way, and a little wander along
    it, the way a blade drags over a cheekbone. Points are (x, y, t) with t running -1 .. 1 along it."""
    import math
    dx, dy = math.cos(ang), math.sin(ang)
    nx, ny = -dy, dx
    k = (1 if rnd.random() < 0.5 else -1) * bend * rnd.uniform(0.5, 1.0)        # type: ignore[attr-defined]
    pts, wob = [], 0.0
    for i in range(n + 1):
        t = -1.0 + 2.0 * i / n
        wob = wob * 0.6 + rnd.uniform(-1.0, 1.0) * rough                          # type: ignore[attr-defined]
        off = (k * (1.0 - t * t) + wob) * half
        pts.append((cx + dx * t * half + nx * off, cy + dy * t * half + ny * off, t))
    return pts, (nx, ny)


def _taper(draw: object, pts: List[Tuple[float, float, float]], width: float, fill: int = 255,
           shift: Tuple[float, float] = (0.0, 0.0), ends: float = 0.25) -> None:
    """Draw along a path, full width in the middle and thinning to the ends."""
    sx, sy = shift
    for (x0, y0, t0), (x1, y1, t1) in zip(pts, pts[1:]):
        tm = (t0 + t1) / 2
        wd = max(1.0, width * (ends + (1.0 - ends) * max(0.0, 1.0 - tm * tm) ** 0.5))
        draw.line([x0 + sx, y0 + sy, x1 + sx, y1 + sy], fill=fill, width=max(1, int(round(wd))))   # type: ignore[attr-defined]
        r = wd / 2
        draw.ellipse([x1 + sx - r, y1 + sy - r, x1 + sx + r, y1 + sy + r], fill=fill)            # type: ignore[attr-defined]


def _skin_near(img: object, cx: float, cy: float, rad: float) -> Tuple[int, int, int]:
    """The skin's color around a point: the lighter part of what is there, so a brow, a lash or a shadow the
    point happens to land on does not decide it."""
    w, h = img.size                                                                   # type: ignore[attr-defined]
    r = max(3, int(rad))
    box = (int(max(0, cx - r)), int(max(0, cy - r)), int(min(w, cx + r + 1)), int(min(h, cy + r + 1)))
    px = list(img.crop(box).getdata()) or [(150, 120, 100)]                           # type: ignore[attr-defined]
    px.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
    mid = px[len(px) // 2: max(len(px) // 2 + 1, len(px) * 85 // 100)]                # the lighter half, not the glare
    return tuple(int(sum(c[i] for c in mid) / len(mid)) for i in range(3))            # type: ignore[return-value]


def _mix(a: Tuple[int, int, int], b: Tuple[int, int, int], k: float) -> Tuple[int, int, int]:
    return tuple(int(round(x + (y - x) * k)) for x, y in zip(a, b))                  # type: ignore[return-value]


def touch_up(data: bytes, hue: float = 110, amount: float = 0.0, sat: float = 1.3, catch: float = 0.6,
             light: float = 0.0, lip_hue: float = 6, lip_amount: float = 0.0, lip_sat: float = 1.7,
             spots: Optional[List[Tuple[float, float]]] = None, eye_hue: float = 35, eye_amount: float = 0.0,
             eye_sat: float = 185, eye_size: float = 0.035, eye_val: float = -1, grime: float = 0.0,
             creases: float = 0.0, scars: float = 0.0,
             scar_points: Optional[List[Tuple[float, float]]] = None, wounds: float = 0.0,
             reach: float = 0.17, ridge: float = 0.5, blood: str = "Blood", line: float = 1.0,
             angle: Optional[float] = None, edge: float = 0.5,
             speckles: float = 0.0, speckle_points: Optional[List[Tuple[float, float]]] = None,
             speckle_size: float = 0.16, speckle_depth: float = 0.6,   # -1 lighter than the skin .. +1 darker
             speckle_amount: float = 0.75,                       # and how strongly they are laid on
             glow: str = "None", glow_tint: str = "Fire", glow_amount: float = 0.0,
             glow_size: float = 0.035, glow_spill: float = 0.5, glow_round: float = 0.42,
             soot: float = 0.0, mud: float = 0.0, spatter: float = 0.0, sweat: float = 0.0,
             dirt_size: float = 1.0, paint: str = "None", paint_color: str = "Woad blue",
             paint_amount: float = 0.0, paint_size: float = 1.0,
             paint_eyes: Optional[List[Tuple[float, float]]] = None) -> bytes:
    """Work on the skin of a finished picture: its color, how dark it is, and the lips on their own.

    The engine paints a person it recognizes whatever the description says, so this is done afterwards. Skin is
    not found by looking for flesh colors - a picture can have a color cast of its own, and a creature's skin
    may be green or gray already. The face's own hue is read off the picture first (the middle hue inside the
    oval a face sits in, ignoring the dark and the strongly colored), and pixels near that hue are worked on,
    along with the warm band that lips, nose and ears sit in. catch widens both. light makes the skin darker or
    lighter, from -1 to 1. The lips are the warm, colored part of that, and can be given a color of their own.
    """
    lights = spots if (glow in ("Glow", "Flame") and glow_amount > 0) else None
    if (amount <= 0 and lip_amount <= 0 and abs(light) < 0.01 and grime <= 0 and creases <= 0 and speckles <= 0
            and not (scar_points and (scars > 0 or wounds > 0)) and not (spots and eye_amount > 0)
            and not lights and soot <= 0 and mud <= 0 and spatter <= 0 and sweat <= 0
            and not (paint != "None" and paint_amount > 0)):
        return data
    try:
        import io
        from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        hc, sc, vc = im.convert("HSV").split()
        catch = max(0.0, min(1.0, catch))
        oval = Image.new("L", im.size, 0)                        # skin is where a face is
        ImageDraw.Draw(oval).ellipse((w * 0.04, -h * 0.05, w * 0.96, h * 0.80), fill=255)
        oval = oval.filter(ImageFilter.GaussianBlur(max(1, w // 14)))
        lit = vc.point(lambda x: 255 if 60 <= x <= 250 else 0)   # not hair, not the shadows
        # A fixed ceiling says "anything this colorful is gold or a gem, not skin" - which is true of a human
        # and false of a gith, whose cheek is more saturated than most jewelry. So the face is asked what it is:
        # the middle of the picture is sampled and the ceiling is lifted to clear it.
        mid_box = im.crop((int(w * 0.42), int(h * 0.38), int(w * 0.58), int(h * 0.50))).convert("HSV")
        seen = list(mid_box.getdata())
        face_hue = sorted(q[0] for q in seen)[len(seen) // 2] if seen else 0
        face_sat = sorted(q[1] for q in seen)[len(seen) // 2] if seen else 0
        top_sat = int(max(90 + catch * 165, face_sat + 40 + catch * 60))
        cal = sc.point(lambda x: 255 if 10 <= x <= top_sat else 0)   # not gold, not gems
        here = ImageChops.multiply(ImageChops.multiply(oval.point(lambda x: 255 if x > 128 else 0), lit), cal)
        hist, run, mid = hc.histogram(here), 0, 0
        total = sum(hist) or 1
        for i, n in enumerate(hist):                             # the face's own hue, whatever color it is
            run += n
            if run >= total * 0.5:
                mid = i
                break
        win = int(10 + catch * 26)
        near = hc.point(lambda x: 255 if abs(((x - mid + 128) % 256) - 128) <= win else 0)
        warm = hc.point(lambda x: 255 if x <= int(26 + catch * 18) else 0)         # lips, nose, ears
        face = ImageChops.multiply(ImageChops.multiply(ImageChops.lighter(near, warm), cal),
                                   ImageChops.multiply(lit, oval))
        face = face.filter(ImageFilter.GaussianBlur(max(1, w // 160)))   # feathered, or the patches it does not
        #                                                                  take show up as hard-edged blotches
        hc2, sc2, vc2 = hc, sc, vc
        if amount > 0:
            tgt = int(round(hue % 360 / 360 * 255))
            hc2 = Image.composite(hc.point(lambda x: int(round(x + (tgt - x) * min(1.0, amount)))), hc, face)
            sc2 = Image.composite(sc.point(lambda x: max(0, min(255, int(round(x * sat))))), sc, face)
        if abs(light) >= 0.01:                                   # darker or lighter skin, the rest left alone
            k = 1.0 - max(-1.0, min(1.0, light)) * 0.55          # + is darker: the slider is called Darker
            vc2 = Image.composite(vc.point(lambda x: max(0, min(255, int(round(x * k))))), vc, face)
        if lip_amount > 0:                                       # the lips: the colored part of the lower face,
            mouth = Image.new("L", im.size, 0)                   # and not the nose, the ears or a red gem
            ImageDraw.Draw(mouth).ellipse((w * 0.26, h * 0.46, w * 0.74, h * 0.74), fill=255)
            mouth = mouth.filter(ImageFilter.GaussianBlur(max(1, w // 40)))
            lips = ImageChops.multiply(ImageChops.multiply(warm, sc.point(lambda x: 255 if x >= 70 else 0)),
                                       ImageChops.multiply(lit, mouth))
            ltgt = int(round(lip_hue % 360 / 360 * 255))
            hc2 = Image.composite(hc.point(lambda x: int(round(x + (ltgt - x) * min(1.0, lip_amount)))), hc2, lips)
            sc2 = Image.composite(sc.point(lambda x: max(0, min(255, int(round(x * lip_sat))))), sc2, lips)
        if spots and eye_amount > 0:                             # a spot has to be pointed at: an iris is no
            rad = max(2.0, eye_size * w)                         # different in color from a cheek. Inside the
            etgt = mid if eye_hue < 0 else int(round(eye_hue % 360 / 360 * 255))   # ring, though, the iris can be
            #                                                    found: read what; a negative hue means the face's own
            from PIL import ImageOps
            bump = ImageOps.invert(Image.radial_gradient("L"))       # full at the click, fading to nothing at the
            bump = bump.point(lambda x: min(255, int(x * 1.7)))      # edge: what is under the finger counts most
            for fx, fy in spots[:8]:
                ring = Image.new("L", im.size, 0)
                cx, cy = fx * w, fy * h
                box = (int(cx - rad), int(cy - rad * 0.85), int(cx + rad), int(cy + rad * 0.85))
                if box[2] <= box[0] or box[3] <= box[1]:
                    continue
                ring.paste(bump.resize((box[2] - box[0], box[3] - box[1])), box)
                # What is under the click is the iris: take its color and brightness from a few pixels at the
                # center, then keep what matches inside the ring. Lashes are far darker, the white far brighter
                # and the lid a different color, so all three drop out without having to be described.
                px = max(1, int(rad * 0.22))
                patch = im.crop((int(cx - px), int(cy - px), int(cx + px + 1), int(cy + px + 1))).convert("HSV")
                hs, ss, vs = (sum(c[i] for c in patch.getdata()) / max(1, len(patch.getdata())) for i in range(3))
                # A click in the middle of an eye lands on the pupil, which is black: matching that took the
                # pupil and the lashes and left the iris alone. So the iris is looked for around the click too -
                # the colored, middling-bright pixels - and used whenever the middle is that dark.
                pr_ = max(2, int(rad * 0.6))
                near_ = im.crop((int(cx - pr_), int(cy - pr_), int(cx + pr_ + 1), int(cy + pr_ + 1))).convert("HSV")
                col_ = [c for c in near_.getdata() if c[1] >= 45 and 40 <= c[2] <= 235]
                if vs < 45 and len(col_) >= 8:
                    import math as _m
                    ang_ = [c[0] / 256 * 2 * _m.pi for c in col_]   # hue is a circle: average it as one
                    hs = (_m.degrees(_m.atan2(sum(map(_m.sin, ang_)), sum(map(_m.cos, ang_)))) % 360) / 360 * 256
                    ss = sorted(c[1] for c in col_)[len(col_) // 2]
                    vs = sorted(c[2] for c in col_)[len(col_) // 2]
                near_v = vc.point(lambda x: 255 if abs(x - vs) <= 62 else 0)
                near_h = hc.point(lambda x: 255 if abs(((x - hs + 128) % 256) - 128) <= 40 else 0)
                gray_ = sc.point(lambda x: 255 if x < 36 else 0)     # a gray iris has no hue worth matching
                if ss >= 60:                                     # a colored iris is far more colored than the
                    near_h = ImageChops.multiply(near_h, sc.point(lambda x: 255 if x >= ss * 0.6 else 0))
                #                                                  lid beside it, so a pale warm lid drops out
                iris = ImageChops.multiply(ImageChops.multiply(ring, near_v),
                                           ImageChops.lighter(near_h, gray_ if ss < 60 else gray_.point(lambda x: 0)))
                iris = iris.filter(ImageFilter.GaussianBlur(max(1, int(rad * 0.12))))   # no hard speckled edges
                a_e = min(1.0, eye_amount)
                if eye_sat > 0:                                  # move the color there, do not scale what is
                    hc2 = Image.composite(hc.point(lambda x: int(round(x + (etgt - x) * a_e))), hc2, iris)
                sc2 = Image.composite(sc.point(lambda x: max(0, min(255, int(round(x + (eye_sat - x) * a_e))))),
                                      sc2, iris)                 # there: a gray iris has nothing to scale up
                if eye_val >= 0:
                    vc2 = Image.composite(vc.point(lambda x: max(0, min(255, int(round(x + (eye_val - x) * a_e))))),
                                          vc2, iris)
                elif eye_sat > 0:                                # a hue on a near-black iris is still near-black:
                    floor = 70 + a_e * 55                        # lift it enough for the color to be seen
                    vc2 = Image.composite(vc.point(lambda x: int(x + (floor - x) * a_e * 0.75) if x < floor else x),
                                          vc2, iris)
        out = Image.merge("HSV", (hc2, sc2, vc2)).convert("RGB")
        if creases > 0:
            # Lines where a face creases. The engine paints an unlined face whatever the description says, and
            # these portraits are framed alike - head filling the frame, chin level - so the brow, the folds
            # beside the nose and the jowls are where they always are. The eyes are taken from the marks when
            # two were placed, for the creases at their outer corners.
            import math
            import random
            a_c = min(1.0, creases)
            lay = Image.new("L", im.size, 0)
            dr = ImageDraw.Draw(lay)
            rnd = random.Random(w * 7919 + h)
            lw = max(1, int(w / 260))
            for i in range(3 + int(4 * a_c)):                    # the brow, each line its own length and none
                inset = 0.33 + rnd.uniform(0, 0.06) + i * 0.012  # of them reaching the sides of the face
                y = h * (0.205 + 0.034 * i) + rnd.uniform(-3, 3)
                dr.arc([w * inset, y - h * 0.04, w * (1 - inset), y + h * 0.04], 205, 335, fill=255, width=lw)
            for ex, ey in (spots[:2] if spots and len(spots) == 2 else ((0.37, 0.40), (0.63, 0.40))):
                for _k in range(2 + int(3 * a_c)):               # the corners of the eyes
                    ang = math.radians(rnd.uniform(-30, 30))
                    x0 = w * ex + (w * 0.05 if ex > 0.5 else -w * 0.05)
                    y0 = h * ey + rnd.uniform(-5, 5)
                    ln = w * rnd.uniform(0.03, 0.06)
                    dr.line([x0, y0, x0 + ln * math.cos(ang) * (1 if ex > 0.5 else -1), y0 + ln * math.sin(ang)],
                            fill=220, width=lw)
            for side in (-1, 1):                                 # the folds beside the nose
                dr.arc([w * (0.5 + side * 0.16) - w * 0.085, h * 0.49,
                        w * (0.5 + side * 0.16) + w * 0.085, h * 0.71],
                       (250 if side < 0 else 290), (290 if side < 0 else 330), fill=255, width=lw + 1)
            lay = lay.filter(ImageFilter.GaussianBlur(max(1, int(w / 700))))
            out = Image.composite(out.point(lambda x: int(x * 0.40)), out, lay.point(lambda x: min(255, int(x * a_c))))
        if scars > 0 and scar_points:
            # A healed scar, the way the game's own portraits paint one: a pale, slightly pink line, thinning to
            # nothing at both ends, bowed a little and never ruler-straight, with a dark edge on the side away
            # from the light and a thin glint on the other. Its colors are mixed from the skin it crosses, so it
            # works on a drow or a green hag as well as a farmhand. The swell under it comes from warp_image.
            import math as _m
            import random as _r
            a_s = min(1.0, scars)
            rs = _r.Random(w * 104729 + h)
            far = min(0.40, max(0.05, reach))
            lw_s = max(1.0, w / 200 * (0.6 + far * 2.4) * max(0.4, line))     # a longer scar is heavier too
            lit, rim_s = max(0.0, min(1.0, ridge)), max(0.0, min(1.0, edge))
            pucker = Image.effect_noise(im.size, 60).filter(ImageFilter.GaussianBlur(max(1, w // 300)))
            pucker = ImageChops.multiply(pucker.point(lambda x: max(0, min(255, 90 + x))),   # healed skin is
                                         Image.effect_noise((max(4, w // 40), max(4, h // 40)), 90)   # never even,
                                         .resize((w, h), Image.BICUBIC).point(lambda x: min(255, 70 + x)))  # nor whole
            for fx, fy in scar_points[:8]:
                cx, cy = fx * w, fy * h
                ang = _m.radians(angle + rs.uniform(-8, 8) if angle is not None else   # a set angle, give or take
                                 (rs.uniform(-80, -35) if rs.random() < 0.7 else rs.uniform(35, 80)))
                half = w * far * rs.uniform(0.30, 0.50)          # Reach is how long it runs
                pts, (nx, ny) = _scar_path(cx, cy, ang, half, rs, 0.10, 0.03)
                skin = _skin_near(out, cx, cy, half * 0.5)        # the skin it crosses, not the brow it may cross
                heal = _mix(_shade(skin, 1.20, 0.80, 14), (222, 170, 158), 0.12)   # paler, a touch of pink
                groove, shine = _shade(skin, 0.40, 0.85), _shade(skin, 1.5, 0.30, 50)
                core, dark, glint = (Image.new("L", im.size, 0) for _ in range(3))
                _taper(ImageDraw.Draw(core), pts, lw_s * 1.3)
                _taper(ImageDraw.Draw(dark), pts, lw_s * 1.3 + 1, shift=(nx * lw_s * 0.5, ny * lw_s * 0.5))
                _taper(ImageDraw.Draw(glint), pts, max(1.0, lw_s * 0.45), shift=(-nx * lw_s * 0.4, -ny * lw_s * 0.4),
                       ends=0.1)
                dark = ImageChops.subtract(dark, core).filter(ImageFilter.GaussianBlur(max(0.8, lw_s * 0.35)))
                core = ImageChops.multiply(core.filter(ImageFilter.GaussianBlur(max(0.7, lw_s * 0.30))), pucker)
                glint = glint.filter(ImageFilter.GaussianBlur(max(0.6, lw_s * 0.25)))
                out = Image.composite(Image.new("RGB", im.size, groove), out,
                                      dark.point(lambda x: int(x * a_s * (0.25 + 0.45 * rim_s))))
                out = Image.composite(Image.new("RGB", im.size, heal), out, core.point(lambda x: int(x * a_s * 0.65)))
                if lit > 0:
                    out = Image.composite(Image.new("RGB", im.size, shine), out,
                                          glint.point(lambda x: int(x * a_s * lit * 0.6)))
        if wounds > 0 and scar_points:
            # A fresh wound: a ragged dark cut with raw red lips, the skin round it swollen and reddened along
            # the cut (not a round bruise stamped on), and a little of it run down the face.
            import math as _mw
            import random as _rw
            a_w = min(1.0, wounds)
            rw = _rw.Random(w * 15485863 + h)
            far = min(0.40, max(0.05, reach))                    # Reach is how long the cut runs
            lw_w = max(1.0, w / 170 * (0.6 + far * 2.4) * max(0.4, line))
            deep, raw, bruised = BLOOD_TINTS.get(blood) or BLOOD_TINTS["Blood"]
            for fx, fy in scar_points[:8]:
                cx, cy = fx * w, fy * h
                ang = _mw.radians(angle + rw.uniform(-8, 8) if angle is not None else
                                  (rw.uniform(-75, -30) if rw.random() < 0.6 else rw.uniform(30, 75)))
                half = w * far * rw.uniform(0.24, 0.44)
                pts, (nx, ny) = _scar_path(cx, cy, ang, half, rw, 0.08, 0.025)
                skin = _skin_near(out, cx, cy, half * 0.5)
                swell, cut, lips, drip = (Image.new("L", im.size, 0) for _ in range(4))
                _taper(ImageDraw.Draw(swell), pts, lw_w * 7, ends=0.45)
                _taper(ImageDraw.Draw(lips), pts, lw_w * 2.6)
                _taper(ImageDraw.Draw(cut), pts, lw_w * 1.4, ends=0.15)
                dd_ = ImageDraw.Draw(drip)
                for _d in range(1 + int(3 * a_w)):               # a little of it has run, downwards
                    px_, py_, _t = pts[rw.randrange(len(pts) // 5, len(pts) - len(pts) // 5)]
                    ln_ = w * far * rw.uniform(0.10, 0.30)
                    wd_ = max(1.0, lw_w * rw.uniform(0.5, 0.9))
                    run_ = [(px_ + rw.uniform(-1, 1) * i_ * 0.4, py_ + ln_ * i_ / 8, -1 + i_ / 8) for i_ in range(9)]
                    _taper(dd_, run_, wd_, ends=0.5)
                    dd_.ellipse([run_[-1][0] - wd_, run_[-1][1] - wd_ * 0.6, run_[-1][0] + wd_,
                                 run_[-1][1] + wd_ * 1.2], fill=255)  # the bead at the end
                swell = swell.filter(ImageFilter.GaussianBlur(max(2, lw_w * 2.5)))
                lips = ImageChops.subtract(lips, cut).filter(ImageFilter.GaussianBlur(max(0.8, lw_w * 0.4)))
                cut = cut.filter(ImageFilter.GaussianBlur(max(0.6, lw_w * 0.25)))
                drip = drip.filter(ImageFilter.GaussianBlur(max(0.6, lw_w * 0.2)))
                inflamed = _mix(_shade(skin, 0.92, 1.1), raw, 0.38)
                out = Image.composite(Image.new("RGB", im.size, _mix(inflamed, bruised, 0.25)), out,
                                      swell.point(lambda x: int(x * a_w * 0.65)))
                out = Image.composite(Image.new("RGB", im.size, _mix(raw, deep, 0.25)), out,
                                      lips.point(lambda x: int(x * a_w * 0.85)))
                out = Image.composite(Image.new("RGB", im.size, deep), out, cut.point(lambda x: int(x * a_w)))
                out = Image.composite(Image.new("RGB", im.size, _mix(deep, raw, 0.35)), out,
                                      drip.point(lambda x: int(x * a_w * 0.9)))
                if ridge > 0:                                    # wet, so it catches the light
                    glint = Image.new("L", im.size, 0)
                    _taper(ImageDraw.Draw(glint), pts, max(1.0, lw_w * 0.35),
                           shift=(-nx * lw_w * 0.6, -ny * lw_w * 0.6), ends=0.05)
                    glint = glint.filter(ImageFilter.GaussianBlur(0.8))
                    out = Image.composite(Image.new("RGB", im.size, _shade(raw, 1.5, 0.35, 60)), out,
                                          glint.point(lambda x: int(x * a_w * min(1.0, ridge) * 0.5)))
        if speckles > 0:
            # Freckles, a gith's markings, the spatter on a pox-scarred face. The engine paints none of them:
            # at this size a freckle is two pixels, and two pixels never survive the model's idea of a face.
            import random as _rp
            a_p = min(1.0, speckles)
            rp = _rp.Random(w * 2654435761 + h * 97)
            # A speckle only has to land on skin, not be recolored, so the hue read off the middle of the face
            # is used directly and the saturation left alone entirely.
            mh = face_hue
            skin_here = ImageChops.multiply(
                ImageChops.multiply(oval.point(lambda x: 255 if x > 110 else 0),
                                    vc.point(lambda x: 255 if 45 <= x <= 252 else 0)),
                hc.point(lambda x: 255 if abs(((x - mh + 128) % 256) - 128) <= 34 else 0))
            # where the face actually is, rather than where the frame says: a generated picture is often taller
            # than the portrait cut out of it, and the forehead is not where freckles go
            bb = skin_here.getbbox() or (0, 0, w, h)
            bw, bh = max(1, bb[2] - bb[0]), max(1, bb[3] - bb[1])

            def spot(rx: float, ry: float, rr: float) -> Tuple[float, float, float]:
                return (bb[0] + rx * bw) / w, (bb[1] + ry * bh) / h, rr * bw / w
            spread = max(0.03, min(0.45, speckle_size))
            where = [(fx, fy, spread) for fx, fy in (speckle_points or [])[:8]] or \
                    [spot(0.50, 0.56, 0.20), spot(0.30, 0.60, 0.28), spot(0.70, 0.60, 0.28)]   # nose, both cheeks
            dots = Image.new("L", im.size, 0)
            dd = ImageDraw.Draw(dots)
            for _k in range(int(30 + 260 * a_p)):
                fx, fy, rr = where[rp.randrange(len(where))]
                ox, oy = rp.gauss(0, rr * 0.5) * w, rp.gauss(0, rr * 0.42) * w
                if (ox * ox + (oy / 0.84) ** 2) ** 0.5 > rr * w:   # inside the ring that was marked, never past it
                    continue
                cx, cy = fx * w + ox, fy * h + oy
                r_ = max(0.6, w * rp.uniform(0.0030, 0.0080))
                dd.ellipse([cx - r_, cy - r_ * 0.9, cx + r_, cy + r_ * 0.9], fill=rp.randrange(150, 256))
            dots = ImageChops.multiply(dots, skin_here)          # on skin, not on hair, cloth or the background
            dots = dots.filter(ImageFilter.GaussianBlur(max(0.6, w / 900)))
            # Darker than whatever they fall on, rather than one flat color, so the paint underneath keeps its
            # texture - but with a floor taken from the face's own level, or darkening the skin would take the
            # speckles down with it and a weathered face would end up smooth again.
            lvl = out.convert("L")
            inked = [v for v, m in zip(lvl.getdata(), skin_here.getdata()) if m > 40]   # getdata: every Pillow
            ref = sorted(inked)[len(inked) // 2] if inked else 128
            deep = max(-1.0, min(1.0, speckle_depth))           # how they sit against the skin: - lighter than
            mag = abs(deep)                                      # it, + darker. How many is only how many.
            step = max(1, int(ref * (0.08 + 0.45 * mag)), int(34 * mag))   # a floor too: on skin darkened almost
            #                                            to nothing, a share of very little is not a marking
            if deep >= 0:
                mul = 1.0 - 0.62 * mag
                shade = Image.merge("RGB", [c.point(lambda x: max(0, min(x - step, int(x * mul))))
                                            for c in out.split()])
            else:
                mul = 1.0 + 0.70 * mag
                shade = Image.merge("RGB", [c.point(lambda x: min(255, max(x + step, int(x * mul))))
                                            for c in out.split()])
            lay = max(0.0, min(1.0, speckle_amount))             # Strength does this and nothing else
            out = Image.composite(shade, out, dots.point(lambda x: int(x * lay)))
        try:
            _paint_ok = paint != "None" and paint_amount > 0 and bool(paint_eyes) and len(paint_eyes) >= 2   # type: ignore[arg-type]
        except TypeError:
            _paint_ok = False
        if _paint_ok:
            # Face paint, laid on like paint: following the face it is on (placed from the two eyes - marked, or
            # where these portraits put them), dry-brushed at the edges, and mixed so the skin's texture still
            # shows through. It stays off the whites of the eyes and out of the hair.
            import random as _rq
            a_q = min(1.0, paint_amount)
            rq = _rq.Random(w * 7907 + h * 31)
            ey = sorted(paint_eyes[:2])                          # type: ignore[index]  where it goes: from the eyes
            (lx, ly), (rx, ry) = (ey[0][0] * w, ey[0][1] * h), (ey[1][0] * w, ey[1][1] * h)
            d = max(8.0, ((rx - lx) ** 2 + (ry - ly) ** 2) ** 0.5)
            mx, my = (lx + rx) / 2, (ly + ry) / 2
            k = max(0.5, min(2.0, paint_size))
            m = Image.new("L", im.size, 0)
            dm = ImageDraw.Draw(m)

            def bar(x0: float, y0: float, x1: float, y1: float, wd: float) -> None:
                _taper(dm, [(x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * i / 10, -1 + i / 5) for i in range(11)],
                       wd * k, ends=0.55)
            if paint == "Cheek stripes":
                for ex, sd in ((lx, -1), (rx, 1)):
                    for i in range(3):
                        yy = my + d * (0.42 + 0.20 * i * k)
                        bar(ex + sd * d * 0.30, yy, ex - sd * d * 0.12, yy + d * 0.05, d * 0.075)
            elif paint == "Eye band":
                pts = [(lx - d * 0.62, my - d * 0.10), (mx, my - d * 0.26 * k), (rx + d * 0.62, my - d * 0.10),
                       (rx + d * 0.55, my + d * 0.22 * k), (mx, my + d * 0.20 * k), (lx - d * 0.55, my + d * 0.22 * k)]
                dm.polygon(pts, fill=255)
            elif paint == "Slash":
                bar(lx - d * 0.45, my - d * 0.85, rx + d * 0.05, my + d * 1.25, d * 0.16)
            elif paint == "Center line":
                bar(mx, my - d * 1.05, mx, my + d * 1.95, d * 0.13)
            elif paint == "Dots":
                for ex, sd in ((lx, -1), (rx, 1)):
                    for i in range(5):
                        cx_, cy_ = ex + sd * d * (-0.22 + 0.13 * i), my + d * (0.38 + 0.05 * i * i * 0.3)
                        r_ = d * 0.045 * k
                        dm.ellipse([cx_ - r_, cy_ - r_, cx_ + r_, cy_ + r_], fill=255)
            elif paint == "Chin lines":
                for i in (-1, 0, 1):
                    bar(mx + i * d * 0.16, my + d * 1.55, mx + i * d * 0.18, my + d * 2.10 * min(1.15, k), d * 0.07)
            brush = Image.effect_noise(im.size, 70).filter(ImageFilter.GaussianBlur(max(1, w // 350)))
            ragged = ImageChops.multiply(m.filter(ImageFilter.GaussianBlur(max(1.5, d * 0.035))),
                                         brush.point(lambda x: max(0, min(255, (x - 40) * 2))))
            ragged = ragged.point(lambda x: 255 if x > 110 else int(x * 2.2))  # solid inside, broken at the edge
            ragged = ImageChops.multiply(ragged.filter(ImageFilter.GaussianBlur(0.8)),
                                         vc.point(lambda x: 255 if 16 <= x <= 238 else 0)   # not eye-whites or
                                         .filter(ImageFilter.GaussianBlur(1)))               # dark hair and lashes
            tint = PAINT_TINTS.get(paint_color) or PAINT_TINTS["Woad blue"]
            flat = Image.new("RGB", im.size, tint)
            if sum(tint) > 500:                                  # white and ash: a chalky layer over the skin
                painted = Image.blend(out, flat, 0.58)
            else:                                                # dark paint: stained into it, texture kept
                painted = Image.blend(ImageChops.multiply(out, flat.point(lambda x: min(255, x + 70))), flat, 0.45)
            out = Image.composite(painted, out, ragged.point(lambda x: int(x * a_q * 0.92)))
        if soot > 0 or mud > 0 or spatter > 0 or sweat > 0:
            # Dirt of different kinds, each on the skin only: soot smeared as if wiped with a hand, mud in
            # cracked patches, dried blood flecked over it, and the shine of sweat.
            import random as _rd
            rd = _rd.Random(w * 4111 + h * 17)
            on_skin = face.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(max(1, w // 90)))
            ds = max(0.4, min(2.5, dirt_size))

            def blots(sx: int, sy: int, sharp: float, lo: int, soft: int = 160) -> Image.Image:
                n1 = Image.effect_noise((max(4, int(w / sx / ds)), max(4, int(h / sy / ds))), 90).resize(
                    (w, h), Image.BICUBIC)
                n2 = Image.effect_noise((max(6, int(w / 5 / ds)), max(6, int(h / 5 / ds))), 70).resize(
                    (w, h), Image.BICUBIC)
                b_ = ImageChops.multiply(n1, n2).filter(ImageFilter.GaussianBlur(max(1, w // soft)))
                return ImageChops.multiply(b_.point(lambda x: max(0, min(255, int((x - lo) * sharp)))), on_skin)
            if soot > 0:                                         # wiped: smears longer than they are tall
                a_ = min(1.0, soot)
                sm = blots(6, 22, 3.4 * a_, 18, 55)
                dark_ = Image.merge("RGB", [c.point(lambda x: int(x * 0.30)) for c in out.split()])
                out = Image.composite(Image.blend(dark_, Image.new("RGB", im.size, (38, 36, 36)), 0.4), out,
                                      sm.point(lambda x: int(x * 0.85)))
            if mud > 0:                                          # caked: harder edges, earth brown
                a_ = min(1.0, mud)
                sm = blots(10, 12, 3.6 * a_, 52)
                crack = Image.effect_noise(im.size, 60).point(lambda x: 0 if x > 200 else 255)
                sm = ImageChops.multiply(sm, crack)
                mudc = Image.blend(Image.merge("RGB", [c.point(lambda x: int(x * 0.45)) for c in out.split()]),
                                   Image.new("RGB", im.size, (96, 70, 44)), 0.55)
                out = Image.composite(mudc, out, sm.point(lambda x: int(x * 0.9)))
            if spatter > 0:                                      # dried blood: flecks round a few centres
                a_ = min(1.0, spatter)
                fl = Image.new("L", im.size, 0)
                df = ImageDraw.Draw(fl)
                bb_ = on_skin.point(lambda x: 255 if x > 128 else 0).getbbox() or (0, 0, w, h)
                for _c in range(2 + int(2 * a_)):
                    cx_ = rd.uniform(bb_[0] + (bb_[2] - bb_[0]) * 0.25, bb_[0] + (bb_[2] - bb_[0]) * 0.75)
                    cy_ = rd.uniform(h * 0.30, h * 0.58)
                    spread = w * 0.07 * ds
                    for _k in range(int(25 + 70 * a_)):
                        ox, oy = rd.gauss(0, spread), rd.gauss(0, spread * 0.8)
                        r_ = max(0.6, w * rd.uniform(0.0015, 0.006) * (1.6 if rd.random() < 0.1 else 1.0))
                        if rd.random() < 0.15:                   # a drop that flew: drawn out one way
                            ln_ = r_ * rd.uniform(2, 5)
                            df.line([cx_ + ox, cy_ + oy, cx_ + ox + ox / max(1, abs(ox)) * ln_,
                                     cy_ + oy + oy / max(1, abs(oy)) * ln_ * 0.6], fill=230, width=max(1, int(r_)))
                        df.ellipse([cx_ + ox - r_, cy_ + oy - r_, cx_ + ox + r_, cy_ + oy + r_], fill=255)
                fl = ImageChops.multiply(fl.filter(ImageFilter.GaussianBlur(0.6)), on_skin)
                dried = Image.blend(Image.merge("RGB", [c.point(lambda x: int(x * 0.5)) for c in out.split()]),
                                    Image.new("RGB", im.size, (92, 22, 16)), 0.7)
                out = Image.composite(dried, out, fl.point(lambda x: int(x * min(1.0, 0.45 + 0.55 * a_))))
            if sweat > 0:                                        # beads and a sheen where the light falls
                a_ = min(1.0, sweat)
                bead = Image.new("L", im.size, 0)
                db_ = ImageDraw.Draw(bead)
                for _k in range(int(30 + 110 * a_)):
                    x_, y_ = rd.uniform(0, w), rd.uniform(h * 0.15, h * 0.62)
                    r_ = w * rd.uniform(0.0008, 0.0022)
                    db_.ellipse([x_ - r_, y_ - r_, x_ + r_, y_ + r_], fill=255)
                lightish = out.convert("L").point(lambda x: 255 if x > 95 else int(x * 2.4))  # sweat shines in light
                bead = ImageChops.multiply(ImageChops.multiply(bead.filter(ImageFilter.GaussianBlur(0.7)), on_skin),
                                           lightish)
                sheen = ImageChops.multiply(blots(8, 8, 2.0, 40), lightish)
                out = ImageChops.screen(out, Image.composite(Image.new("RGB", im.size, (120, 110, 100)),
                                                             Image.new("RGB", im.size, (0, 0, 0)),
                                                             sheen.point(lambda x: int(x * a_ * 0.45))))
                out = Image.composite(Image.new("RGB", im.size, (250, 246, 236)), out,
                                      bead.point(lambda x: int(x * a_ * 0.55)))
        if grime > 0:
            # The engine washes everybody: a peasant comes out as clean as a prince, and no wording stops it.
            # Dirt is laid on the skin only - not the hair, the clothes or the background - in blotches where
            # it gathers, mixed from the skin's own color made darker and browner, with fine grit over it.
            from PIL import ImageStat
            a_g = min(1.0, grime)
            on_skin = face.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(max(1, w // 90)))
            avg = tuple(int(c) for c in ImageStat.Stat(out, face).mean[:3]) if face.getbbox() else (150, 120, 100)
            dirt = _mix(_shade(avg, 0.42, 0.75), (70, 54, 38), 0.5)            # type: ignore[arg-type]
            big = Image.effect_noise((max(8, w // 12), max(8, h // 12)), 90).resize((w, h), Image.BICUBIC)
            mid = Image.effect_noise((max(8, w // 4), max(8, h // 4)), 70).resize((w, h), Image.BICUBIC)
            blot = ImageChops.multiply(big, mid).filter(ImageFilter.GaussianBlur(max(1, w // 90)))
            smear = ImageChops.multiply(blot.point(lambda x: max(0, min(255, int((x - 60) * 2.6 * a_g)))), on_skin)
            soiled = Image.blend(Image.merge("RGB", [c.point(lambda x: int(x * 0.52)) for c in out.split()]),
                                 Image.new("RGB", im.size, dirt), 0.35)   # darker than whatever it lies on, and
            out = Image.composite(soiled, out, smear.point(lambda x: int(x * 0.75)))   # browner

            grit = Image.effect_noise(im.size, 40).point(lambda x: 255 if x > 232 - int(10 * a_g) else 0)
            grit = ImageChops.multiply(grit.filter(ImageFilter.GaussianBlur(0.6)), on_skin)
            out = Image.composite(Image.new("RGB", im.size, _shade(dirt, 0.7, 1.0)), out,
                                  grit.point(lambda x: int(x * a_g * 0.6)))
            grain = Image.effect_noise(im.size, 13 * a_g)
            rough_ = Image.blend(out, ImageChops.overlay(out, Image.merge("RGB", (grain, grain, grain))), 0.35 * a_g)
            out = Image.composite(rough_, out, on_skin)
        if lights:
            # Light, last of all, because light falls on whatever is already there. A glow that is only a bright
            # disc looks stuck on; what sells it is the spill - a wide, faint wash of the same color over the
            # brow and the cheekbone - and a little darkness just outside it to push against.
            import math as _ml
            import random as _rl
            a_l = min(1.0, glow_amount)
            hot, thrown = GLOW_TINTS.get(glow_tint) or GLOW_TINTS["Fire"]
            dim = glow_tint == "Shadow"                          # the same shapes, taken away instead of added
            r0 = max(1.5, w * max(0.005, glow_size))
            far = r0 * (3.0 + 9.0 * max(0.0, min(1.0, glow_spill)))
            seed = _rl.Random(w * 32452843 + h)
            fall = ImageOps.invert(Image.radial_gradient("L"))   # white in the middle, black at the rim

            squash = max(0.15, min(1.0, glow_round))             # 1 is a circle; less is an eye - wide and pointed
            wide_r = r0 / max(0.45, squash) ** 0.5               # a squashed light keeps about the same area

            def _blob(rad: float, gamma: float, eye: bool = True, soft: float = 0.16) -> Image.Image:
                dw_ = max(2, int(rad * 2))
                dh_ = max(2, int(rad * 2 * (squash if eye else 1.0)))
                g = fall.resize((dw_, dh_), Image.BILINEAR)
                if gamma != 1.0:
                    g = g.point(lambda x: int(255 * (x / 255.0) ** gamma))
                if eye and squash < 0.95:                        # an almond, pointed at the corners like an eye
                    cut_m = Image.new("L", (dw_, dh_), 0)
                    a_, b_ = dw_ / 2.0, dh_ / 2.0
                    up, dn = [], []
                    for i in range(25):
                        t = -1.0 + i / 12.0
                        bulge = b_ * (1.0 - t * t) ** 0.65
                        up.append((a_ + t * a_, b_ - bulge))
                        dn.append((a_ + t * a_, b_ + bulge))
                    ImageDraw.Draw(cut_m).polygon(up + dn[::-1], fill=255)
                    g = ImageChops.multiply(g, cut_m.filter(ImageFilter.GaussianBlur(max(1, dh_ * 0.10))))
                m = Image.new("L", im.size, 0)
                for fx, fy in lights[:8]:
                    one = Image.new("L", im.size, 0)
                    one.paste(g, (int(fx * w - dw_ / 2), int(fy * h - dh_ / 2)))
                    m = ImageChops.lighter(m, one)
                return m.filter(ImageFilter.GaussianBlur(max(0.8, rad * soft)))

            def _tongues() -> Image.Image:
                m = Image.new("L", im.size, 0)
                dd = ImageDraw.Draw(m)
                for fx, fy in lights[:8]:
                    cx, cy = fx * w, fy * h
                    for _k in range(5):
                        tall = r0 * seed.uniform(2.2, 4.8)
                        lean = _ml.radians(seed.uniform(-26, 26))
                        wide = r0 * seed.uniform(0.40, 0.85)
                        off = wide_r * seed.uniform(-1.0, 1.0)   # along the whole eye, not from one spot
                        bx, by = cx + off, cy + r0 * 0.35
                        tx, ty = bx + _ml.sin(lean) * tall, by - _ml.cos(lean) * tall
                        mx, my = (bx + tx) / 2, (by + ty) / 2    # a leaf, not a triangle: it bellies out
                        dd.polygon([(bx - wide * 0.7, by), (mx - wide, my), (tx, ty),
                                    (mx + wide, my), (bx + wide * 0.7, by)], fill=255)
                m = m.filter(ImageFilter.GaussianBlur(max(1.2, r0 * 0.55)))
                flick = Image.effect_noise((w, h), 42).filter(ImageFilter.GaussianBlur(max(2, int(r0 * 1.2))))
                return ImageChops.multiply(m, flick.point(lambda x: min(255, 128 + x)))

            core = _blob(wide_r, 0.45, soft=0.06)                # the eye aperture itself: small, hot, and sharp
            lamp = _blob(wide_r * 1.6, 1.6, soft=0.14)           # the light just around it, falling off fast
            halo = ImageChops.lighter(lamp, _tongues()) if glow == "Flame" else lamp
            spill = _blob(far, 2.4, eye=False, soft=0.22)        # light falls on the face every way at once
            if not dim:                                          # a rim of shadow, so the light has something to
                edge_l = ImageChops.subtract(_blob(far * 0.5, 2.0, eye=False, soft=0.2), halo)   # push against
                out = Image.composite(Image.new("RGB", im.size, (24, 20, 26)), out,
                                      edge_l.point(lambda x: int(x * a_l * 0.30)))
            if not dim:                                      # an eye keeps its dark middle, or it is only a bead
                pupil = im.convert("L").point(lambda x: 255 if x < 55 else 0)   # (a shadow wants that middle dark,
                core = ImageChops.subtract(core, pupil.filter(ImageFilter.GaussianBlur(1)).point(
                    lambda x: int(x * 0.55)))                    # so it keeps its core, but a hot eye burns through)
            if dim:
                for shape, col, k in ((spill, thrown, 0.35), (halo, thrown, 0.80), (core, hot, 0.95)):
                    out = Image.composite(Image.new("RGB", im.size, col), out,
                                          shape.point(lambda x: int(x * a_l * k)))
            else:
                black = Image.new("RGB", im.size, (0, 0, 0))
                for shape, col, k in ((spill, thrown, 0.30), (halo, thrown, 0.80)):
                    lay = Image.composite(Image.new("RGB", im.size, col), black,
                                          shape.point(lambda x: int(x * a_l * k)))
                    out = ImageChops.screen(out, lay)
                out = Image.composite(Image.new("RGB", im.size, hot), out,   # the aperture is painted, not screened:
                                      core.point(lambda x: int(x * a_l)))    # screening warm on warm only yellows it
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()
    except (OSError, ValueError):
        return data


def skin_tint(data: bytes, hue: float = 110, amount: float = 0.9, sat: float = 1.3, catch: float = 0.6) -> bytes:
    """Kept for older callers: the skin color part of touch_up()."""
    return touch_up(data, hue, amount, sat, catch)


def save_candidates(images: List[bytes], folder: Path, stem: str, ghost: float = 0.0) -> List[str]:
    if ghost > 0:
        images = [ghost_image(d, ghost) for d in images]
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9_.#!-]+", "_", stem).strip("_") or "portrait"
    paths = []
    for i, data in enumerate(images, 1):
        p = folder / f"{safe}_{stamp}_{i}.png"
        p.write_bytes(data)
        paths.append(str(p))
    return paths


# ------------------------------------------------------------------------------------------- PNG -> game BMP
def _png_rgb(data: bytes) -> Tuple[int, int, bytearray]:
    """(width, height, RGB bytes) of an 8-bit RGB / RGBA / gray PNG that is not interlaced. No Pillow needed."""
    import struct
    import zlib
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, w = 8, [], 0
    h = depth = ctype = inter = 0
    while pos + 8 <= len(data):
        n, typ = struct.unpack_from(">I4s", data, pos)
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b"IHDR":
            w, h, depth, ctype, _c, _f, inter = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    ch = {0: 1, 2: 3, 4: 2, 6: 4}.get(ctype, 0)
    if depth != 8 or not ch or inter:
        raise ValueError("this kind of PNG is not supported without Pillow (pip install pillow)")
    raw = zlib.decompress(b"".join(idat))
    stride = w * ch
    out = bytearray(w * h * 3)
    prev = bytearray(stride)
    for y in range(h):
        o = y * (stride + 1)
        f = raw[o]
        line = bytearray(raw[o + 1:o + 1 + stride])
        if f == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + (((line[i - ch] if i >= ch else 0) + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        row = y * w * 3
        if ch == 3:
            out[row:row + w * 3] = line
        elif ch == 4:
            out[row:row + w * 3:3], out[row + 1:row + w * 3:3], out[row + 2:row + w * 3:3] = line[0::4], line[1::4], line[2::4]
        else:                                                        # gray (+ alpha)
            g = line[0::ch]
            out[row:row + w * 3:3], out[row + 1:row + w * 3:3], out[row + 2:row + w * 3:3] = g, g, g
    return w, h, out


def _crop_box(sw: int, sh: int, width: int, height: int, zoom: float, top: float) -> Tuple[int, int, int, int]:
    """(left, top, crop width, crop height): the portrait's shape, `zoom` times closer, centered left to right.
    With zoom 1 the crop is taken from the middle; closer crops start `top` of the way down (heads sit high)."""
    zoom = max(1.0, float(zoom or 1))
    cw = min(sw, round(sh * width / height))
    ch = min(sh, round(cw * height / width))
    if zoom <= 1.0:
        return (sw - cw) // 2, (sh - ch) // 2, cw, ch
    cw, ch = max(width, round(cw / zoom)), max(height, round(ch / zoom))
    cw, ch = min(cw, sw), min(ch, sh)
    y = min(sh - ch, max(0, round(sh * max(0.0, float(top or 0)))))
    return (sw - cw) // 2, y, cw, ch


crop_box = _crop_box                                                 # public name for the same thing


def png_to_portrait_bmp(png_path: str, bmp_path: str, width: int, height: int, zoom: float = 1.0, top: float = 0.0) -> str:
    """Crop the picture to the portrait's shape (see _crop_box), shrink it to width x height and save it as a
    24-bit .bmp, the format the game uses. Uses Pillow when it is installed (sharper), plain Python otherwise."""
    import struct
    width, height = int(width), int(height)
    try:
        from PIL import Image
        im = Image.open(png_path).convert("RGB")
        sw, sh = im.size
        left, top_, cw, chh = _crop_box(sw, sh, width, height, zoom, top)
        im.crop((left, top_, left + cw, top_ + chh)).resize((width, height), Image.LANCZOS).save(bmp_path, "BMP")
        return bmp_path
    except ImportError:
        pass
    sw, sh, px = _png_rgb(Path(png_path).read_bytes())
    left, top_, cw, chh = _crop_box(sw, sh, width, height, zoom, top)
    xs = [left + cw * i // width for i in range(width + 1)]
    ys = [top_ + chh * j // height for j in range(height + 1)]
    pad = (4 - width * 3 % 4) % 4
    rows = []
    for j in range(height - 1, -1, -1):                              # BMP rows go bottom-up, pixels B G R
        y0, y1 = ys[j], max(ys[j] + 1, ys[j + 1])
        line = bytearray()
        for i in range(width):
            x0, x1 = xs[i], max(xs[i] + 1, xs[i + 1])
            r = g = b = 0
            for yy in range(y0, y1):
                seg = px[(yy * sw + x0) * 3:(yy * sw + x1) * 3]
                r += sum(seg[0::3])
                g += sum(seg[1::3])
                b += sum(seg[2::3])
            cnt = (y1 - y0) * (x1 - x0)
            line += bytes((b // cnt, g // cnt, r // cnt))
        rows.append(bytes(line) + b"\0" * pad)
    body = b"".join(rows)
    head = b"BM" + struct.pack("<IHHI", 54 + len(body), 0, 0, 54) + struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0,
                                                                             len(body), 2835, 2835, 0, 0)
    Path(bmp_path).write_bytes(head + body)
    return bmp_path


if __name__ == "__main__":                                           # quick try-out:  python portrait_generator.py "female elf" "adult female elf, cleric"
    s = load_settings()
    subj = sys.argv[1] if len(sys.argv) > 1 else "female elf"
    char = sys.argv[2] if len(sys.argv) > 2 else "adult female elf, pointed ears, cleric, priestly vestments"
    pr, ng = build_prompt(s, subj, char)
    print(pr, "\n\nNEGATIVE:", ng, "\n")
    try:
        got = Engine(s, print).generate(pr, ng, int(s.get("candidates", 2)))
        for q in save_candidates(got, HERE.parent / str(s.get("output_folder", "generated")) / "tryout", subj):
            print("saved", q)
    except GeneratorError as err:
        print("ERROR:", err)
