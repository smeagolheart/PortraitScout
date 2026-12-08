#!/usr/bin/env python3
"""
test_portrait_scout.py
Checks the parts of Portrait Scout that run without a game folder, a window or an image engine.
Run it from anywhere:  python test_portrait_scout.py

Covered: the .CRE struct offsets and the two readers that use them, the WeiDU .d
parser, text normalizing, the color words a creature's palette turns into, the
mod-export helpers, and cutting any picture down to a game portrait.
"""
import os, re, struct, sys, tempfile, unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "generator"))
import portrait_scout as ps
import portrait_generator as pg

# ---------------------------------------------------------------- CRE constants
class TestCreConstants(unittest.TestCase):
    def test_values_match_old_literals(self):
        self.assertEqual(ps.CRE_SIZE,           0x2D4)
        self.assertEqual(ps.CRE_NAME_LONG,       8)
        self.assertEqual(ps.CRE_NAME_SHORT,     12)
        self.assertEqual(ps.CRE_ANIM,           0x28)
        self.assertEqual(ps.CRE_COLOR_RGB,      0x2C)
        self.assertEqual(ps.CRE_PORTRAIT_SMALL, 0x34)
        self.assertEqual(ps.CRE_PORTRAIT_LARGE, 0x3C)
        self.assertEqual(ps.CRE_RACE,           0x272)
        self.assertEqual(ps.CRE_CLASS,          0x273)
        self.assertEqual(ps.CRE_SEX,            0x275)
        self.assertEqual(ps.CRE_DIALOG,         0x2CC)
        self.assertEqual(ps.CRE_DV,             0x280)
        self.assertEqual(ps.CRE_SCRIPTS,        (0x248, 0x250, 0x258, 0x260, 0x268))

def _make_cre(long_name=1, short_name=2, anim=3,
              small_port="SML1", large_port="LGE1",
              race=1, cls=2, sex=1, dialog="MYDLG") -> bytes:
    b = bytearray(ps.CRE_SIZE)
    b[:8] = b"CRE " + b"V1.0"
    struct.pack_into("<i", b, ps.CRE_NAME_LONG,   long_name)
    struct.pack_into("<i", b, ps.CRE_NAME_SHORT,  short_name)
    struct.pack_into("<I", b, ps.CRE_ANIM,        anim)
    b[ps.CRE_COLOR_RGB: ps.CRE_COLOR_RGB+7] = bytes([1,2,3,4,5,6,7])
    b[ps.CRE_PORTRAIT_SMALL: ps.CRE_PORTRAIT_SMALL+4] = small_port.encode()
    b[ps.CRE_PORTRAIT_LARGE: ps.CRE_PORTRAIT_LARGE+4] = large_port.encode()
    b[ps.CRE_SCRIPTS[0]: ps.CRE_SCRIPTS[0]+4] = b"DEFT"
    b[ps.CRE_RACE]   = race
    b[ps.CRE_CLASS]  = cls
    b[ps.CRE_SEX]    = sex
    b[ps.CRE_DIALOG: ps.CRE_DIALOG+4] = dialog.encode()
    return bytes(b)

