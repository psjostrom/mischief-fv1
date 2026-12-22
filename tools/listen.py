"""Play a patch on a guitar or synth clip before it goes on the chip.

Each chip swap costs a listening session, so a patch should be heard first.
This file holds the clips, and runs one through the machine code in
tools/fv1sim.py from a terminal. fv1sim.py does not match the chip for every pattern, so a
patch that sounds right here can still fail on the pedal.

Two clips are built in: a recorded guitar, docs/guitar.wav, and a saw-synth pad
made in code. Every audio file in samples/ is a clip too. macOS afconvert turns it
into 16-bit mono at the FV-1's 32768 Hz, and only its first MAX_SECONDS are
played. Every clip is scaled to the level a guitar reaches the Arachnid's
FV-1 at, and dry and wet get the same playback gain.

The flasher plays these clips live with docs/fv1.js. From a terminal:
python3 tools/listen.py julia guitar [rate x amount [mix]], with each knob
from 0 to 1 in the pedal's order. It writes build/listen.wav.
"""
import functools
import io
import random
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import fv1sim

FS = 32768
MAX_SECONDS = 60
PEAK = 10 ** (-15 / 20)  # a guitar through the pedalboard peaks near -15 dBFS at the Arachnid's FV-1
GAIN = 10 ** (9 / 20)  # dry and wet alike, so the dry peak plays at -6 dBFS
SAMPLES = ROOT / 'samples'
GUITAR = ROOT / 'docs' / 'guitar.wav'
BUILT_IN = {'guitar': 'Guitar', 'synth': 'Synth pad'}


def to_peak(xs):
    """The samples, scaled to peak at PEAK."""
    peak = max(map(abs, xs)) or 1
    return [x * PEAK / peak for x in xs]


def read(path):
    """The first MAX_SECONDS of a 16-bit mono WAV."""
    with wave.open(str(path)) as w:
        raw = w.readframes(MAX_SECONDS * FS)
    return struct.unpack('<%dh' % (len(raw) // 2), raw)


def hz(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def pluck(out, at, f, secs, rng):
    """Add a Karplus-Strong string to out: a noise burst that circulates in a
    loop one period long, averaged with its neighbour on each pass."""
    n = round(FS / f - 0.5)  # the two-sample average delays the loop by half a sample
    loop = fv1sim.onepole([rng.uniform(-1, 1) for _ in range(n)], 0.5)
    i = 0
    for t in range(at, min(at + int(secs * FS), len(out))):
        v = loop[i % n]
        out[t] += v
        loop[i % n] = 0.4985 * (v + loop[(i + 1) % n])
        i += 1


def phrase():
    """The guitar that tools/fv1sim.py checks patches with, peaking at PEAK:
    an E minor arpeggio, a short melody, then a strummed chord that rings out."""
    rng = random.Random(1)
    out = [0.0] * (8 * FS)
    t = 0.0
    for note in (40, 47, 52, 55, 59, 66, 59, 55):
        pluck(out, int(t * FS), hz(note), 2.0, rng)
        t += 0.22
    t += 0.3
    for note, dur in ((64, 0.3), (66, 0.3), (67, 0.6), (66, 0.3), (64, 0.9)):
        pluck(out, int(t * FS), hz(note), dur + 0.4, rng)
        t += dur
    for k, note in enumerate((43, 47, 50, 55, 59, 67)):
        pluck(out, int((t + 0.15) * FS) + k * 300, hz(note), 3.5, rng)
    return to_peak(out)


def synth():
    """Two slow saw chords, each voice two saws a few cents apart, through a lowpass."""
    out = [0.0] * (8 * FS)
    for start, chord in ((0.0, (45, 52, 57, 60, 64)), (4.0, (41, 48, 53, 57, 64))):
        a, length = int(start * FS), int(3.8 * FS)
        for note in chord:
            for cents in (-6, 6):
                step = hz(note) * 2 ** (cents / 1200) / FS
                ph = random.Random(note + cents).random()
                for i in range(length):
                    env = min(i / (0.4 * FS), 1.0, (length - i) / (0.8 * FS))
                    out[a + i] += env * (2 * ph - 1)
                    ph = (ph + step) % 1.0
    return fv1sim.onepole(fv1sim.onepole(out, 0.25), 0.25)


def clips():
    """Clip names to labels, with the files in samples/ first."""
    files = sorted(p.name for p in SAMPLES.glob('*') if p.is_file() and not p.name.startswith('.'))
    return {**{f: f for f in files}, **BUILT_IN}


@functools.lru_cache(maxsize=8)
def clip(name, mtime):
    """The clip's samples, peaking at PEAK. mtime renews the cache when a file changes."""
    if name == 'guitar':
        xs = read(GUITAR)
    elif name == 'synth':
        xs = synth()
    else:
        with tempfile.NamedTemporaryFile(suffix='.wav') as tmp:
            r = subprocess.run(['afconvert', '-f', 'WAVE', '-d', 'LEI16@%d' % FS, '-c', '1', '--mix',
                                str(SAMPLES / name), tmp.name], capture_output=True, text=True)
            if r.returncode:
                raise ValueError('afconvert cannot read %s: %s' % (name, r.stderr.strip()))
            xs = read(tmp.name)
    return tuple(to_peak(xs))


def clip_samples(name):
    return clip(name, 0 if name == 'synth' else (GUITAR if name == 'guitar' else SAMPLES / name).stat().st_mtime)


def wav(xs):
    """A 16-bit WAV of samples from -1 to 1."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FS)
        w.writeframes(struct.pack('<%dh' % len(xs), *(round(x * 32767) for x in xs)))
    return buf.getvalue()


def render(patch, name, rate, x_knob, amount, mix):
    """A WAV of the clip through the patch. mix 0 is dry and 1 is wet, a linear
    crossfade like the Arachnid's Mix knob."""
    xs = clip_samples(name)
    prog = fv1sim.load(str(ROOT / 'patches' / ('%s.asm' % patch)))
    ys, _ = fv1sim.run(prog, (rate, amount, x_knob), xs)
    return wav([max(-1.0, min(1.0, GAIN * ((1 - mix) * x + mix * y))) for x, y in zip(xs, ys)])


if __name__ == '__main__':
    patch, name, *knobs = sys.argv[1:]
    rate, x_knob, amount, mix = ([float(k) for k in knobs] + [0.5, 0.5, 0.5, 0.5][len(knobs):])
    (ROOT / 'build').mkdir(exist_ok=True)
    (ROOT / 'build' / 'listen.wav').write_bytes(render(patch, name, rate, x_knob, amount, mix))
    print('build/listen.wav')
