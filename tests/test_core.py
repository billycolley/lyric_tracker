import json

from lyric_tracker import lrc
from lyric_tracker.config import Config
from lyric_tracker.library import Album, Library, split_stem
from lyric_tracker.session import Session
from lyric_tracker.timing import compute_times, current_line, next_line, set_anchor

LINES = ["one two three", "four five", "", "six seven eight nine", "ten"]


def test_lrc_roundtrip_and_blocks():
    text = "[ar:X]\n[00:01.00]one two three\n[00:04.50]four five\n[00:07.00]\n[00:08.00]six seven eight nine\n[00:12.00]ten\n"
    lines, anchors, tags = lrc.parse(text)
    assert lines == LINES
    assert anchors == {0: 1.0, 1: 4.5, 3: 8.0, 4: 12.0}
    assert tags["ar"] == "X"
    again, anchors2, _ = lrc.parse(lrc.format(lines, anchors))
    assert again == lines and anchors2 == anchors


def test_lrc_multi_stamp_offset_and_wordsync():
    lines, anchors, _ = lrc.parse("[offset:+500]\n[00:10.00][00:30.00]chorus\n[00:20.00]<00:20.00>verse <00:21.00>word")
    assert lines == ["chorus", "verse word", "chorus"]
    assert anchors == {0: 10.5, 1: 20.5, 2: 30.5}


def test_interpolation_between_anchors_by_length():
    times = compute_times(LINES, {0: 10.0, 4: 30.0}, 60)
    assert times[0] == 10.0 and times[4] == 30.0
    assert 10 < times[1] < times[3] < 30
    assert 2 not in times  # blank line: no time
    # longer line gets more time than a short one
    assert (times[3] - times[1]) > (times[1] - times[0]) * 0.5


def test_before_first_anchor_hidden_and_current():
    times = compute_times(LINES, {1: 5.0}, 60)
    assert 0 not in times
    assert current_line(times, 4.0) is None
    assert current_line(times, 5.0) == 1
    assert next_line(LINES, times, 4.0) == 1


def test_set_anchor_drops_out_of_order():
    a = {0: 10.0, 3: 20.0}
    set_anchor(a, 1, 25.0)  # later than line 3's anchor -> drops line 3
    assert a == {0: 10.0, 1: 25.0}


def test_split_stem():
    assert split_stem("01 - Awakening") == (1, "Awakening")
    assert split_stem("11 Leave") == (11, "Leave")
    assert split_stem("1-03 Song") == (3, "Song")
    assert split_stem("Intro") == (None, "Intro")


def make_album(tmp_path):
    d = tmp_path / "Artist" / "Album"
    d.mkdir(parents=True)
    (d / "01 First.mp3").write_bytes(b"")
    (d / "02 Second.mp3").write_bytes(b"")
    (d / "01 First.lrc").write_text("[00:01.00]hello\n[00:03.00]world\n")
    (d / "02 Second.txt").write_text("plain one\nplain two\n\nchorus\n")
    return d


def test_library_reads_existing_files(tmp_path):
    make_album(tmp_path)
    lib = Library(tmp_path)
    [album] = lib.scan()
    album.load()
    first, second = album.tracks
    assert first.status == "synced" and first.lines == ["hello", "world"]
    assert second.status == "plain" and second.lines[3] == "chorus"
    assert album.quick_status() == (2, 2)
    assert not album.meta_path.exists()  # browsing never writes


def test_anchors_go_to_json_not_lrc(tmp_path):
    d = make_album(tmp_path)
    original = (d / "01 First.lrc").read_text()
    album = Album(d).load()
    t = album.tracks[0]
    t.set_anchors({0: 2.0})
    assert (d / "01 First.lrc").read_text() == original
    meta = json.loads(album.meta_path.read_text())
    assert meta["tracks"][0]["anchors"] == {"0": 2.0}
    reloaded = Album(d).load().tracks[0]
    assert reloaded.anchors == {0: 2.0} and reloaded.status == "anchored"


def test_edit_keeps_anchors_and_backs_up(tmp_path):
    d = make_album(tmp_path)
    album = Album(d).load()
    t = album.tracks[1]
    t.set_anchors({0: 5.0, 3: 40.0})
    t.edit_lines(["plain one", "plain two (fixed)", "", "chorus"])
    assert t.anchors == {0: 5.0, 3: 40.0}
    assert (d / "02 Second.txt.bak").read_text() == "plain one\nplain two\n\nchorus\n"
    assert "(fixed)" in (d / "02 Second.txt").read_text()