class TestReadModCre(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.NamedTemporaryFile(suffix=".cre", delete=False) as f:
            f.write(_make_cre()); path = f.name
        try:
            r = ps.read_mod_cre(path)
            self.assertIsNotNone(r)
            self.assertEqual(r["long"],   1)
            self.assertEqual(r["anim"],   3)
            self.assertEqual(r["race"],   1)
            self.assertEqual(r["sex"],    1)
            self.assertEqual(r["small"],  "SML1")
            self.assertEqual(r["large"],  "LGE1")
            self.assertEqual(r["dialog"], "MYDLG")
            self.assertIn("DEFT", r["scripts"])
        finally:
            os.unlink(path)

    def test_bad_header_returns_none(self):
        with tempfile.NamedTemporaryFile(suffix=".cre", delete=False) as f:
            f.write(b"NOT A CRE FILE"); path = f.name
        try:
            self.assertIsNone(ps.read_mod_cre(path))
        finally:
            os.unlink(path)


# ---------------------------------------------------------------- export helpers
class TestExportHelpers(unittest.TestCase):
    def test_safe_name(self):
        self.assertEqual(ps._safe_name("My Set"),  "My_Set")
        self.assertEqual(ps._safe_name("a/b\\c"),  "a_b_c")
        self.assertEqual(ps._safe_name("ok!name"), "ok!name")
        self.assertEqual(ps._safe_name(""),        "set")

    def test_read_set(self):
        import shutil
        d = Path(tempfile.mkdtemp())
        try:
            p = d / "portraits.txt"
            p.write_text(
                "# set: My Set\n"
                "# component: 3\n"
                "SKIEL\tSKIEL\t\t\n"
                "\n"
                "# comment\n",
                encoding="utf-8")
            title, comp, rows = ps._read_set(p)
            self.assertEqual(title, "My Set")
            self.assertEqual(comp, 3)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][:2], ["SKIEL", "SKIEL"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- normalize
class TestNormalize(unittest.TestCase):
    def test_collapses_whitespace_and_casefolds(self):
        self.assertEqual(ps.normalize("  Hello   WORLD  "), "hello world")
        self.assertEqual(ps.normalize("a\n\tb"), "a b")

    def test_nonbreaking_space(self):
        self.assertEqual(ps.normalize("a\u00a0b"), "a b")


# ---------------------------------------------------------------- _rgb_word
class TestRgbWord(unittest.TestCase):
    def test_black(self):
        self.assertEqual(ps._rgb_word((0, 0, 0)), "black")

    def test_white(self):
        self.assertEqual(ps._rgb_word((255, 255, 255)), "white")

    def test_pure_red(self):
        self.assertEqual(ps._rgb_word((255, 0, 0)), "red")

    def test_skin_fair(self):
        self.assertEqual(ps._rgb_word((255, 255, 255), "skin"), "fair skin")

    def test_skin_charcoal(self):
        self.assertIn("charcoal-gray skin", ps._rgb_word((10, 10, 10), "skin"))

    def test_hair_black_and_white(self):
        self.assertEqual(ps._rgb_word((0,   0,   0),   "hair"), "black hair")
        self.assertEqual(ps._rgb_word((255, 255, 255), "hair"), "white hair")

    def test_hair_dark_brown(self):
        self.assertEqual(ps._rgb_word((139, 90, 43), "hair"), "dark brown hair")


# ---------------------------------------------------------------- parse_d
class TestParseD(unittest.TestCase):
    # WeiDU .d: SAY text [SND] = ; SAY @num =
    D = """BEGIN ~MYDLG~
SAY
~Hello~
[SND1]
=
SAY
@100
=
END
"""

    def test_npc_lines(self):
        lines, _ = ps.parse_d(self.D)
        # first line: text "Hello", sound "SND1"
        self.assertIn(("MYDLG", "text", "Hello", "SND1"), lines)
        # second line: @-reference 100, no sound
        self.assertIn(("MYDLG", "@",    "100",  ""),      lines)
        self.assertEqual(len(lines), 2)

    def test_no_setdlg(self):
        _, setdlg = ps.parse_d(self.D)
        self.assertEqual(setdlg, [])


# ---------------------------------------------------------------- to_portrait_bmp
class TestToPortraitBmp(unittest.TestCase):
    def test_roundtrip(self):
        w, h = 120, 200
        pad  = (4 - (w * 3) % 4) % 4
        row  = w * 3 + pad
        data = bytearray(row * h)
        for y in range(h):
            for x in range(w):
                o = y * row + x * 3
                data[o]     = (x * 2) % 256
                data[o + 1] = (y) % 256
                data[o + 2] = 128
        bmp = (b"BM"
               + struct.pack("<IHHI", 54 + len(data), 0, 0, 54)
               + struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(data), 2835, 2835, 0, 0)
               + bytes(data))
        src = Path(tempfile.gettempdir()) / f"_ps_t_src_{os.getpid()}.bmp"
        dst = Path(tempfile.gettempdir()) / f"_ps_t_dst_{os.getpid()}.bmp"
        try:
            src.write_bytes(bmp)
            out = ps.to_portrait_bmp(str(src), str(dst), 210, 330)
            self.assertEqual(out, str(dst))
            ob = dst.read_bytes()
            self.assertEqual(ob[:2], b"BM")
            ow, oh = struct.unpack_from("<ii", ob, 18)
            self.assertEqual(abs(ow), 210)
            self.assertEqual(abs(oh), 330)
            self.assertEqual(struct.unpack_from("<H", ob, 28)[0], 24)
        finally:
            src.unlink(missing_ok=True)
            dst.unlink(missing_ok=True)


    def test_same_race(self):
        """Race words from the creature file, the sprite and the dropdown all spelled differently."""
        self.assertTrue(ps.same_race("Half-Elf", "half elf"))
        self.assertTrue(ps.same_race("Drow", "drow"))
        self.assertTrue(ps.same_race("NO_RACE", "no race"))
        self.assertTrue(ps.same_race("  Dwarf ", "dwarf"))
        self.assertFalse(ps.same_race("Elf", "Half-Elf"))
        self.assertFalse(ps.same_race("Orc", "Half-Orc"))
        self.assertFalse(ps.same_race("", "Human"))

    def test_clones_through_export(self):
        """A creature file standing twice comes out as a copy, a picture of its own and a tp2 line that moves
        the one actor standing there onto it."""
        import shutil, struct
        d = Path(tempfile.mkdtemp())
        try:
            pic = d / "face.bmp"                                  # a 1x1 24-bit bitmap is picture enough
            px = b"\x00\x00\xff\x00"
            hdr = b"BM" + struct.pack("<IHHI", 14 + 40 + len(px), 0, 0, 54) + \
                struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, len(px), 2835, 2835, 0, 0)
            pic.write_bytes(hdr + px)
            out = ps.export_mod(str(d / "MyMod"), "a_set", [{
                "name": "Guard", "cres": ["63GRDAR"], "image": str(pic), "areas": "IW6201",
                "clones": [("IW6201", 1057, 368, str(pic)), ("IW6201", 856, 234, str(pic))]}],
                prefix="S9I1")
            self.assertEqual(out["clones"], 2)
            cl = (d / "MyMod" / "portraits" / "a_set" / "clones.txt").read_text(encoding="utf-8")
            self.assertIn("# prefix: S9I1", cl)
            self.assertIn("63GRDAR\tIW6201\t856\t234\tS9I11", cl)          # sorted by where they stand
            self.assertIn("63GRDAR\tIW6201\t1057\t368\tS9I12", cl)
            pre, rows = ps._read_clones(d / "MyMod" / "portraits" / "a_set" / "clones.txt")
            self.assertEqual(pre, "S9I1")
            self.assertEqual(len(rows), 2)
            for n in ("s9i11.bmp", "s9i12.bmp"):                   # each copy has a picture of its own
                self.assertTrue((d / "MyMod" / "portraits" / "a_set" / n).is_file(), n)
            tp2 = (d / "MyMod" / f"setup-MyMod.tp2").read_text(encoding="utf-8")
            self.assertIn("DEFINE_ACTION_FUNCTION ps_clone", tp2)
            self.assertIn("LAF ps_clone INT_VAR x = 856 y = 234 num = 1", tp2)
            self.assertIn("cre = ~63GRDAR~ area = ~IW6201~ bmp = ~S9I11~", tp2)
            self.assertIn("pre = ~S9I1~", tp2)
            # the copies are a component of their own, and the portrait components do not carry them
            begins = [l for l in tp2.splitlines() if l.startswith("BEGIN ")]
            self.assertEqual(len(begins), 3, begins)
            self.assertTrue(begins[2].startswith("BEGIN ~Declone a_set:"), begins[2])
            parts = tp2.split("BEGIN ")
            self.assertNotIn("ps_clone", parts[1], "a copy crept into the first portrait component")
            self.assertNotIn("ps_clone", parts[2], "a copy crept into the second portrait component")
            self.assertIn("ps_clone", parts[3])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_no_clone_component_when_none(self):
        """No copies asked for: no declone component in the installer at all."""
        import shutil, struct
        d = Path(tempfile.mkdtemp())
        try:
            pic = d / "face.bmp"
            px = b"\x00\x00\xff\x00"
            pic.write_bytes(b"BM" + struct.pack("<IHHI", 14 + 40 + len(px), 0, 0, 54) +
                            struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, len(px), 2835, 2835, 0, 0) + px)
            out = ps.export_mod(str(d / "Plain"), "a_set", [{
                "name": "Guard", "cres": ["63GRDAR"], "image": str(pic), "areas": "IW6201"}])
            self.assertEqual(out["clones"], 0)
            tp2 = (d / "Plain" / "setup-Plain.tp2").read_text(encoding="utf-8")
            self.assertEqual(len([l for l in tp2.splitlines() if l.startswith("BEGIN ")]), 2)
            self.assertNotIn("LAF ps_clone", tp2)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class SpotsAreDeduped(unittest.TestCase):
    """A mod ships the areas it changed and its installer copies them into override, so the same placement is
    read twice. Two copies of one spot mean two cards under one key, and a picture on either shows on both."""

    def test_one_entry_per_place(self):
        import portrait_scout as ps
        rows = [{"cre_list": ["12TARSOL"]}]
        spots = {"12TARSOL": [("IW1000", 100, 200, "soldier"), ("IW1000", 100, 200, "soldier"),
                              ("IW1000", 300, 400, "soldier"), ("IW1000", 300, 400, "soldier")]}
        with mock.patch.object(ps, "area_index", lambda *a, **k: (a[4].update(spots) or {})
                               if len(a) > 4 else {}), \
             mock.patch.object(ps, "area_names", lambda *a, **k: {}):
            ps.add_areas(rows, None, None)
        self.assertEqual(rows[0]["spots"]["12TARSOL"],
                         [("IW1000", 100, 200, "soldier"), ("IW1000", 300, 400, "soldier")])

    def test_one_place_only_is_not_listed(self):
        import portrait_scout as ps
        rows = [{"cre_list": ["12TARSOL"]}]
        spots = {"12TARSOL": [("IW1000", 100, 200, "s"), ("IW1000", 100, 200, "s")]}
        with mock.patch.object(ps, "area_index", lambda *a, **k: (a[4].update(spots) or {})
                               if len(a) > 4 else {}), \
             mock.patch.object(ps, "area_names", lambda *a, **k: {}):
            ps.add_areas(rows, None, None)
        self.assertEqual(rows[0]["spots"], {})       # one place twice over is one place: nothing to copy


