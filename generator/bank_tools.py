"""Face bank tools: measure the SFHQ pool, sort it, harvest the faces the bank is short of.

Every face in faces\\ comes from the SFHQ dataset, and every one maps back to its source by name:
sfhq_00041.jpg -> SFHQ_pt1_00000041, sfhq4_00000039.jpg -> SFHQ_pt4_00000039. The dataset ships a
face-parsing map and a 110-point landmark set per face, so hair color and length, facial hair, skin
tone and head size can be measured rather than guessed at. Those measurements are what let bank_pick
deal a face that already looks like the creature instead of one the words then have to fight.

Two things the maps cannot say are whether a face is a man's or a child's. For those the bank sorts
itself: the 7,870 faces already filed by hand under human\\male, human\\female and child\\ are a
labelled set, and a classifier trained on their CLIP vectors reads a new face off the same way. Held
out, it is right about 98.4% of the time, and 100% of the time on the 90% it is confident about -
which is the only part harvest will touch.

Run from the project root (the folder holding faces\\ and zip\\):

    python generator\\bank_tools.py tag-bank       # measure the bank            (~4 min)
    python generator\\bank_tools.py vectors        # keep the bank's CLIP vectors (~1 min)
    python generator\\bank_tools.py tag-pool       # measure the dataset        (~1.6 h, resumable)
    python generator\\bank_tools.py vectors-pool   # the dataset's vectors      (~25 min, resumable)
    python generator\\bank_tools.py train          # fit the sorter from the bank
    python generator\\bank_tools.py report         # what the bank is short of
    python generator\\bank_tools.py harvest --dry --sheet   # see what would be added
    python generator\\bank_tools.py harvest        # add it

Everything needing zip\\ is marked below. Once harvest has run, zip\\ can go; faces\\_index is what
is worth keeping. Any step can be stopped and re-run - all of them pick up where they left off.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import pickle
import random
import re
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
POOL_PART = INDEX / "pool"
BANK_VECS = INDEX / "bank_vecs.npz"
POOL_VECS = INDEX / "pool_vecs.npz"
POOL_VPART = INDEX / "poolvec"
SORTER = INDEX / "sorter.npz"

FRAME = (656, 1024)                                           # the bank's own frame
FACE_AT = 40                                                  # the face's top edge in it
WORK = 256                                                    # everything is measured at this size
SEX_SURE = 1.0                                                # below this the face is left alone
KID_SURE = 1.5

_FACE_EXT = (".jpg", ".jpeg", ".png", ".webp")
_GROUPS = ("human/male", "human/female", "child/male", "child/female")


# ---------------------------------------------------------------- the dataset's own files

class _Safe(pickle.Unpickler):
    """The dataset's feature files are pickles, so only numpy's own array rebuilders are allowed."""

    OK = {("numpy.core.multiarray", "_reconstruct"), ("numpy", "ndarray"), ("numpy", "dtype"),
          ("numpy._core.multiarray", "_reconstruct")}

    def find_class(self, mod, name):                           # noqa: D102
        if (mod, name) in self.OK:
            return super().find_class(mod, name)
        raise pickle.UnpicklingError(f"blocked {mod}.{name}")


def _vector(src: str) -> np.ndarray | None:
    p = FEAT / f"{src}.pickle"
    if not p.exists():
        return None
    with p.open("rb") as fh:
        d = _Safe(fh).load()
    return np.asarray(d["CLIP_ViTL_14@336"], dtype=np.float16).ravel()


def source_of(filename: str) -> str | None:
    """The dataset name behind a bank file: sfhq_00041.jpg -> SFHQ_pt1_00000041."""
    m = re.match(r"sfhq(\d?)_(\d+)\.", str(filename))
    return f"SFHQ_pt{m.group(1) or '1'}_{int(m.group(2)):08d}" if m else None


def bank_name(src: str) -> str:
    """The bank file name for a dataset name. Harvested faces carry their part number, so they can
    always be told from the ones that were there before - which is how a harvest is undone."""
    m = re.match(r"SFHQ_pt(\d)_(\d+)$", src)
    return f"sfhq{m.group(1)}_{int(m.group(2)):08d}.jpg" if m else f"{src}.jpg"


# ---------------------------------------------------------------- measuring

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
        "bz": beard,                                           # facial hair; above ~25 is something
        "gray": round(1.0 - (hi - lo) / (hi + 1e-6), 3),       # 1 = no color left in the hair
        "val": round(float(hair_rgb.mean()), 1),
        "below": round(float(hair[int(chin):, :].sum() / npx), 4),   # hair past the chin = long
        "hat": round(float((seg == 18).sum() / npx), 4),
        "glass": round(float((seg == 6).sum() / npx), 4),
        "lit": round(float(rgb.mean()), 1),
        "hh": round(float((chin - top) / WORK), 3),            # head height as a share of the frame
    }


def hair_color(tag: dict) -> str:
    """A measured hair color as one of the words a description would use."""
    r, g, b = [c / 255 for c in (tag.get("hair") or (0, 0, 0))]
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


def too_modern(tag: dict) -> str:
    """Why a face does not belong in a medieval bank, or "" if it does. Dyed hair and spectacles are
    both measurable; makeup is not, which is what the preview sheet is for."""
    r, g, b = [c / 255 for c in (tag.get("hair") or (0, 0, 0))]
    hue, _, sat = colorsys.rgb_to_hls(r, g, b)
    hue *= 360
    if sat > 0.25 and not (hue <= 55 or hue >= 352):       # natural hair sits at 10-50 degrees;
        return "dyed hair"                                  # pink runs to 330, lilac to 280
    if float(tag.get("glass") or 0) > 0.0005:
        return "spectacles"
    if float(tag.get("hat") or 0) > 0.0015:
        return "hat"
    return ""


#: The 97th percentile of the faces already in the bank, measured the same way. A face past any of
#: these is painted more heavily than all but 3% of the ones chosen by hand.
MODERN_CUT = {"lip": 0.30, "lipred": 40.0, "eye": 33.0}


def modern_face(src: str) -> str:
    """Why a face looks like a photograph from this century, or "" if it does not. Lipstick shows as
    lips far more saturated and far redder than the skin; shadow and liner as a ring around the eye
    darker than the cheek below it. Neither is in the parsing map, so both are measured here - and
    only on the faces harvest is actually considering, which is a few thousand rather than 200,000."""
    try:
        seg = np.asarray(Image.open(SEG / f"{src}.png").resize((WORK, WORK), Image.NEAREST))
        im = Image.open(IMG / f"{src}.jpg")
        im.draft("RGB", (WORK, WORK))
        rgb = np.asarray(im.convert("RGB").resize((WORK, WORK)), dtype=np.float32)
    except Exception:                                          # noqa: BLE001
        return ""
    skin = seg == 1
    if skin.sum() < 200:
        return ""
    sk = rgb[skin]
    sat = lambda a: ((a.max(1) - a.min(1)) / (a.max(1) + 1e-6)).mean()    # noqa: E731
    red = lambda a: (a[:, 0] - a[:, 1:].mean(1)).mean()                   # noqa: E731
    lips = (seg == 12) | (seg == 13)
    if lips.sum() > 40:
        lp = rgb[lips]
        if float(sat(lp) - sat(sk)) > MODERN_CUT["lip"]:
            return "lipstick"
        if float(red(lp) - red(sk)) > MODERN_CUT["lipred"]:
            return "lipstick"
    eye = (seg == 4) | (seg == 5)
    if eye.sum() > 20:
        ys, xs = np.where(eye)
        pad = int((xs.max() - xs.min()) * 0.22) + 2
        ring = np.zeros_like(eye)
        ring[max(0, ys.min() - pad):min(WORK, ys.max() + pad),
             max(0, xs.min() - pad):min(WORK, xs.max() + pad)] = True
        ring &= skin
        nose = np.where(seg == 10)[0]
        ny = int(np.median(nose)) if nose.size else int(ys.max()) + 20
        cheek = np.zeros_like(eye)
        cheek[ny:min(WORK, ny + 28), :] = True
        cheek &= skin
        if ring.sum() > 60 and cheek.sum() > 60:
            if float(rgb[cheek].mean() - rgb[ring].mean()) > MODERN_CUT["eye"]:
                return "eye makeup"
    return ""


# ---------------------------------------------------------------- tagging

def _bank_files() -> list[tuple[str, str]]:
    out = []
    for grp in _GROUPS:
        d = ROOT / "faces" / grp
        if d.is_dir():
            out += [(grp, f.name) for f in sorted(d.iterdir())
                    if f.is_file() and f.suffix.lower() in _FACE_EXT]
    return out


def tag_bank() -> None:
    """Measure every face in the bank. Already-measured faces are left alone. Needs zip\\."""
    INDEX.mkdir(parents=True, exist_ok=True)
    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    jobs = _bank_files()
    start, new, bad = time.time(), 0, 0
    for grp, fn in jobs:
        key = f"{grp}/{fn}"
        if key in tags:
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
    print(f"bank: +{new} measured, {bad} skipped, {len(tags)}/{len(jobs)} known "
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
    """Measure every SFHQ face on disk, in blocks, so stopping costs at most one block. Needs zip\\."""
    POOL_PART.mkdir(parents=True, exist_ok=True)
    names = _pool_names()
    nblk = (len(names) + block - 1) // block
    done = {int(p.stem.split("_")[1]) for p in POOL_PART.glob("blk_*.json")}
    start, ran = time.time(), 0
    for b in range(nblk):
        if b in done or time.time() - start > budget:
            continue
        rows = []
        for n in names[b * block:(b + 1) * block]:
            try:
                rows.append(measure(n))
            except Exception:                                  # noqa: BLE001
                pass
        (POOL_PART / f"blk_{b:04d}.json").write_text(json.dumps(rows))
        ran += 1
        el = time.time() - start
        left = (nblk - len(done) - ran) * el / max(1, ran)
        print(f"  block {b + 1}/{nblk}  {len(rows)} faces  {el / 60:.1f} min in, "
              f"~{left / 60:.0f} min left", flush=True)
    rest = nblk - len({int(p.stem.split('_')[1]) for p in POOL_PART.glob('blk_*.json')})
    print(f"pool: {nblk - rest}/{nblk} blocks measured" + ("" if rest else " - all done"))
    if not rest:
        merge_pool()


def merge_pool() -> None:
    rows = []
    for p in sorted(POOL_PART.glob("blk_*.json")):
        rows += json.loads(p.read_text())
    POOL_TAGS.write_text(json.dumps(rows))
    print(f"pool: {len(rows)} faces -> {POOL_TAGS.name} ({POOL_TAGS.stat().st_size / 1e6:.0f} MB); "
          f"the {POOL_PART.name}\\ blocks can go")


# ---------------------------------------------------------------- vectors

def vectors() -> None:
    """Keep the CLIP vector for each bank face: the sorter is trained on these, and 'another like
    this one' still works once the dataset is gone. Needs zip\\."""
    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    have = dict(np.load(BANK_VECS)) if BANK_VECS.exists() else {}
    n = 0
    for key, t in tags.items():
        if key in have or not t.get("src"):
            continue
        v = _vector(t["src"])
        if v is not None:
            have[key] = v
            n += 1
    np.savez(BANK_VECS, **have)
    print(f"bank vectors: +{n}, {len(have)} held ({BANK_VECS.stat().st_size / 1e6:.0f} MB)")