def test_fetch_never_overwrites(tmp_path):
    d = make_album(tmp_path)
    t = Album(d).load().tracks[0]
    assert t.save_lyrics(["new"], None, overwrite=False) is False
    assert "hello" in (d / "01 First.lrc").read_text()


def test_paste_plain_over_lrc_retires_lrc(tmp_path):
    d = make_album(tmp_path)
    t = Album(d).load().tracks[0]
    t.save_lyrics(["plain now"], None)
    assert not (d / "01 First.lrc").exists()
    assert (d / "01 First.lrc.bak").exists()
    assert Album(d).load().tracks[0].lines == ["plain now"]


def test_create_album_without_audio(tmp_path):
    lib = Library(tmp_path)
    album = lib.create_album("AC/DC", "Back: In Black", [(1, "Hells Bells", 312.0), (2, "Shoot to Thrill", None)])
    assert album.path == tmp_path / "AC_DC" / "Back_ In Black"
    assert [t.stem for t in album.tracks] == ["01 Hells Bells", "02 Shoot to Thrill"]
    assert album.tracks[0].duration == 312.0
    album.tracks[0].save_lyrics(["hi"], None)
    assert (album.path / "01 Hells Bells.txt").exists()


def test_session_auto_advance_with_gap(tmp_path, monkeypatch):
    monkeypatch.setattr("lyric_tracker.config.CONFIG_FILE", tmp_path / "nope.json")
    lib = Library(tmp_path)
    album = lib.create_album("A", "B", [(1, "x", 10.0), (2, "y", 10.0)])
    s = Session(Config())
    s.load(album, 0)
    s.clock.set(10.5)
    s.clock.play()
    assert s.tick() is True
    assert s.index == 1 and s.clock.running
    assert -2.0 < s.now() < 0  # counting down the 2s gap


def test_instrumental_marker(tmp_path):
    d = make_album(tmp_path)
    (d / "03 Solo.mp3").write_bytes(b"")
    (d / "03 Solo.lrc").write_text("[au: instrumental]\n")
    t = Album(d).load().tracks[2]
    assert t.status == "instrumental" and not t.has_lyrics
    (d / "04 Jam.mp3").write_bytes(b"")
    t4 = Album(d).load().tracks[3]
    assert t4.mark_instrumental() and Album(d).load().tracks[3].status == "instrumental"


def test_norm_title_variants():
    from lyric_tracker.library import norm_title
    assert norm_title("Miss Murder (Remastered 2011)") == norm_title("Miss Murder")
    assert norm_title("Leave - Live at Wembley") == norm_title("Leave")
    assert norm_title("Song feat. Someone") == norm_title("Song")
    assert norm_title("Don’t Stay") != norm_title("Stay")


def test_find_and_streamed(tmp_path):
    make_album(tmp_path / "lib")
    lib = Library(tmp_path / "lib", tmp_path / "streamed")
    lib.scan()
    album, i = lib.find("artist", "Second (2004 Remaster)", "Album")
    assert album.tracks[i].title == "Second"
    url = "file://" + str(tmp_path / "lib" / "Artist" / "Album" / "01%20First.mp3")
    album, i = lib.find("whoever", "whatever", None, url)
    assert album.tracks[i].stem == "01 First"
    assert lib.find("Nobody", "Nothing") is None
    album, i = lib.add_streamed_track("Band", "Record", "Tune", 3, 200.0)
    assert album.streamed and album.tracks[i].stem == "03 Tune"
    assert lib.add_streamed_track("Band", "Record", "Tune")[1] == i  # no duplicates
    lib.scan()
    assert lib.find("Band", "Tune")[0].streamed


def test_placeholder_lyrics_are_instrumental(tmp_path):
    assert lrc.is_instrumental_text(["♪"]) and lrc.is_instrumental_text(["[Instrumental]"])
    assert not lrc.is_instrumental_text(["Through the light"]) and not lrc.is_instrumental_text([])
    d = make_album(tmp_path)
    (d / "05 Interlude.mp3").write_bytes(b"")
    (d / "05 Interlude.txt").write_text("♪\n")
    assert Album(d).load().tracks[2].status == "instrumental"