class CropsAreNotCandidates(unittest.TestCase):
    """"Use this" cuts a game-size .bmp out of a picture and names it after it. Both turned up in the candidate
    list, so every picture worked on showed twice - once full size, once as "game portrait 169x266"."""

    def names(self, *n):
        return sorted(q.name for q in ps.drop_crops([Path(x) for x in n]))

    def test_the_cut_goes_and_the_picture_stays(self):
        self.assertEqual(
            self.names("Soldier_c2_1.png", "Soldier_c2_1_169x266_z10_m0_6.bmp"),
            ["Soldier_c2_1.png"])

    def test_a_bmp_of_its_own_stays(self):
        self.assertEqual(self.names("Soldier_f1.bmp"), ["Soldier_f1.bmp"])

    def test_a_touched_up_cut_is_work_of_its_own(self):
        self.assertEqual(
            self.names("Soldier_c2_1.png", "Soldier_c2_1_169x266_z10_m0_6_touch.bmp"),
            ["Soldier_c2_1.png", "Soldier_c2_1_169x266_z10_m0_6_touch.bmp"])

    def test_a_longer_name_is_not_a_cut_of_a_shorter_one(self):
        self.assertEqual(self.names("Soldier_c2.png", "Soldier_c22.bmp"),
                         ["Soldier_c2.png", "Soldier_c22.bmp"])