def vectors_pool(block: int = 10000, budget: float = 1e9) -> None:
    """The dataset's own CLIP vectors, which is what the sorter reads a new face off. About 25
    minutes for the full set; stop and re-run as you like. Needs zip\\."""
    POOL_VPART.mkdir(parents=True, exist_ok=True)
    names = _pool_names()
    nblk = (len(names) + block - 1) // block
    done = {int(p.stem.split("_")[1]) for p in POOL_VPART.glob("blk_*.npz")}
    start, ran = time.time(), 0
    for b in range(nblk):
        if b in done or time.time() - start > budget:
            continue
        chunk = names[b * block:(b + 1) * block]
        keep, got = [], []
        for n in chunk:
            v = _vector(n)
            if v is not None:
                keep.append(n)
                got.append(v)
        np.savez(POOL_VPART / f"blk_{b:04d}.npz", v=np.stack(got), n=np.array(keep))
        ran += 1
        el = time.time() - start
        print(f"  block {b + 1}/{nblk}  {len(keep)} vectors  {el / 60:.1f} min in, "
              f"~{(nblk - len(done) - ran) * el / max(1, ran) / 60:.0f} min left", flush=True)
    rest = nblk - len({int(p.stem.split('_')[1]) for p in POOL_VPART.glob('blk_*.npz')})
    print(f"pool vectors: {nblk - rest}/{nblk} blocks" + ("" if rest else " - all done"))
    if not rest:
        vs, ns = [], []
        for p in sorted(POOL_VPART.glob("blk_*.npz")):
            d = np.load(p)
            vs.append(d["v"])
            ns.append(d["n"])
        np.savez(POOL_VECS, v=np.concatenate(vs), n=np.concatenate(ns))
        print(f"pool vectors -> {POOL_VECS.name} ({POOL_VECS.stat().st_size / 1e6:.0f} MB); "
              f"the {POOL_VPART.name}\\ blocks can go")


