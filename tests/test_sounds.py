"""The sounds are worked out, so what comes out has to be a real WAV file that is not too loud."""

import io
import wave
from array import array

import pytest

from flowcodr import sounds


def opened(data: bytes):
    with wave.open(io.BytesIO(data)) as file:
        frames = array("h", file.readframes(file.getnframes()))
        return file.getframerate(), file.getnchannels(), file.getsampwidth(), frames


@pytest.mark.parametrize("name", sounds.TONES)
def test_every_sound(name):
    rate, channels, width, frames = opened(sounds.made(name))
    assert (rate, channels, width) == (44100, 1, 2)
    assert 0.03 < len(frames) / rate < 1.5
    assert 8000 < max(frames) <= 32767
    # it begins and ends in silence, otherwise it cracks
    assert abs(frames[0]) < 200 and abs(frames[-1]) < 200


def test_names_fit_the_sounds():
    names = [name for name, _ in sounds.NAMES]
    assert set(sounds.TONES) == set(names) - {sounds.NONE, sounds.WINDOWS, sounds.FILE}


def test_volume():
    loud, quiet = opened(sounds.made("bell", 100))[3], opened(sounds.made("bell", 30))[3]
    assert 0 < max(quiet) < max(loud) / 3
    assert not any(opened(sounds.made("bell", 0))[3])


def test_a_file_of_the_user(tmp_path):
    file = tmp_path / "own.wav"
    with wave.open(str(file), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(array("h", [1000, -1000] * 50).tobytes())
    assert sounds.from_file(str(file), 100) == file.read_bytes()
    rate, channels, _, frames = opened(sounds.from_file(str(file), 50))
    assert (rate, channels, len(frames)) == (8000, 2, 100) and 200 < max(frames) < 500


def test_a_file_that_is_no_sound(tmp_path, monkeypatch):
    file = tmp_path / "x.wav"
    file.write_bytes(b"no sound")
    with pytest.raises(ValueError, match="Not a WAV"):
        sounds.from_file(str(file))
    monkeypatch.setattr(sounds, "MAX_FILE", 3)
    with pytest.raises(ValueError, match="larger"):
        sounds.from_file(str(file))
    with pytest.raises(OSError):
        sounds.from_file(str(tmp_path / "missing.wav"))


def test_playing_never_fails(no_sounds, caplog):
    for name, volume in (("none", 50), ("drop", 0), ("nonsense", 50)):
        assert sounds.play(name, volume) is None
    sounds.play("drop", 50).join(5)
    sounds.play("windows", 50).join(5)
    sounds.play("file", 50, "/nowhere.wav").join(5)
    assert no_sounds == [sounds.made("drop", 50), None]