class MonstersStartFromTheBankLikePeople(unittest.TestCase):
    """An orc painted harder than a person loses the bank face rather than keeping its shape, and nine
    different faces came back as one orc. A hulk is still repainted hard: its frame has to change."""

    S = {"face_bank": {"strength": 0.68, "steps": 6,
                       "monster": {"blur": 0, "hulk_strength": 0.85, "edit": 0.85}}}

    def test_an_orc_is_painted_no_harder_than_a_person(self):
        got = pg.bank_monster(self.S, "male orc, green skin", "orc")
        self.assertLess(got[0], 0.68)                                # less far, so the bank face comes through
        self.assertEqual(got[1], 6)                                  # and for as many steps

    def test_a_hulk_is_still_repainted_hard(self):
        got = pg.bank_monster(self.S, "a small head sunk low between massive hunched shoulders", "ogre")
        self.assertEqual(got[:2], (0.85, 8))
        self.assertTrue(got[3])

    def test_the_settings_can_still_say_otherwise(self):
        s = {"face_bank": {"strength": 0.68, "steps": 6, "monster": {"strength": 0.74, "steps": 8}}}
        self.assertEqual(pg.bank_monster(s, "male orc", "orc")[:2], (0.74, 8))

    def test_people_and_beasts_are_not_monsters(self):
        self.assertIsNone(pg.bank_monster(self.S, "male human, a beard", "human"))
        self.assertIsNone(pg.bank_monster(self.S, "a kobold with a snout", "kobold"))