# ---------------------------------------------------------------- the sorter

def _logreg(x: np.ndarray, y: np.ndarray, epochs: int = 400, lr: float = 4.0,
            l2: float = 1e-3, pos_weight: float = 1.0) -> tuple[np.ndarray, float]:
    w = np.zeros(x.shape[1], dtype=np.float32)
    b = 0.0
    wt = np.where(y > 0, pos_weight, 1.0).astype(np.float32)
    wt /= wt.mean()
    for _ in range(epochs):
        p = 1.0 / (1.0 + np.exp(-(x @ w + b)))
        g = wt * (p - y) / len(y)
        w -= lr * (x.T @ g + l2 * w)
        b -= lr * float(g.sum())
    return w, b


def _unit(v: np.ndarray) -> np.ndarray:
    v = v.astype(np.float32)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-8)


def train() -> None:
    """Fit man-or-woman and child-or-grown from the faces already filed by hand, and say how well
    they do on faces they were not shown. No dataset needed - just the bank's own vectors."""
    if not BANK_VECS.exists():
        print("No bank vectors - run: vectors")
        return
    d = np.load(BANK_VECS)
    keys = list(d.keys())
    x = _unit(np.stack([d[k] for k in keys]))
    sex = np.array([1.0 if "/male/" in k else 0.0 for k in keys], dtype=np.float32)
    kid = np.array([1.0 if k.startswith("child/") else 0.0 for k in keys], dtype=np.float32)

    rng = np.random.default_rng(0)
    idx = rng.permutation(len(keys))
    te, tr = idx[::5], np.setdiff1d(idx, idx[::5])
    w, b = _logreg(x[tr], sex[tr])
    z = x[te] @ w + b
    sure = np.abs(z) >= SEX_SURE
    print(f"man or woman: {( (z > 0) == (sex[te] > 0)).mean() * 100:.1f}% right over all; "
          f"{((z[sure] > 0) == (sex[te][sure] > 0)).mean() * 100:.1f}% over the "
          f"{sure.mean() * 100:.0f}% it is sure of")
    wk, bk = _logreg(x[tr], kid[tr], pos_weight=30.0)
    zk = x[te] @ wk + bk
    p = zk > KID_SURE
    tp = int((p & (kid[te] > 0)).sum())
    print(f"child or grown: found {tp} of {int((kid[te] > 0).sum())} children, "
          f"{int((p & (kid[te] == 0)).sum())} grown faces wrongly called children")

    w, b = _logreg(x, sex)                                     # refit on everything, for real use
    wk, bk = _logreg(x, kid, pos_weight=30.0)
    wt = bt = None
    if POOL_VECS.exists():                                     # what the hand-picking itself liked
        pv = np.load(POOL_VECS)
        pp = _unit(pv["v"])
        names = [str(n) for n in pv["n"]]
        inb = {k.split("/")[-1] for k in keys}
        inb = {source_of(n) for n in inb}
        zz = pp @ w + b
        grown = np.abs(zz) >= SEX_SURE
        pos = np.array([i for i, n in enumerate(names) if grown[i] and n in inb])
        neg = np.array([i for i, n in enumerate(names) if grown[i] and n not in inb])
        if len(pos) > 200 and len(neg) > 200:
            neg = rng.choice(neg, size=min(len(neg), 4 * len(pos)), replace=False)
            xa = np.concatenate([pp[pos], pp[neg]])
            ya = np.concatenate([np.ones(len(pos)), np.zeros(len(neg))]).astype(np.float32)
            i2 = rng.permutation(len(ya))
            t2, r2 = i2[::5], np.setdiff1d(i2, i2[::5])
            wt, bt = _logreg(xa[r2], ya[r2], pos_weight=4.0)
            acc = ((xa[t2] @ wt + bt > 0) == (ya[t2] > 0)).mean()
            print(f"your taste (faces you kept vs ones you passed): {acc * 100:.0f}% - a weak signal, "
                  f"used only to order what harvest looks at first")
            wt, bt = _logreg(xa, ya, pos_weight=4.0)
    out = dict(w=w, b=np.array([b]), wk=wk, bk=np.array([bk]))
    if wt is not None:
        out.update(wt=wt, bt=np.array([bt]))
    np.savez(SORTER, **out)
    print(f"sorter saved ({SORTER.name})")


