"""Face bank tools: tag the SFHQ pool, harvest the faces the bank is short of, re-tag the bank.

The bank (faces/human, faces/child) is drawn from the SFHQ dataset, and every bank face maps back to
its source by name: sfhq_00041.jpg -> SFHQ_pt1_00000041, sfhq4_00000039.jpg -> SFHQ_pt4_00000039.
The dataset ships a face-parsing segmentation map and a 110-point landmark set per face, and from
those a face can be measured rather than guessed at: hair color, hair length, skin tone, facial hair,
head size. Those measurements are what let bank_pick deal a face that already looks like the creature
instead of a random one the words then have to fight.

Run from the project root (the folder holding faces\\ and zip\\):

    python generator\\bank_tools.py tag-bank        # the faces already in the bank (~4 min)
    python generator\\bank_tools.py tag-pool        # every SFHQ face on disk (~1.6 h, resumable)
    python generator\\bank_tools.py report          # what the bank has and what it is short of
    python generator\\bank_tools.py harvest         # add the missing kinds from the pool
    python generator\\bank_tools.py harvest --dry   # ...without writing anything

tag-pool and harvest need zip\\ (the extracted dataset) still on disk. tag-bank and report do not,
once tag-bank has been run. Stop tag-pool whenever you like; it picks up where it left off.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import pickle
import random
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ZIP = ROOT / "zip"
SEG = ZIP / "segmentations" / "segmentations"
IMG = ZIP / "images" / "images"
LMK = ZIP / "landmarks" / "landmarks"
FEAT = ZIP / "pretrained_features" / "pretrained_features"
INDEX = ROOT / "faces" / "_index"
BANK_TAGS = INDEX / "bank_tags.json"
POOL_TAGS = INDEX / "pool_tags.json"
POOL_PART = INDEX / "pool"                                    # one json per block, so a stop costs nothing

FRAME = (656, 1024)                                           # the bank's own frame
FACE_AT = 40                                                  # the face's top edge in it
WORK = 256                                                    # everything is measured at this size

_FACE_EXT = (".jpg", ".jpeg", ".png", ".webp")


# ---------------------------------------------------------------- measuring

class _Safe(pickle.Unpickler):
    """The dataset's feature files are pickles, so only numpy's own array rebuilders are allowed."""

    OK = {("numpy.core.multiarray", "_reconstruct"), ("numpy", "ndarray"), ("numpy", "dtype"),
          ("numpy._core.multiarray", "_reconstruct")}

    def find_class(self, mod, name):                           # noqa: D102
        if (mod, name) in self.OK:
            return super().find_class(mod, name)
        raise pickle.UnpicklingError(f"blocked {mod}.{name}")


def source_of(filename: str) -> str | None:
    """The dataset name behind a bank file: sfhq_00041.jpg -> SFHQ_pt1_00000041."""
    m = re.match(r"sfhq(\d?)_(\d+)\.", str(filename))
    return f"SFHQ_pt{m.group(1) or '1'}_{int(m.group(2)):08d}" if m else None


def bank_name(src: str) -> str:
    """The bank file name for a dataset name, matching what is already in there."""
    m = re.match(r"SFHQ_pt(\d)_(\d+)$", src)
    return f"sfhq{m.group(1)}_{int(m.group(2)):08d}.jpg" if m else f"{src}.jpg"


def measure(src: str) -> dict:
    """Everything worth knowing about one dataset face, from its picture, its parsing map and its
    landmarks. Class numbers are the face-parsing ones: 1 skin, 4/5 eyes, 6 glasses, 10 nose,
    11-13 mouth, 17 hair, 18 hat. There is no beard class - facial hair is labelled skin - so a beard
    is found instead by the jaw being darker and rougher than the cheek above it."""
    seg = np.asarray(Image.open(SEG / f"{src}.png").resize((WORK, WORK), Image.NEAREST))
    im = Image.open(IMG / f"{src}.jpg")
    im.draft("RGB", (WORK, WORK))                              # a JPEG decoded small is far cheaper
    rgb = np.asarray(im.convert("RGB").resize((WORK, WORK)), dtype=np.float32)
    grey = rgb.mean(2)

    try:
        lm = np.load(LMK / f"{src}.npz", allow_pickle=False)["landmarks"] / 1024.0 * WORK
        x0, x1 = float(lm[:, 0].min()), float(lm[:, 0].max())
        top, chin = float(lm[:, 1].min()), float(lm[:, 1].max())
    except (OSError, KeyError, ValueError):
        x0, x1, top, chin = WORK * 0.16, WORK * 0.85, WORK * 0.03, WORK * 0.93

    hair, skin = seg == 17, seg == 1
    npx = seg.size
    nose_rows = np.where(seg == 10)[0]
    nose = int(np.median(nose_rows)) if nose_rows.size else WORK // 2
    eye_rows = np.where((seg == 4) | (seg == 5))[0]
    eyes = int(np.median(eye_rows)) if eye_rows.size else max(0, nose - 30)

    mid, half = 0.5 * (x0 + x1), max(4.0, (x1 - x0) * 0.5)
    xa, xb = int(mid - half * 0.60), int(mid + half * 0.60)
    jaw = (slice(int(nose + (chin - nose) * 0.25), int(min(WORK - 1, chin))), slice(xa, xb))
    cheek = (slice(min(eyes, nose - 1), nose), slice(xa, xb))
    jm, cm = seg[jaw] == 1, seg[cheek] == 1
    beard = None
    if jm.sum() >= 50 and cm.sum() >= 50:
        j, c = grey[jaw][jm], grey[cheek][cm]
        beard = round(float((c.mean() - j.mean()) + 2.0 * (j.std() - c.std())), 1)

    hair_rgb = rgb[hair].mean(0) if hair.any() else np.zeros(3)
    skin_rgb = rgb[skin].mean(0) if skin.any() else np.zeros(3)
    hi, lo = float(hair_rgb.max()), float(hair_rgb.min())

    return {
        "src": src,
        "hair": [round(float(v)) for v in hair_rgb],
        "skin": [round(float(v)) for v in skin_rgb],
        "hair_f": round(float(hair.sum() / npx), 4),
        "bz": beard,                                           # facial hair; above ~18 is something
        "gray": round(1.0 - (hi - lo) / (hi + 1e-6), 3),       # 1 = no color left in the hair
        "val": round(float(hair_rgb.mean()), 1),
        "below": round(float(hair[int(chin):, :].sum() / npx), 4),   # hair past the chin = long
        "hat": round(float((seg == 18).sum() / npx), 4),
        "glass": round(float((seg == 6).sum() / npx), 4),
        "lit": round(float(rgb.mean()), 1),
        "hh": round(float((chin - top) / WORK), 3),            # head height as a share of the frame
    }


def hair_color(tag: dict) -> str:
    """A measured hair color as a word, the same words the descriptions use."""
    r, g, b = [c / 255 for c in tag.get("hair") or (0, 0, 0)]
    hue, _, sat = colorsys.rgb_to_hls(r, g, b)
    hue *= 360
    if tag.get("gray", 0) > 0.72 and tag.get("val", 0) > 95:
        return "gray"
    if tag.get("val", 0) < 55:
        return "black"
    if 12 <= hue <= 45 and sat > 0.25 and tag.get("val", 0) > 95:
        return "blonde"
    if hue < 22 and sat > 0.30:
        return "red"
    return "brown"


# ---------------------------------------------------------------- tagging

def _bank_files() -> list[tuple[str, str]]:
    out = []
    for grp in ("human/male", "human/female", "child/male", "child/female"):
        d = ROOT / "faces" / grp
        if d.is_dir():
            out += [(grp, f.name) for f in sorted(d.iterdir())
                    if f.is_file() and f.suffix.lower() in _FACE_EXT]
    return out


def tag_bank(budget: float = 1e9) -> None:
    """Measure every face in the bank. Resumable; already-measured faces are left alone."""
    INDEX.mkdir(parents=True, exist_ok=True)
    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    jobs = _bank_files()
    start, new, bad = time.time(), 0, 0
    for grp, fn in jobs:
        key = f"{grp}/{fn}"
        if key in tags or time.time() - start > budget:
            continue
        src = source_of(fn)
        if not src or not (SEG / f"{src}.png").exists():
            tags[key] = {"src": None}
            bad += 1
            continue
        try:
            t = measure(src)
            t["grp"] = grp
            tags[key] = t
            new += 1
        except Exception as exc:                               # noqa: BLE001 - one bad face, not a stop
            tags[key] = {"src": src, "err": str(exc)[:80]}
            bad += 1
    BANK_TAGS.write_text(json.dumps(tags))
    left = sum(1 for g, f in jobs if f"{g}/{f}" not in tags)
    print(f"bank: +{new} measured, {bad} skipped, {len(tags)}/{len(jobs)} known, {left} left "
          f"({time.time() - start:.0f}s)")


def _pool_names() -> list[str]:
    cache = INDEX / "_pool_names.json"
    if cache.exists():
        return json.loads(cache.read_text())
    names = sorted(p.stem for p in SEG.iterdir() if p.suffix.lower() == ".png")
    INDEX.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(names))
    return names


def tag_pool(block: int = 2500, budget: float = 1e9) -> None:
    """Measure every SFHQ face on disk, in blocks, so stopping costs at most one block. Takes about
    an hour and a half for the full 215,000; leave it running and come back."""
    POOL_PART.mkdir(parents=True, exist_ok=True)
    names = _pool_names()
    nblk = (len(names) + block - 1) // block
    done = {int(p.stem.split("_")[1]) for p in POOL_PART.glob("blk_*.json")}
    start = time.time()
    for b in range(nblk):
        if b in done:
            continue
        if time.time() - start > budget:
            break
        rows = []
        for n in names[b * block:(b + 1) * block]:
            try:
                rows.append(measure(n))
            except Exception:                                  # noqa: BLE001
                pass
        (POOL_PART / f"blk_{b:04d}.json").write_text(json.dumps(rows))
        el = time.time() - start
        left = (nblk - b - 1) * el / max(1, b + 1 - len(done & set(range(b + 1))))
        print(f"  block {b + 1}/{nblk}  {len(rows)} faces  {el / 60:.1f} min in, "
              f"~{left / 60:.0f} min left", flush=True)
    rest = nblk - len({int(p.stem.split('_')[1]) for p in POOL_PART.glob('blk_*.json')})
    print(f"pool: {nblk - rest}/{nblk} blocks done" + ("" if rest else " - all measured"))
    if not rest:
        merge_pool()


def merge_pool() -> None:
    """Fold the blocks into one file and drop the big per-face CLIP vectors nobody needs twice."""
    rows = []
    for p in sorted(POOL_PART.glob("blk_*.json")):
        rows += json.loads(p.read_text())
    POOL_TAGS.write_text(json.dumps(rows))
    print(f"pool: {len(rows)} faces written to {POOL_TAGS.relative_to(ROOT)} "
          f"({POOL_TAGS.stat().st_size / 1e6:.0f} MB) - the blk_*.json files can go")


# ---------------------------------------------------------------- what the bank is short of

#: What a bank should hold for an Icewind Dale / Baldur's Gate cast, as a share of its group.
WANT = {
    "human/male": {"blonde": 0.14, "red": 0.07, "gray": 0.16, "long": 0.12, "beard": 0.30,
                   "dark": 0.18},
    "human/female": {"blonde": 0.14, "red": 0.09, "gray": 0.12, "long": 0.45, "dark": 0.14},
    "child/male": {"blonde": 0.18, "red": 0.08, "dark": 0.14},
    "child/female": {"blonde": 0.18, "red": 0.08, "long": 0.45, "dark": 0.14},
}
MIN_GROUP = {"child/male": 400, "child/female": 400}           # the child bank is far too small


def _is(tag: dict, kind: str) -> bool:
    if kind in ("blonde", "red", "gray", "black", "brown"):
        return hair_color(tag) == kind
    if kind == "long":
        return float(tag.get("below") or 0) >= 0.02
    if kind == "beard":
        return (tag.get("bz") or -99) > 25
    if kind == "dark":
        return float(np.mean(tag.get("skin") or [255])) < 110
    return False


def report(tags: dict | None = None) -> dict:
    """What each part of the bank holds, against what it should, and what is missing."""
    tags = tags if tags is not None else (json.loads(BANK_TAGS.read_text())
                                          if BANK_TAGS.exists() else {})
    if not tags:
        print("No bank tags yet - run: python generator\\bank_tools.py tag-bank")
        return {}
    need: dict[str, dict[str, int]] = {}
    for grp, wants in WANT.items():
        have = [v for v in tags.values() if v.get("grp") == grp and v.get("src")]
        n = len(have)
        target_n = max(n, MIN_GROUP.get(grp, 0))
        print(f"\n{grp}  {n} faces" + (f"  (want at least {target_n})" if target_n > n else ""))
        need[grp] = {}
        if target_n > n:
            need[grp]["_any"] = target_n - n
        for kind, share in sorted(wants.items()):
            got = sum(1 for t in have if _is(t, kind))
            want_n = int(round(share * target_n))
            gap = max(0, want_n - got)
            if gap:
                need[grp][kind] = gap
            flag = "  <- short" if gap else ""
            print(f"    {kind:7s} {got:5d} ({got / max(1, n) * 100:4.1f}%)   want ~{want_n:5d}{flag}")
    return need


# ---------------------------------------------------------------- harvesting

def to_bank_frame(src: str) -> Image.Image:
    """A dataset face turned into a bank face: the 1024 square shrunk to the frame's width and set
    40px down, the space below it a blurred, darkening continuation, and a soft vignette over the
    whole - which is how every face already in the bank is framed."""
    w, h = FRAME
    face = Image.open(IMG / f"{src}.jpg").convert("RGB").resize((w - 1, w - 1), Image.LANCZOS)
    out = Image.new("RGB", (w, h), (0, 0, 0))
    out.paste(face, (0, FACE_AT))
    bottom = FACE_AT + face.height
    if bottom < h:                                             # carry the picture down and let it fall dark
        tail = face.crop((0, face.height - 64, face.width, face.height))
        tail = tail.resize((face.width, h - bottom), Image.LANCZOS).filter(ImageFilter.GaussianBlur(22))
        arr = np.asarray(tail, dtype=np.float32)
        fade = np.linspace(1.0, 0.45, arr.shape[0], dtype=np.float32)[:, None, None]
        out.paste(Image.fromarray(np.clip(arr * fade, 0, 255).astype(np.uint8)), (0, bottom))
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    vig = np.clip(1.0 - 0.28 * np.clip(r - 0.55, 0, None) / 0.9, 0.55, 1.0)[:, :, None]
    return Image.fromarray(np.clip(np.asarray(out, dtype=np.float32) * vig, 0, 255).astype(np.uint8))


def _sex_guess(tag: dict) -> str:
    """Which shelf a pool face belongs on. The dataset carries no sex label, so it is read off the
    face the same way the bank's own split reads: long hair and no facial hair lean female, a jaw
    that is darker and rougher than the cheek leans male. Faces that are not clearly one are left
    alone - a wrong shelf is worse than a smaller harvest."""
    bz = tag.get("bz")
    long_ = float(tag.get("below") or 0)
    if bz is not None and bz > 30:
        return "male"
    if long_ >= 0.035 and (bz is None or bz < 6):
        return "female"
    if (bz is not None and bz < -4) and long_ < 0.004:
        return "male"
    return ""


def harvest(dry: bool = False, cap: int = 4000, seed: int = 0) -> None:
    """Copy the kinds of face the bank is short of out of the pool and into it."""
    if not POOL_TAGS.exists():
        print("No pool tags yet - run: python generator\\bank_tools.py tag-pool")
        return
    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    need = report(tags)
    taken = {v["src"] for v in tags.values() if v.get("src")}
    pool = [t for t in json.loads(POOL_TAGS.read_text()) if t.get("src") not in taken]
    print(f"\npool: {len(pool)} faces not already in the bank")

    rnd = random.Random(seed or None)
    rnd.shuffle(pool)
    picks: dict[str, list[dict]] = {g: [] for g in WANT}
    want_left = {g: dict(k) for g, k in need.items()}
    for t in pool:
        if sum(len(v) for v in picks.values()) >= cap:
            break
        child = False                                          # the pool carries no age; children are
        grp_sex = _sex_guess(t)                                # picked by hand, see the note below
        if not grp_sex or child:
            continue
        grp = f"human/{grp_sex}"
        left = want_left.get(grp) or {}
        for kind in list(left):
            if kind != "_any" and left[kind] > 0 and _is(t, kind):
                picks[grp].append(t)
                left[kind] -= 1
                break

    total = 0
    for grp, got in picks.items():
        if not got:
            continue
        d = ROOT / "faces" / grp
        kinds: dict[str, int] = {}
        for t in got:
            for k in WANT[grp]:
                if _is(t, k):
                    kinds[k] = kinds.get(k, 0) + 1
        print(f"  {grp}: +{len(got)}  (" + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) + ")")
        total += len(got)
        if dry:
            continue
        d.mkdir(parents=True, exist_ok=True)
        for t in got:
            to_bank_frame(t["src"]).save(d / bank_name(t["src"]), quality=93)
            tags[f"{grp}/{bank_name(t['src'])}"] = {**t, "grp": grp}
    if dry:
        print(f"\n{total} faces would be added. Run without --dry to write them.")
        return
    BANK_TAGS.write_text(json.dumps(tags))
    for p in (ROOT / "faces").glob("deck_*.json"):              # the decks name faces; reshuffle them
        p.write_text("[]")
    print(f"\n{total} faces added, decks reshuffled. Children are not harvested automatically - the "
          f"dataset carries no age, so pick those by eye.")


# ---------------------------------------------------------------- vectors (optional)

def vectors(group: str = "") -> None:
    """Keep the CLIP vector for each bank face, so 'another like this one' works later without the
    dataset. Only worth doing while zip\\pretrained_features is still on disk."""
    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    out = INDEX / "bank_vecs.npz"
    have = dict(np.load(out)) if out.exists() else {}
    n = 0
    for key, t in tags.items():
        if key in have or not t.get("src") or (group and not key.startswith(group)):
            continue
        p = FEAT / f"{t['src']}.pickle"
        if not p.exists():
            continue
        with p.open("rb") as fh:
            d = _Safe(fh).load()
        have[key] = np.asarray(d["CLIP_ViTL_14@336"], dtype=np.float16).ravel()
        n += 1
    np.savez(out, **have)
    print(f"vectors: +{n}, {len(have)} held ({out.stat().st_size / 1e6:.0f} MB)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["tag-bank", "tag-pool", "merge-pool", "report", "harvest",
                                     "vectors"])
    ap.add_argument("--dry", action="store_true", help="harvest: say what would be added, write nothing")
    ap.add_argument("--cap", type=int, default=4000, help="harvest: most faces to add at once")
    ap.add_argument("--minutes", type=float, default=0, help="tag-pool: stop after this long")
    a = ap.parse_args(argv)
    if a.what in ("tag-pool", "harvest", "vectors") and not ZIP.is_dir():
        print(f"{ZIP} is not there - that step needs the extracted dataset.")
        return 1
    {"tag-bank": lambda: tag_bank(),
     "tag-pool": lambda: tag_pool(budget=a.minutes * 60 if a.minutes else 1e9),
     "merge-pool": merge_pool,
     "report": lambda: report(),
     "harvest": lambda: harvest(dry=a.dry, cap=a.cap),
     "vectors": lambda: vectors()}[a.what]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