class PeopleAndMonstersWantOppositeStrengths(unittest.TestCase):
    """A person's bank face is a photograph that has to become a painting, so too little paint leaves it soft.
    A monster's face is made by the words whatever happens, so paint spent on it only rubs out the bone
    structure that tells one orc from the next."""

    def s(self, person, **mon):
        return {"face_bank": {"strength": person, "steps": 6,
                              "monster": dict({"hulk_strength": 0.85, "hulk_steps": 8}, **mon)}}

    def test_a_monster_is_painted_less_far_than_a_person(self):
        self.assertAlmostEqual(pg.monster_strength(self.s(0.72)), 0.65)
        self.assertAlmostEqual(pg.bank_monster(self.s(0.72), "male orc", "orc")[0], 0.65)

    def test_it_follows_when_the_person_is_tuned(self):
        self.assertAlmostEqual(pg.monster_strength(self.s(0.78)), 0.71)
        self.assertAlmostEqual(pg.monster_strength(self.s(0.62)), 0.55)

    def test_the_box_in_the_window_moves_it_too(self):
        self.assertAlmostEqual(pg.monster_strength(self.s(0.68), 0.80), 0.73)

    def test_an_absolute_strength_overrides_the_pair(self):
        self.assertAlmostEqual(pg.monster_strength(self.s(0.72, strength=0.5), 0.9), 0.5)

    def test_a_hulk_keeps_its_own(self):
        got = pg.bank_monster(self.s(0.62), "a small head sunk low between massive hunched shoulders", "ogre")
        self.assertAlmostEqual(got[0], 0.85)


class ANewFaceKeepsTheBodyItIsSetOn(unittest.TestCase):
    """Restyle with a new face swaps the head and leaves everything else as it was painted. The old route
    through bank_fill shrank the face and painted its own shoulders and backdrop over the rest, which left a
    small head and the picture's own jaw below it as a second chin."""

    def pic(self, color):
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (120, 180), color).save(buf, format="PNG")
        return buf.getvalue()

    def read(self, data):
        from PIL import Image
        import io
        return Image.open(io.BytesIO(data)).convert("RGB")

    def test_the_head_comes_from_the_bank(self):
        out = self.read(pg.bank_swap(self.pic((240, 10, 10)), self.pic((10, 10, 240))))
        r, g, b = out.getpixel((60, int(0.335 * 180)))
        self.assertGreater(r, 200)
        self.assertLess(b, 60)

    def test_the_corners_are_still_the_picture_it_was_set_on(self):
        out = self.read(pg.bank_swap(self.pic((240, 10, 10)), self.pic((10, 10, 240))))
        for at in ((2, 2), (117, 2), (2, 177), (117, 177)):
            r, g, b = out.getpixel(at)
            self.assertGreater(b, 200, at)

    def test_the_chin_of_the_old_head_is_covered(self):
        out = self.read(pg.bank_swap(self.pic((240, 10, 10)), self.pic((10, 10, 240))))
        r, g, b = out.getpixel((60, int(0.335 * 180 + 0.45 * 120)))   # below the jaw of a painted head
        self.assertGreater(r, 180)

    def test_a_picture_it_cannot_read_comes_back_whole(self):
        body = self.pic((10, 10, 240))
        self.assertEqual(pg.bank_swap(b"not a picture", body), body)