def _sorter():
    if not SORTER.exists():
        return None
    d = np.load(SORTER)
    return (d["w"], float(d["b"][0]), d["wk"], float(d["bk"][0]),
            d["wt"] if "wt" in d else None, float(d["bt"][0]) if "bt" in d else 0.0)


# ---------------------------------------------------------------- what the bank is short of

#: What a bank should hold for an Icewind Dale / Baldur's Gate cast, as a share of its group.
WANT = {
    "human/male": {"blonde": 0.14, "red": 0.07, "gray": 0.16, "long": 0.12, "beard": 0.30,
                   "dark": 0.18},
    "human/female": {"blonde": 0.14, "red": 0.09, "gray": 0.12, "long": 0.45, "dark": 0.14},
    "child/male": {"blonde": 0.18, "red": 0.08, "dark": 0.14},
    "child/female": {"blonde": 0.18, "red": 0.08, "long": 0.45, "dark": 0.14},
}
MIN_GROUP = {"child/male": 400, "child/female": 400}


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


def report(tags: dict | None = None, quiet: bool = False) -> dict:
    tags = tags if tags is not None else (json.loads(BANK_TAGS.read_text())
                                          if BANK_TAGS.exists() else {})
    if not tags:
        print("No bank tags yet - run: tag-bank")
        return {}
    need: dict[str, dict[str, int]] = {}
    for grp, wants in WANT.items():
        have = [v for v in tags.values() if v.get("grp") == grp and v.get("src")]
        n = len(have)
        target = max(n, MIN_GROUP.get(grp, 0))
        if not quiet:
            print(f"\n{grp}  {n} faces" + (f"  (want at least {target})" if target > n else ""))
        need[grp] = {}
        if target > n:
            need[grp]["_any"] = target - n
        for kind, share in sorted(wants.items()):
            got = sum(1 for t in have if _is(t, kind))
            want_n = int(round(share * target))
            gap = max(0, want_n - got)
            if gap:
                need[grp][kind] = gap
            if not quiet:
                print(f"    {kind:7s} {got:5d} ({got / max(1, n) * 100:4.1f}%)   want ~{want_n:5d}"
                      f"{'  <- short' if gap else ''}")
    return need


# ---------------------------------------------------------------- harvesting

def to_bank_frame(src: str) -> Image.Image:
    """A dataset face framed the way every face already in the bank is framed: the 1024 square shrunk
    to the frame's width and set 40px down, the space below it a blurred, darkening continuation,
    and a soft vignette over the whole."""
    w, h = FRAME
    face = Image.open(IMG / f"{src}.jpg").convert("RGB").resize((w - 1, w - 1), Image.LANCZOS)
    out = Image.new("RGB", (w, h), (0, 0, 0))
    out.paste(face, (0, FACE_AT))
    bottom = FACE_AT + face.height
    if bottom < h:
        tail = face.crop((0, face.height - 64, face.width, face.height))
        tail = tail.resize((face.width, h - bottom), Image.LANCZOS).filter(ImageFilter.GaussianBlur(22))
        arr = np.asarray(tail, dtype=np.float32)
        fade = np.linspace(1.0, 0.45, arr.shape[0], dtype=np.float32)[:, None, None]
        out.paste(Image.fromarray(np.clip(arr * fade, 0, 255).astype(np.uint8)), (0, bottom))
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    vig = np.clip(1.0 - 0.28 * np.clip(r - 0.55, 0, None) / 0.9, 0.55, 1.0)[:, :, None]
    return Image.fromarray(np.clip(np.asarray(out, dtype=np.float32) * vig, 0, 255).astype(np.uint8))