class ARottingOrcStillHasAFace(unittest.TestCase):
    """An undead elf took a bank face and an undead orc took none, because only a monstrous race goes through
    bank_monster and that refused on the word undead. Painted from the words alone, every undead orc came back
    the same orc. A skeleton or a ghost still gets no face: there is none for a photograph to help with."""

    S = {"face_bank": {"strength": 0.68, "steps": 6,
                       "monster": {"offset": -0.07, "blur": 0, "hulk_strength": 0.85, "hulk_steps": 8}}}

    def test_an_undead_orc_starts_from_the_bank(self):
        self.assertIsNotNone(pg.bank_monster(
            self.S, "undead male orc, rotting pale blue skin, two prominent tusks, greasy black hair", "orc"))

    def test_a_zombie_goblin_too(self):
        self.assertIsNotNone(pg.bank_monster(self.S, "a zombie goblin, gray rotting skin", "goblin"))

    def test_a_skeleton_does_not(self):
        for t in ("a skeletal orc, bare bones showing through", "the skull of an orc, no flesh left",
                  "an orc lich, shrivelled skin over a skull face", "a mummy of an orc, wrapped in bandages"):
            self.assertIsNone(pg.bank_monster(self.S, t, "orc"), t)

    def test_a_ghost_does_not(self):
        self.assertIsNone(pg.bank_monster(self.S, "the ghost of an orc, fading into mist", "orc"))

    def test_the_old_refusals_stand(self):
        self.assertIsNone(pg.bank_monster(self.S, "male kobold, a long lizard snout", "kobold"))
        self.assertIsNone(pg.bank_monster(self.S, "male human, a beard", "human"))

    def test_the_second_pass_keeps_the_undead_skin(self):
        got = pg.monster_edit({**self.S, "monster_edits": {"orc": "Make this {who} an orc: {skin}, tusks."}},
                              "undead male orc, rotting pale blue skin, two prominent tusks", "orc")
        self.assertIsNotNone(got)
        self.assertIn("rotting pale blue skin", got[0])


class AnUnwrittenRaceKeepsOffTheBank(unittest.TestCase):
    """It used to be the words "not of a person" in the unwritten-race template that kept the face bank away.
    Those words were also sent to the model, which cannot act on a negation, so they steered nothing. The flag
    is separate now: a race with no line in race_terms gets no bank face, whatever the template says."""

    S = {"race_terms": {"goblin": "a small scrawny goblin", "duergar": "a gray dwarf"}}

    def test_a_race_nobody_has_written_gets_no_bank_face(self):
        for r in ("tanari", "drider", "feyr", "will-o-wisp", "chimera"):
            self.assertTrue(pg.bank_unwritten(self.S, r), r)

    def test_a_written_race_is_fine(self):
        self.assertFalse(pg.bank_unwritten(self.S, "goblin"))
        self.assertFalse(pg.bank_unwritten(self.S, "duergar"))

    def test_the_manlike_races_never_need_a_line(self):
        for r in ("human", "elf", "half orc", "halforc", "dwarf", "halfling", "gnome"):
            self.assertFalse(pg.bank_unwritten(self.S, r), r)

    def test_no_race_at_all_is_not_unwritten(self):
        self.assertFalse(pg.bank_unwritten(self.S, ""))

    def test_the_template_no_longer_tells_the_model_what_it_is_not(self):
        self.assertNotIn("not of a person", pg._RACE_UNWRITTEN)


class TheExportOnlyReportsWhatItLost(unittest.TestCase):
    """A creature with no proposal, set to wear a copy of another face, is dropped when a real proposal has
    already given its creature file a portrait. That is the proposal winning. Ten of those listed as left out
    under a green No problems read as damage, so they are reported only when something really went unwritten."""

    def run_export(self, entries):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "PS-TEST"
            pic = Path(d) / "a.bmp"
            pic.write_bytes(b"BM" + b"\0" * 64)
            other = Path(d) / "b.bmp"
            other.write_bytes(b"BM" + b"\0" * 64)
            for e in entries:
                if e.get("image") == "A":
                    e["image"] = str(pic)
                elif e.get("image") == "B":
                    e["image"] = str(other)
            return ps.export_mod(str(root), "test", entries)

    def test_an_inherited_face_the_proposal_covered_is_not_reported(self):
        got = self.run_export([{"name": "Guard (63GRDMN)", "cres": ["63GRDMN"], "image": "A", "areas": ""},
                               {"name": "Guard", "cres": ["63GRDMN"], "point_at": "OLDPORT", "areas": ""}])
        self.assertEqual(got["skipped"], [])

    def test_a_second_picture_for_the_same_file_still_is(self):
        got = self.run_export([{"name": "Guard (63GRDMN)", "cres": ["63GRDMN"], "image": "A", "areas": ""},
                               {"name": "Other Guard", "cres": ["63GRDMN"], "image": "B", "areas": ""}])
        self.assertEqual(len(got["skipped"]), 1)
        self.assertIn("63GRDMN", got["skipped"][0])

    def test_the_same_picture_twice_is_not_reported(self):
        got = self.run_export([{"name": "Guard", "cres": ["63GRDMN"], "image": "A", "areas": ""},
                               {"name": "Guard again", "cres": ["63GRDMN"], "image": "A", "areas": ""}])
        self.assertEqual(got["skipped"], [])

    def test_creature_files_that_went_unwritten_are_named(self):
        got = self.run_export([{"name": "Guard", "cres": ["63GRDMN"], "image": "A", "areas": ""},
                               {"name": "Pair", "cres": ["63GRDMN", "63GRDFN"], "image": "A", "areas": ""}])
        self.assertEqual(len(got["skipped"]), 1)
        self.assertIn("63GRDFN.CRE got none", got["skipped"][0])


class TheVideoMemoryListSaysGigabytes(unittest.TestCase):
    """Nobody knows whether their card is "Low"; everybody knows how many gigabytes it has. The list shows
    that, the settings file keeps the old names so the engine switches are unchanged."""

    def test_every_choice_has_a_label(self):
        for c in pg.VRAM_CHOICES:
            self.assertIn(c, pg.VRAM_LABELS, c)

    def test_a_label_goes_back_to_its_choice(self):
        for c in pg.VRAM_CHOICES:
            self.assertEqual(pg.vram_choice(pg.vram_label(c)), c)

    def test_an_eight_gigabyte_card_can_find_itself(self):
        self.assertEqual(pg.vram_choice("8-12 GB card"), "Low")

    def test_an_unknown_value_is_left_alone(self):
        self.assertEqual(pg.vram_label("Whatever"), "Whatever")
        self.assertEqual(pg.vram_choice("Whatever"), "Whatever")

    def test_the_engine_switch_still_reads_the_stored_name(self):
        self.assertEqual(pg.vram_args(pg.vram_choice("8-12 GB card"), "engine-neo"),
                         pg.vram_args("Low", "engine-neo"))


class PicturesCanBeImportedToThePool(unittest.TestCase):
    """"Propose from folder..." matches by file name, so it only works for a set already named after creature
    files. Pictures painted on a website come named download_1738.png and match nothing: they go into the pool
    unnamed, where "Use for..." deals them out."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        for n in ("download_1738.png", "download_1739.jpg", "notes.txt", "face.bmp"):
            (self.d / n).write_bytes(b"x")
        (self.d / "more").mkdir()
        (self.d / "more" / "deep.webp").write_bytes(b"x")
        (self.d / "backup").mkdir()
        (self.d / "backup" / "old.bmp").write_bytes(b"x")

    def names(self, deep=True):
        return sorted(Path(p).name for p in ps.pictures_under(str(self.d), deep))

    def test_it_finds_pictures_whatever_they_are_called(self):
        self.assertIn("download_1738.png", self.names())
        self.assertIn("download_1739.jpg", self.names())

    def test_it_leaves_what_is_not_a_picture(self):
        self.assertNotIn("notes.txt", self.names())

    def test_subfolders_can_be_left_out(self):
        self.assertIn("deep.webp", self.names(True))
        self.assertNotIn("deep.webp", self.names(False))

    def test_a_mods_backup_folder_is_never_imported(self):
        self.assertNotIn("old.bmp", self.names(True))

    def test_a_folder_that_is_not_there_is_no_trouble(self):
        self.assertEqual(ps.pictures_under(str(self.d / "nope")), [])


class ThePoolAsksRaceAndSexSeparately(unittest.TestCase):
    """One box comparing both at once was all or nothing: a woman the game files as a male yuanti left no way
    to keep the yuanti and drop the male, short of loading every picture made for anybody."""

    MINE = ("yuan-ti", "male")

    def test_both_ticked_wants_both(self):
        self.assertTrue(ps.pool_matches(("yuan-ti", "male"), self.MINE, True, True))
        self.assertFalse(ps.pool_matches(("yuan-ti", "female"), self.MINE, True, True))

    def test_the_race_alone_lets_the_women_through(self):
        self.assertTrue(ps.pool_matches(("yuan-ti", "female"), self.MINE, True, False))
        self.assertFalse(ps.pool_matches(("human", "female"), self.MINE, True, False))

    def test_the_sex_alone_lets_other_races_through(self):
        self.assertTrue(ps.pool_matches(("human", "male"), self.MINE, False, True))
        self.assertFalse(ps.pool_matches(("human", "female"), self.MINE, False, True))

    def test_neither_takes_anything_known(self):
        self.assertTrue(ps.pool_matches(("goblin", "female"), self.MINE, False, False))

    def test_a_picture_nobody_knows_is_left_out_of_a_narrowing(self):
        self.assertFalse(ps.pool_matches(("", ""), self.MINE, True, False))
        self.assertFalse(ps.pool_matches(("", ""), self.MINE, False, False))


class TheGeneratorCanBeAskedWhatItIs(unittest.TestCase):
    """Plugging in a generator of your own meant typing an address, a checkpoint name and a sampler, pressing
    Generate and learning at the end of a picture which of the three was wrong. Test asks it instead."""

    def engine(self, answers):
        eng = pg.Engine({"engine": {"url": "http://127.0.0.1:1", "autostart": False}})

        def fake(path, payload=None, timeout=10):
            if path not in answers:
                raise OSError("no such endpoint")
            return answers[path]
        eng._call = fake
        return eng

    def test_it_reads_the_lists_and_the_model_in_use(self):
        got = self.engine({
            "/sdapi/v1/samplers": [{"name": "Euler"}, {"name": "DPM++ 2M"}],
            "/sdapi/v1/schedulers": [{"label": "Simple", "name": "simple"}],
            "/sdapi/v1/sd-models": [{"title": "flux.safetensors [abc]", "model_name": "flux"}],
            "/sdapi/v1/options": {"sd_model_checkpoint": "flux.safetensors [abc]"},
        }).survey()
        self.assertEqual(got["samplers"], ["Euler", "DPM++ 2M"])
        self.assertEqual(got["schedulers"], ["Simple"])
        self.assertEqual(got["models"], ["flux.safetensors [abc]"])
        self.assertEqual(got["model"], "flux.safetensors [abc]")
        self.assertEqual(got["errors"], [])

    def test_one_endpoint_missing_does_not_sink_the_rest(self):
        got = self.engine({"/sdapi/v1/samplers": [{"name": "Euler"}]}).survey()
        self.assertEqual(got["samplers"], ["Euler"])
        self.assertEqual(got["models"], [])
        self.assertTrue(got["errors"])

    def test_a_plain_list_of_names_is_read_too(self):
        got = self.engine({"/sdapi/v1/samplers": ["Euler", "Heun"]}).survey()
        self.assertEqual(got["samplers"], ["Euler", "Heun"])

    def test_something_that_is_not_the_api_reads_as_empty(self):
        got = self.engine({"/sdapi/v1/samplers": {"hello": 1}, "/sdapi/v1/options": "nope"}).survey()
        self.assertEqual(got["samplers"], [])
        self.assertEqual(got["model"], "")


class EveryTabIsPutAwayWhenAnotherIsShown(unittest.TestCase):
    """show_view hides a fixed list of frames and then shows the one asked for. A tab left off that list stays
    on screen under the next one: Looks sat above Table, both drawn at once. The next tab added will be too,
    unless something checks."""

    def setUp(self):
        self.src = (HERE / "portrait_scout.py").read_text(encoding="utf-8")

    def test_the_list_holds_every_tab_frame(self):
        made = set(re.findall(r"^\s{4}(tab_\w+) = ttk\.Frame\(content\)", self.src, re.M))
        self.assertTrue(made, "no tab frames found - has the way they are made changed?")
        hidden = re.search(r"for t in \(([^)]*)\):\n\s+t\.pack_forget\(\)", self.src)
        self.assertIsNotNone(hidden, "show_view's list of frames to hide was not found")
        listed = {x.strip() for x in hidden.group(1).split(",") if x.strip()}
        self.assertEqual(made - listed, set(), "tab frames missing from show_view's list")