def _sheet(grp: str, picked: list[dict], many: int = 24) -> Path | None:
    tiles = []
    for t in picked[:many]:
        im = Image.open(IMG / f"{t['src']}.jpg").convert("RGB")
        im.thumbnail((150, 150))
        tiles.append(im)
    if not tiles:
        return None
    cols = 8
    w, h = max(i.width for i in tiles), max(i.height for i in tiles)
    out = Image.new("RGB", (cols * w, ((len(tiles) + cols - 1) // cols) * h), "white")
    for i, im in enumerate(tiles):
        out.paste(im, ((i % cols) * w, (i // cols) * h))
    d = ROOT / "temp"
    d.mkdir(exist_ok=True)
    f = d / f"harvest_{grp.replace('/', '_')}.png"
    out.save(f)
    return f


def harvest(dry: bool = False, cap: int = 6000, seed: int = 20261203, sheet: bool = False,
            parts: str = "pt1", strict: bool = False, only: str = "") -> None:
    """Copy the kinds of face the bank is short of out of the pool and into it. Needs zip\\.

    pt1 is where the bank was hand-picked from and is the cleaner part, but it holds almost no
    children - 88 in 89,785. Those have to come from pt4:

        harvest --parts pt1                      the grown faces
        harvest --parts pt4 --only child         the children
    """
    if strict:                                                 # the 90th percentile, not the 97th
        MODERN_CUT.update(lip=0.23, lipred=32.0, eye=26.0)
    if not POOL_TAGS.exists():
        print("No pool tags - run: tag-pool")
        return
    sorter = _sorter()
    if not sorter or not POOL_VECS.exists():
        print("No sorter or no pool vectors - run: vectors, vectors-pool, train.\n"
              "Without them a face cannot be told man from woman, and harvest will not guess.")
        return
    w, b, wk, bk, wt, bt = sorter
    pv = np.load(POOL_VECS)
    zs = _unit(pv["v"]) @ w + b                                # + is a man
    zk = _unit(pv["v"]) @ wk + bk                              # + is a child
    where = {str(n): i for i, n in enumerate(pv["n"])}

    tags = json.loads(BANK_TAGS.read_text()) if BANK_TAGS.exists() else {}
    need = report(tags)
    if only:
        need = {g: v for g, v in need.items() if g.startswith(only)}
        if not need:
            print(f"\nnothing short under {only}")
            return
    taken = {v["src"] for v in tags.values() if v.get("src")}
    want_parts = tuple(p.strip() for p in parts.split(",") if p.strip())
    pool = [t for t in json.loads(POOL_TAGS.read_text())
            if t.get("src") not in taken and any(p in t["src"] for p in want_parts)]
    print(f"\npool: {len(pool)} faces in {'/'.join(want_parts)} not already in the bank")

    rnd = random.Random(seed)                                  # fixed, so --dry shows the real pick
    rnd.shuffle(pool)
    if wt is not None:                                         # look first at the half most like the
        zt = _unit(pv["v"]) @ wt + bt                          # faces that were chosen by hand
        mid = float(np.median(zt))                             # once, not once per face
        keep = set(np.asarray(pv["n"])[zt >= mid].tolist())
        liked = [t for t in pool if t["src"] in keep]
        pool = liked + [t for t in pool if t["src"] not in keep]
        print(f"  {len(liked)} of them are in the half most like your own picks; those come first")
    picks: dict[str, list[dict]] = {g: [] for g in WANT}
    left = {g: dict(k) for g, k in need.items()}
    turned: dict[str, int] = {}

    def no(why: str) -> None:
        turned[why] = turned.get(why, 0) + 1

    for t in pool:
        if sum(len(v) for v in picks.values()) >= cap:
            break
        bad = too_modern(t)
        if bad:
            no(bad)
            continue
        i = where.get(t["src"])
        if i is None:
            no("no vector")
            continue
        child = bool(zk[i] > KID_SURE)
        if abs(zs[i]) < SEX_SURE:
            no("man or woman unclear")
            continue
        grp = f"{'child' if child else 'human'}/{'male' if zs[i] > 0 else 'female'}"
        quota = left.get(grp) or {}
        if not any(k != "_any" and quota.get(k, 0) > 0 and _is(t, k) for k in quota) \
                and quota.get("_any", 0) <= 0:
            continue                                           # nothing it could fill: do not measure
        bad = modern_face(t["src"])                            # the slow look, only on real candidates
        if bad:
            no(bad)
            continue
        for kind in list(quota):
            if kind != "_any" and quota[kind] > 0 and _is(t, kind):
                picks[grp].append(t)
                quota[kind] -= 1
                break
        else:
            if quota.get("_any", 0) > 0:                       # the child bank just needs more faces
                picks[grp].append(t)
                quota["_any"] -= 1

    if turned:
        print("  passed over: " + ", ".join(f"{v} {k}" for k, v in
                                            sorted(turned.items(), key=lambda x: -x[1])))
    total = 0
    for grp, got in picks.items():
        if not got:
            continue
        kinds: dict[str, int] = {}
        for t in got:
            for k in WANT[grp]:
                if _is(t, k):
                    kinds[k] = kinds.get(k, 0) + 1
        print(f"  {grp}: +{len(got)}  (" + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))
              + ")")
        total += len(got)
        if sheet:
            f = _sheet(grp, got)
            if f:
                print(f"       preview: {f.relative_to(ROOT)}")
        if dry:
            continue
        d = ROOT / "faces" / grp
        d.mkdir(parents=True, exist_ok=True)
        for t in got:
            to_bank_frame(t["src"]).save(d / bank_name(t["src"]), quality=93)
            tags[f"{grp}/{bank_name(t['src'])}"] = {**t, "grp": grp}
    if dry:
        print(f"\n{total} faces would be added. Look at the previews first, then run without --dry.")
        return
    BANK_TAGS.write_text(json.dumps(tags))
    for p in (ROOT / "faces").glob("deck_*.json"):
        p.write_text("[]")
    print(f"\n{total} faces added, decks reshuffled. Every one is named sfhqN_... with its part "
          f"number, so a harvest can be undone by deleting those and leaving the sfhq_... ones.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["tag-bank", "tag-pool", "merge-pool", "vectors",
                                     "vectors-pool", "train", "report", "harvest"])
    ap.add_argument("--dry", action="store_true", help="harvest: say what would be added, write nothing")
    ap.add_argument("--sheet", action="store_true", help="harvest: write preview sheets to temp\\")
    ap.add_argument("--cap", type=int, default=6000, help="harvest: most faces to add at once")
    ap.add_argument("--parts", default="pt1",
                    help="harvest: which dataset parts to take from (pt1, pt4, or pt1,pt4)")
    ap.add_argument("--strict", action="store_true",
                    help="harvest: turn away any face more painted than 90%% of the bank, not 97%%")
    ap.add_argument("--only", default="",
                    help="harvest: fill only these groups, e.g. child or human/male")
    ap.add_argument("--minutes", type=float, default=0, help="tag-pool/vectors-pool: stop after this long")
    a = ap.parse_args(argv)
    needs_zip = {"tag-bank", "tag-pool", "vectors", "vectors-pool", "harvest"}
    if a.what in needs_zip and not ZIP.is_dir():
        print(f"{ZIP} is not there - that step needs the extracted dataset.")
        return 1
    {"tag-bank": tag_bank,
     "tag-pool": lambda: tag_pool(budget=a.minutes * 60 if a.minutes else 1e9),
     "merge-pool": merge_pool,
     "vectors": vectors,
     "vectors-pool": lambda: vectors_pool(budget=a.minutes * 60 if a.minutes else 1e9),
     "train": train,
     "report": lambda: report(),
     "harvest": lambda: harvest(dry=a.dry, cap=a.cap, sheet=a.sheet, parts=a.parts,
                                strict=a.strict, only=a.only)}[a.what]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
