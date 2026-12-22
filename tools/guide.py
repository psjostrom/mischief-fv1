"""Write the Mischief catalogue in docs/ from the patches' own constants.

Every knob value on the page is computed from the `equ` constants at the top
of each patch, with the same formulas the patch uses. Hand-copied numbers
drift every time a range changes, so the page is generated instead. The
flasher site shows the same cards. live.json and guitar.wav hold what
docs/player.js plays: the patches' machine code and the guitar clip.

Run it with `make docs`.
"""
import hashlib
import html
import json
import math
import re
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

FS = 32768
EXP = lambda x: 2.0 ** (16 * x)  # the FV-1's EXP scale
REPO = 'https://github.com/psjostrom/mischief-fv1'
SITE = 'https://psjostrom.github.io/mischief-fv1/'

# The categories, in catalogue order. Every patch names one of them as its
# group. The slug names the group's section and its accent colour.
GROUPS = (('Glitch and cut-up', 'glitch'), ('Grain clouds', 'clouds'), ('Freezes and drones', 'freezes'),
          ('Chorus and vibrato', 'chorus'), ('Phasers and filters', 'phase'), ('Tremolo', 'tremolo'))
SLUG = dict(GROUPS)

# The catalogue order inside each group: related patches sit next to each other.
ORDER = ('parting chance catch chanceloop shards splinter tempostutter notestutter strum roll '
         'cloud octavecloud octaveupcloud arp backwash undertow tide '
         'tempofreeze freezeshards accentfreeze hold swarm tunnel '
         'julia juliatri juliasq ensemble warble tape warp detune '
         'phaser vibe flanger filter '
         'tremolo tremolotri harmonic harmonictri slicer ratchet').split()


def banks():
    """The ready-made banks in banks/*.txt, as (slug, title, description, keys).

    A bank file starts with a '# Title' line and further '#' lines of
    description, then lists one patch per line in Mode order. The Makefile
    reads the same files.
    """
    out = []
    for f in sorted(Path('banks').glob('*.txt')):
        lines = [l.strip() for l in f.read_text().splitlines() if l.strip()]
        notes = [l[1:].strip() for l in lines if l.startswith('#')]
        keys = [l for l in lines if not l.startswith('#')]
        assert len(keys) == 8, '%s lists %d patches, not 8' % (f, len(keys))
        unknown = [k for k in keys if k not in ORDER]
        assert not unknown, '%s lists %s, which is not a patch in the catalogue' % (f, ', '.join(unknown))
        out.append((f.stem, notes[0], ' '.join(notes[1:]), keys))
    return out


def consts(name):
    """The patch's numeric `equ` values, evaluated in order."""
    values = {}
    for m in re.finditer(r'^\s*equ\s+(\w+)\s+([^;\n]+)', open('patches/%s.asm' % name).read(), re.M):
        try:
            values[m.group(1)] = eval(m.group(2).strip(), {}, dict(values))
        except (NameError, SyntaxError):
            pass  # register names such as REG0
    return values


def code_hash(key):
    """A hash of the patch's code, so a change to a comment changes nothing."""
    lines = (line.split(';')[0].strip() for line in open('patches/%s.asm' % key))
    return hashlib.sha1('\n'.join(line for line in lines if line).encode()).hexdigest()[:12]


def words(key):
    """The patch's machine code, 128 numbers."""
    with tempfile.NamedTemporaryFile(suffix='.bin') as f:
        subprocess.run(['asfv1', '-q', '-b', 'patches/%s.asm' % key, f.name], check=True)
        return list(struct.unpack('>128I', f.read()))


def settings(pt):
    """What the patch's buttons on the site set, as (label, (Rate, X, Amount, Mix)).

    Mix is fully wet at Noon for a patch whose Mix line asks for it.
    """
    wet = 1.0 if pt['mix'].startswith('fully wet') else 0.5
    return ([('Dry guitar', (0.5, 0.5, 0.5, 0.0)), ('Noon', (0.5, 0.5, 0.5, wet))]
            + [(n, (knob(r), knob(x), knob(a), knob(m))) for n, r, a, x, m in pt['presets']])


def hz(f):
    return '%.2f Hz' % f if f < 1 else '%.1f Hz' % f


def ms(t):
    return '%.1f ms' % t if t < 20 else '%.0f ms' % t


def pct(x):
    return '%.0f %%' % (100 * x)


def secs(t):
    return '%.2f s' % t if t < 1 else '%.0f s' % t if t >= 10 else '%.1f s' % t


def rate(c, p):
    return c.get('RATE_HZ', 10) * (c['RATE_LO'] + c['RATE_SPAN'] * p) ** 3


# Slicer's patterns, in the order its X knob picks them.
SLICES = ('dotted eighths', 'gallop', 'reverse gallop', '3-3-2', 'son clave', 'bossa clave', 'funk', 'stutter')


def clock(h):
    if h == 12:
        return 'noon'
    hour = int(h) - 12 if h >= 13 else int(h)
    return '%d:%02d' % (hour, round((h % 1) * 60))


def knob(h):
    return (h - 7) / 10


# Each patch: its knob rows as (name, what it sets, value function of the
# knob position 0..1), and three presets as (name, Rate, Amount, X, Mix) in
# clock hours, 7 to 17. card() shows them in the pedal's knob order.
def patches():
    j, e, w, t = consts('julia'), consts('ensemble'), consts('warble'), consts('tape')
    ph, vi, fl, tr = consts('phaser'), consts('vibe'), consts('flanger'), consts('harmonic')
    jt, dt, fi, jq = consts('juliatri'), consts('detune'), consts('filter'), consts('juliasq')
    wp, tu, sp, ch = consts('warp'), consts('tunnel'), consts('octavecloud'), consts('chance')
    sh, pt, bw, ti = consts('shards'), consts('parting'), consts('backwash'), consts('tide')
    ca, un, sl = consts('catch'), consts('undertow'), consts('splinter')
    tt, vt, vtt, si = consts('harmonictri'), consts('tremolo'), consts('tremolotri'), consts('slicer')
    ra, tt2, sm, af = consts('ratchet'), consts('tempostutter'), consts('swarm'), consts('accentfreeze')
    tf, gc, fs, cl = consts('tempofreeze'), consts('cloud'), consts('freezeshards'), consts('chanceloop')
    ar, ho, ns, sr = consts('arp'), consts('hold'), consts('notestutter'), consts('strum')
    ro, ou = consts('roll'), consts('octaveupcloud')

    odds = lambda q, never='none', every='every slice': never if q == 0 else every if q > 0.99 else '1 in %.0f' % (1 / q)
    # Wow from a sine of amplitude SWING_MAX * 2048 samples at WOW_INC: the
    # cubic sine's steepest slope is 1.5 times its triangle's.
    wow = lambda c, p: 1200 * math.log2(1 + 6 * c['SWING_MAX'] * p * 2048 * c['WOW_INC'] * 2 / 2 ** 23)
    follow = lambda x: ms(1000 / (EXP(x) * FS)) if 1000 / (EXP(x) * FS) < 1000 else secs(1 / (EXP(x) * FS))
    d512 = 512 / FS * 1000
    zone = lambda p: 'octave down' if p < 1 / 3 else 'normal' if p < 2 / 3 else 'octave up'
    stage = lambda x: FS / math.pi * math.atan(EXP(x) / (2 - EXP(x)))
    # The LFO gain before clipping is 2 ^ (4 X ^ 2), 1 to 16.
    wave = lambda rest, mid: lambda p: rest if 2 ** (4 * p * p) < 1.5 else 'square' if 2 ** (4 * p * p) >= 8 else mid
    every = [
        dict(key='julia', group='Chorus and vibrato', name='Julia Sine', kind='Chorus / vibrato', bench='Walrus Audio Julia',
             what='One bucket-brigade-style voice, darkened by 8 kHz filters. Amount scales with X the way a BBD clock does, so turning X up detunes more.',
             mix="this is the Julia's D-C-V knob. Noon is chorus, fully wet is vibrato.",
             knobs=[('Rate', '', lambda p: hz(rate(j, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(j['DEPTH_MAX'] * p * p)),
                    ('X', 'centre delay', lambda p: ms((j['LAG_MIN'] + j['LAG_SPAN'] * p) * 1000))],
             presets=[('Slow lush chorus', 9, 13, 12, 12), ('Small Clone wobble', 11, 14, 12, 12), ('Seasick vibrato', 13, 13, 10, 17)],
             corner="Amount and X are the Julia's Depth and Lag knobs. X at noon is the centre delay of an EHX Small Clone. The Julia's sine/triangle switch has no place on the Arachnid, so this patch uses a sine."),
        dict(key='ensemble', group='Chorus and vibrato', name='Ensemble', kind='Three-voice chorus', bench='Dytronics Tri-Stereo Chorus',
             what='Three delay voices with LFOs 120° apart. One voice is always rising, one falling and one turning, so the sum shimmers without one obvious wobble.',
             mix='noon is the ensemble blend. Fully wet is a dense three-way detune.',
             knobs=[('Rate', '', lambda p: hz(rate(e, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(e['DEPTH_MAX'] * p * p)),
                    ('X', 'centre delay', lambda p: ms((e['LAG_MIN'] + e['LAG_SPAN'] * p) * 2 * d512))],
             presets=[('Slow shimmer', 9, 13, 12, 12), ('Full ensemble', 11, 14, 12, 12), ('Three-way vibrato', 13, 13, 10, 17)],
             corner="Ensemble uses Julia's ranges, and its presets sit at the same knob positions as Julia Sine's, so you can A/B one voice against three. At no Amount the three voices line up and come out about 3 dB louder than Julia. The Tri-Chorus sweeps its voices with sines. Three sine shapers do not fit in the FV-1's 128 instructions, so these voices use triangles. The Arachnid is mono, so the Tri-Chorus's stereo spread is summed."),
        dict(key='warble', group='Chorus and vibrato', name='Warble', kind='Random drift', bench='Fairfield Circuitry Shallow Water',
             what='Picks random pitch targets at random intervals and glides between them. Nothing repeats, so the ear never learns a cycle.',
             mix='noon is a seasick chorus. Fully wet is a drifting vibrato.',
             knobs=[('Rate', 'average gap between targets', lambda p: secs(0.75 / rate(w, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(w['DEPTH_MAX'] * p)),
                    ('X', 'centre delay', lambda p: ms((w['LAG_MIN'] + w['LAG_SPAN'] * p) * 4 * d512))],
             presets=[('Detuned wash', 10, 12, 12, 14), ('Old record', 8, 14, 13, 17), ('Nervous drift', 14, 10, 11, 12)],
             corner='The Shallow Water has a separate Damp knob for the glide. Here the glide follows Rate. Its lowpass gate is left out.'),
        dict(key='tape', group='Chorus and vibrato', name='Tape', kind='Wow and flutter', bench='Strymon Deco lag deck',
             what='A playback head that wavers: slow wow on the Rate knob, plus a fixed 7 Hz capstan flutter, through two 5 kHz lowpass stages for worn tape. The swing is a fixed number of milliseconds, so turning X up doubles the guitar without more wobble.',
             mix='noon doubles the guitar with a wavering copy. Fully wet is a warped record.',
             knobs=[('Rate', 'wow speed', lambda p: hz(rate(t, p))),
                    ('Amount', 'speed waver', lambda p: '±%.2f ms' % (t['SWING_MAX'] * p * 2048 / FS * 1000)),
                    ('X', 'head distance', lambda p: ms(EXP(t['LAG_LO'] + t['LAG_SPAN'] * p) * 2048 / FS * 1000))],
             presets=[('Worn cassette', 9, 11, 9, 15), ('Tape doubler', 10, 10, 15, 12), ('Warped vinyl', 8, 15, 11, 17)],
             corner="The Deco calls 3 to 50 ms of Lag Time tape chorus. The Deco's Wobble is random. This patch is periodic, and Warble is the random one."),
        dict(key='phaser', group='Phasers and filters', name='Phaser', kind='Four-stage phaser', bench='MXR Phase 90, script logo',
             what="Four allpass stages with a triangle LFO and no feedback, like the script-logo Phase 90. The notches sit at 0.41 and 2.41 times the stage frequency.",
             mix='noon gives the two classic notches. Fully wet is a subtle phase vibrato.',
             knobs=[('Rate', '', lambda p: hz(rate(ph, p))),
                    ('Amount', 'sweep, either way', lambda p: '±%.1f oct' % (ph['DEPTH_MAX'] * 16 * p)),
                    ('X', 'stage frequency at centre', lambda p: '%.0f Hz' % stage(ph['CENTRE_LO'] + ph['CENTRE_SPAN'] * p))],
             presets=[('Slow swirl', 8, 13, 11, 12), ('Phase 90 classic', 12, 12, 12, 12), ('Phase vibrato', 13, 14, 13, 17)],
             corner="The Phase 90's lowest notches, with its FETs off, sit at 58 and 341 Hz. Noon covers about the same sweep as a Phase 90."),
        dict(key='vibe', group='Phasers and filters', name='Vibe', kind='Lamp throb', bench='Shin-ei Uni-Vibe',
             what="Four stages share one lamp but sit far apart, set by the Uni-Vibe's 15 nF, 220 nF, 470 pF and 4.7 nF capacitors. The lamp flashes in short peaks, and the photocells react fast and recover slowly. That uneven pull is the throb.",
             mix="noon is the Uni-Vibe's chorus mode. Fully wet is its vibrato mode.",
             knobs=[('Rate', 'lamp speed', lambda p: hz(rate(vi, p))),
                    ('Amount', 'intensity, either way', lambda p: '±%.1f oct' % ((vi['DEPTH_LO'] + vi['DEPTH_SPAN'] * p) * 16)),
                    ('X', 'photocell recovery', lambda p: ms(1000 / (EXP(vi['REL_LO'] + vi['REL_SPAN'] * p) * FS)))],
             presets=[('Slow throb', 8, 11, 17, 12), ('Chorus mode', 10, 10, 14, 12), ('Vibrato mode', 12, 11, 13, 17)],
             corner='With X turned up the photocells never fully recover between flashes, so the sweep hangs near its bright top and dips in short throbs, more so at faster Rates. That is how real photocells behave.'),
        dict(key='flanger', group='Phasers and filters', name='Flanger', kind='Slow jet', bench='EHX Electric Mistress',
             what="A very short delay with 35 % feedback and a triangle sweep slow enough for long ambient passes. X is the flanger's Manual control.",
             mix='noon is the jet sweep. Fully wet is a resonant vibrato.',
             knobs=[('Rate', 'one sweep takes', lambda p: secs(1 / rate(fl, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(fl['DEPTH_MAX'] * p)),
                    ('X', 'centre delay', lambda p: ms((fl['LAG_MIN'] + fl['LAG_SPAN'] * p) * d512))],
             presets=[('Glacial sweep', 7.5, 14, 11, 12), ('Mistress classic', 10, 12, 12, 12), ('Filter matrix', 7, 7, 14, 12)],
             corner="All knobs at noon sweep 1.9 to 4.7 ms, close to a Mistress's 0.8 to 6 ms at full depth. The Mistress's Color knob sets the feedback. Here the feedback is fixed. With no Amount, X sets a fixed comb, like the Mistress's Filter Matrix mode."),
        dict(key='harmonic', group='Tremolo', name='Harmonic Tremolo Sine', kind='Low and high bands in turn', bench='Fender brownface, Strymon Flint',
             what='The signal splits at 300 Hz into a low and a high band, and the two bands swell in turn. The tone sways between dark and bright while the level stays fairly steady. X morphs the wave from a sine into a square, like the Boss TR-2\'s Wave knob.',
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which makes it shallower.',
             knobs=[('Rate', '', lambda p: hz(rate(tr, p))),
                    ('Amount', 'how far each band dips', lambda p: pct(tr['DEPTH_LO'] + tr['DEPTH_SPAN'] * p)),
                    ('X', 'wave', wave('sine', 'rounded square'))],
             presets=[('Gentle pulse', 11, 12, 10, 17), ('Brownface', 13, 14, 12, 17), ('Slow sway', 8, 15, 7, 17)],
             corner="Fender's harmonic bands come from two overlapping filters that meet near 250 Hz. This patch splits the signal cleanly at 300 Hz, so the two bands add up to the dry signal."),
        dict(key='harmonictri', group='Tremolo', name='Harmonic Tremolo Tri', kind='Low and high bands in turn, triangle', bench='Fender brownface, Boss TR-2',
             what="Harmonic Tremolo Sine with a triangle LFO, the shape the TR-2's Wave knob starts from. X morphs the wave from a triangle into a square. A sine lingers at its peaks. A triangle moves at a steady speed and turns sharply, so each swell is a straight ramp.",
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which makes it shallower.',
             knobs=[('Rate', '', lambda p: hz(rate(tt, p))),
                    ('Amount', 'how far each band dips', lambda p: pct(tt['DEPTH_LO'] + tt['DEPTH_SPAN'] * p)),
                    ('X', 'wave', wave('triangle', 'trapezoid'))],
             presets=[('Gentle pulse', 11, 12, 10, 17), ('Brownface', 13, 14, 12, 17), ('Slow sway', 8, 15, 7, 17)],
             corner='Everything but the wave shape is Harmonic Tremolo Sine, including the knob ranges and presets, so the two compare directly.'),
        dict(key='tremolo', group='Tremolo', name='Tremolo Sine', kind='Volume tremolo', bench='Boss TR-2',
             what='A plain tremolo that swings the volume. X morphs the wave from a sine into a square, like the TR-2\'s Wave knob, so the pulse goes from a soft throb to a hard chop.',
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which makes it shallower.',
             knobs=[('Rate', '', lambda p: hz(rate(vt, p))),
                    ('Amount', 'how far the volume dips', lambda p: pct(vt['DEPTH_LO'] + vt['DEPTH_SPAN'] * p)),
                    ('X', 'wave', wave('sine', 'rounded square'))],
             presets=[('Soft throb', 10, 13, 7, 17), ('Rounded pulse', 12, 15, 12, 17), ('Hard chop', 14, 17, 17, 17)],
             corner="The TR-2's Wave knob starts from a triangle, and Tremolo Sine starts from a sine. Tremolo Tri starts from the triangle. At full X each edge of the square takes 3 ms at 6 Hz."),
        dict(key='tremolotri', group='Tremolo', name='Tremolo Tri', kind='Volume tremolo, triangle', bench='Boss TR-2',
             what="Tremolo Sine with a triangle LFO, the shape the TR-2's Wave knob starts from. X morphs the wave from a triangle into a square. A sine lingers at its peaks. A triangle moves at a steady speed and turns sharply, so each swell is a straight ramp.",
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which makes it shallower.',
             knobs=[('Rate', '', lambda p: hz(rate(vtt, p))),
                    ('Amount', 'how far the volume dips', lambda p: pct(vtt['DEPTH_LO'] + vtt['DEPTH_SPAN'] * p)),
                    ('X', 'wave', wave('triangle', 'trapezoid'))],
             presets=[('Soft throb', 10, 13, 7, 17), ('Rounded pulse', 12, 15, 12, 17), ('Hard chop', 14, 17, 17, 17)],
             corner='Everything but the wave shape is Tremolo Sine, including the knob ranges and presets, so the two compare directly. At full X each edge of the square takes 5 ms at 6 Hz.'),
        dict(key='slicer', group='Tremolo', name='Slicer', kind='Tremolo in a pattern', bench='Boss SL-2',
             what="Tremolo Sine at full X, counted in bars of sixteen cycles. A cycle with a slice pulses like Tremolo's square. A rest keeps the volume down for the whole cycle. X picks one of eight patterns, so the chop plays a rhythm, not a steady pulse.",
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which fills the rests.',
             knobs=[('Rate', 'one cycle per step', lambda p: hz(rate(si, p))),
                    ('Amount', 'how far the volume dips', lambda p: pct(si['DEPTH_LO'] + si['DEPTH_SPAN'] * p)),
                    ('X', 'pattern', lambda p: SLICES[min(int(p * 8), 7)])],
             presets=[('Gallop', 12, 15, 9, 17), ('Clave', 13, 17, 12.5, 17), ('Stutter', 14, 14, 16.5, 17)],
             corner="Each eighth of the X knob is one pattern, and every pattern has rests, since Tremolo Sine already plays a steady pulse. Rate and Amount work as on Tremolo Sine, so a bar at noon takes 3.7 s. The SL-2 has 88 patterns, set by its Type and Variation knobs, with Attack, Duty and tap tempo."),
        dict(key='ratchet', group='Tremolo', name='Ratchet', kind='Tremolo with drum rolls', bench=None,
             what='A tremolo whose beats roll now and then. At the start of a cycle it may play two, three or four quick pulses in place of one, or skip the pulse. X sets the odds. A roll always fills one cycle, so the beat never drifts.',
             mix='fully wet is the full effect. Less Mix blends steady dry signal back in, which makes it shallower.',
             knobs=[('Rate', '', lambda p: hz(rate(ra, p))),
                    ('Amount', 'how far the volume dips', lambda p: pct(ra['DEPTH_LO'] + ra['DEPTH_SPAN'] * p)),
                    ('X', 'odds a cycle rolls', lambda p: odds(p * p, never='never', every='every cycle'))],
             presets=[('Rare rolls', 12, 15, 10, 17), ('Drum fill', 13, 16, 13, 17), ('Machine gun', 11, 17, 16, 17)],
             corner="A roll is two, three or four pulses or a skipped beat, with equal odds. Rate and Amount work as on Tremolo Sine. The wave is Tremolo Sine's at about 2:00 X, a rounded square, so the quick pulses stay soft enough not to click."),
        dict(key='juliatri', group='Chorus and vibrato', name='Julia Tri', kind='Chorus / vibrato, triangle', bench='Walrus Audio Julia',
             what="Julia with a triangle LFO, the other shape on the Julia's switch. A sine eases in and out at its turns. A triangle moves at a steady speed and turns sharply, so the pitch holds a fixed detune on each half of the cycle and flips at the turns.",
             mix='noon is chorus, fully wet is vibrato, as on Julia.',
             knobs=[('Rate', '', lambda p: hz(rate(jt, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(jt['DEPTH_MAX'] * p * p)),
                    ('X', 'centre delay', lambda p: ms((jt['LAG_MIN'] + jt['LAG_SPAN'] * p) * 1000))],
             presets=[('Classic BBD chorus', 10, 13, 12, 12), ('Seesaw vibrato', 13, 13, 10, 17), ('Slow detune swing', 8, 14, 14, 12)],
             corner='Everything but the wave shape is Julia, including the knob ranges, so the two compare directly.'),
        dict(key='detune', group='Chorus and vibrato', name='Detune', kind='Pitch-shifted double', bench='DigiTech Whammy Detune, Eventide MicroPitch',
             what='Holds one copy a few cents sharp. Against the dry signal it beats steadily and sounds wide and thick, with no wobble. Two read points take turns so the pitch shifter never clicks.',
             mix='noon is the doubled detune. Fully wet is the guitar slightly sharp.',
             knobs=[('Rate', 'drift of the detune', lambda p: hz(rate(dt, p))),
                    ('Amount', 'detune, sharp', lambda p: '%.0f cents' % (50 * p)),
                    ('X', 'delay before the copy', lambda p: ms(dt['LAG_MAX'] * p * 4096 / FS * 1000))],
             presets=[('Subtle double', 8, 10, 9, 12), ('Wide detune', 10, 12, 12, 13), ('Seasick slapback', 13, 15, 15, 12)],
             corner='The drift swings the detune 30 % either way, so even the slowest Rate is not perfectly static.'),
        dict(key='filter', group='Phasers and filters', name='Filter', kind='Swept resonant filter', bench=None,
             what='A resonant lowpass around 450 Hz that rings a little at its cutoff. The LFO sweeps it, and picking harder pushes it open. X sets how sluggishly it follows your picking, from a quacky auto-wah to slow blooms.',
             mix='fully wet for the synth sound. Mix at noon blends the dry signal back under the sweep.',
             knobs=[('Rate', 'LFO speed', lambda p: hz(rate(fi, p))),
                    ('Amount', 'LFO sweep, either way', lambda p: '±%.1f oct' % (fi['DEPTH_MAX'] * 16 * p)),
                    ('X', 'follows your picking in', lambda p: follow(fi['ENV_LO'] + fi['ENV_SPAN'] * p))],
             presets=[('Slow synth sweep', 8, 14, 12, 17), ('Auto-wah', 12, 7, 7, 17), ('Breathing pad', 9, 12, 16, 15)],
             corner='A hard pick opens the filter about two octaves. The resonant peak is about 5 dB, low enough that a hot low note does not clip.'),
        dict(key='warp', group='Chorus and vibrato', name='Warp', kind='Skewed vibrato', bench='Chase Bliss Warped Vinyl',
             what='A chorus whose LFO rises fast and falls slowly, so the pitch lurches one way and drifts back, like a warped record. Two 4.5 kHz lowpass stages give it a worn tone.',
             mix='noon is a lurching chorus. Fully wet is a warped vibrato.',
             knobs=[('Rate', '', lambda p: hz(rate(wp, p))),
                    ('Amount', 'swing, share of 7 ms', lambda p: pct(wp['DEPTH_MAX'] * p * p)),
                    ('X', 'share of the cycle rising', lambda p: pct(0.5 - wp['SKEW_MAX'] * p))],
             presets=[('Warped record', 10, 13, 14, 17), ('Lurching chorus', 11, 13, 15, 12), ('Gentle warp', 9, 12, 11, 12)],
             corner="X here is how far the fall lags behind the rise. At 7:00 the wave is even, like Julia's. The Warped Vinyl can skew both ways. This patch skews one way."),
        dict(key='tunnel', group='Freezes and drones', name='Tunnel', kind='Looping drone', bench='Hologram Microcosm Tunnel',
             what='A short loop of what you just played cycles over and over through two diffusers and a lowpass, so it blurs and darkens into a drone that new playing slowly replaces. A slow wander on the loop length keeps it moving.',
             mix='noon puts the drone under the guitar. Fully wet is the drone alone.',
             knobs=[('Rate', 'loop length', lambda p: ms(EXP(tu['LOOP_LO'] + tu['LOOP_SPAN'] * p) * 1000)),
                    ('Amount', 'hold, feedback', lambda p: pct(tu['FB_LO'] + tu['FB_SPAN'] * p)),
                    ('X', 'how fast it wanders', lambda p: hz(rate(tu, p)))],
             presets=[('Hypnotic loop', 14, 14, 10, 13), ('Endless drone', 10, 16, 8, 13), ('Flutter tunnel', 17, 13, 13, 12)],
             corner='At full Amount a single chord holds for many seconds. The feedback turns itself down only once the loop gets loud.'),
        dict(key='juliasq', group='Chorus and vibrato', name='Julia Square', kind='Chorus / vibrato, rounded square', bench='Walrus Audio Julia',
             what='Julia with a rounded square LFO. A delay-based chorus bends the pitch only while the delay moves, so the pitch rests at normal, swoops as the delay flips to its other side, and rests again. Against the dry signal, the two resting delays give two chorus colours that trade places each half-cycle.',
             mix='noon is a chorus that flips between two colours. Fully wet is a vibrato that swoops and rests.',
             knobs=[('Rate', '', lambda p: hz(rate(jq, p))),
                    ('Amount', 'swing, share of the centre delay', lambda p: pct(jq['DEPTH_MAX'] * p * p)),
                    ('X', 'centre delay', lambda p: ms((jq['LAG_MIN'] + jq['LAG_SPAN'] * p) * 1000))],
             presets=[('Slow colour flip', 8, 14, 13, 12), ('Swoop vibrato', 11, 13, 11, 17), ('Rotary-ish', 14, 12, 12, 13)],
             corner='Each half-cycle rests for two thirds and moves for one third. Everything but the wave shape is Julia, including the knob ranges.'),
        dict(key='octavecloud', group='Grain clouds', name='Octave Down Cloud', kind='Wash with rare octave grains', bench=None,
             what='A grain cloud that feeds back through four diffusers into a smooth bed. Now and then a grain plays at half speed, an octave down, and the feedback can carry it once more, two octaves down. One octave grain in eight plays at double speed instead, an octave up, as a glitch.',
             mix='noon floats the wash under the guitar. Fully wet is the wash alone.',
             knobs=[('Rate', 'grain length', lambda p: ms(EXP(sp['LEN_LO'] + sp['LEN_SPAN'] * p) * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(min(1, sp['P_LO'] + sp['P_SPAN'] * p))),
                    ('X', 'octave grains, 1 in 8 of them up', lambda p: 'none' if p == 0 else '1 in %.0f' % (1 / (sp['ODDS_MAX'] * p)))],
             presets=[('Rare octave drops', 12, 17, 9, 12), ('Octave bed', 10, 17, 13, 13), ('Sparse long grains', 8, 10, 15, 14)],
             corner='At noon the octave down sits about 8 dB under the note. Grains reach 106 ms back, up to 80 % either side, and the feedback is fixed at 50 %. Octave grains start in the nearer part of that scatter, because one random number picks both. The level is set with every grain playing, so at lower Amounts the wash sits quieter.'),
        dict(key='octaveupcloud', group='Grain clouds', name='Octave Up Cloud', kind='Wash with rare octave-up grains', bench=None,
             what='Octave Down Cloud turned upwards. A grain cloud feeds back through four diffusers into a smooth bed, and now and then a grain plays at double speed, an octave up. An octave grain plays once and never feeds back, so it never climbs a second octave, and the bed under it stays plain.',
             mix='noon floats the wash under the guitar. Fully wet is the wash alone.',
             knobs=[('Rate', 'grain length', lambda p: ms(EXP(ou['LEN_LO'] + ou['LEN_SPAN'] * p) * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(min(1, ou['P_LO'] + ou['P_SPAN'] * p))),
                    ('X', 'octave grains', lambda p: 'none' if p == 0 else '1 in %.0f' % (2 / (ou['ODDS_MAX'] * p * (1 + p))))],
             presets=[('Rare octave sparks', 12, 17, 9, 12), ('Octave bed', 10, 17, 13, 13), ('Sparse long grains', 8, 10, 15, 14)],
             corner='At noon the octave up sits about 10 dB under the note. Grains reach 106 ms back, up to 80 % either side, and the feedback is fixed at 50 %. Octave grains start in the nearer part of that scatter, because one random number picks both. The level is set with every grain playing, so at lower Amounts the wash sits quieter.'),
        dict(key='chance', group='Glitch and cut-up', name='Chance', kind='Random catches in an echo', bench="OBNE Parting's Chance",
             what='Only random slices of your playing get into the echo. Each grain of the echo plays its slice forwards or backwards, 50/50, and the repeats smear through two diffusers into a wash.',
             mix='noon layers the catches over the guitar. Fully wet is the catches alone, silent until something is caught.',
             knobs=[('Rate', 'echo time', lambda p: ms(EXP(ch['D_LO'] + ch['D_SPAN'] * (1 - p)) * 1000)),
                    ('Amount', 'slices caught', lambda p: 'none' if p == 0 else 'every slice' if p * p > 0.99 else '1 in %.0f' % (1 / (p * p))),
                    ('X', 'repeats, feedback', lambda p: pct(ch['FB_MAX'] * p))],
             presets=[('Caught fragments', 11, 12, 13, 13), ('Rare ghosts', 8, 10, 15, 13), ('Washed catches', 13, 15, 16, 12)],
             corner='A slice is half the echo time. The level is set with every slice caught, so at lower Amounts Chance sits quieter. The feedback turns itself down as the echo gets loud.'),
        dict(key='shards', group='Glitch and cut-up', name='Shards', kind='Dry cut-up', bench=None,
             what='One voice plays fragments of the last second back to back, each from a random point 50 to 450 ms back. Some fragments play backwards, and some stay silent, which leaves gaps. Short fades keep the cuts clean, and there is no feedback or wash.',
             mix='noon scatters the fragments over the guitar. Fully wet is the cut-up alone, silent in the gaps.',
             knobs=[('Rate', 'fragment length', lambda p: ms(0.5 / EXP(sh['INC_LO'] + sh['INC_SPAN'] * p) / FS * 1000)),
                    ('Amount', 'fragments that play', lambda p: pct(0.5 + 0.5 * p)),
                    ('X', 'share backwards', lambda p: pct(sh['REV_HALF'] * (1 + p)))],
             presets=[('Sparse shards', 11, 7, 9, 14), ('Cut-up tape', 9, 13, 7, 17), ('Backwards confetti', 15, 9, 15, 13)],
             corner='The level is set with every fragment playing, so at lower Amounts Shards sits quieter. Each fade lasts a sixteenth of the fragment.'),
        dict(key='parting', group='Glitch and cut-up', name='Parting', kind='Random catches with octave jumps', bench="OBNE Parting's Chance and Glitch",
             what='Only random slices of your playing get into the echo. At each slice the clock may jump, and a jumped grain plays at double speed, an octave up, or half speed, an octave down. The repeats smear through two diffusers, and a jumped repeat can jump again.',
             mix='noon layers the catches over the guitar. Fully wet is the catches alone, silent until something is caught.',
             knobs=[('Rate', 'echo time', lambda p: ms(EXP(pt['D_LO'] + pt['D_SPAN'] * (1 - p)) * 1000)),
                    ('Amount', 'chance: slices caught', lambda p: odds(p * p)),
                    ('X', 'glitch: clock jumps', lambda p: odds(pt['GLITCH_MAX'] * p * p, every='every slice'))],
             presets=[('Octave ghosts', 11, 12, 12, 13), ('Glitch storm', 14, 15, 15, 12), ('Rare jumps', 9, 13, 10, 13)],
             corner='The Parting also doubles and halves its modulation clock. A wow does not fit in the 128 instructions next to the catches, so this patch keeps to the octave jumps. The repeats are fixed at 60 %. The level is set with every slice caught, so at lower Amounts Parting sits quieter.'),
        dict(key='backwash', group='Grain clouds', name='Backwash', kind='Reversed grain cloud', bench=None,
             what='A grain cloud where every grain plays its slice backwards with a long fade in and out, so notes swell in reversed and blur together. X feeds the cloud back through two diffusers into a wash. A slow wow drifts the pitch 4 cents.',
             mix='noon floats the reversed cloud under the guitar. Fully wet is the cloud alone.',
             knobs=[('Rate', 'grain length', lambda p: ms(0.5 / EXP(bw['INC_LO'] + bw['INC_SPAN'] * p) / FS * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(min(1, bw['P_LO'] + bw['P_SPAN'] * p))),
                    ('X', 'wash, feedback', lambda p: pct(bw['FB_MAX'] * p))],
             presets=[('Reverse tide', 11, 17, 13, 13), ('Backwards fog', 13.5, 17, 16, 14), ('Clean reverse swells', 9.5, 17, 8, 12)],
             corner='Grains reach 86 ms back, up to 40 % either side. A reversed grain reads twice its length of memory, so grains stop at 300 ms. The level is set with every grain playing, so at lower Amounts Backwash sits quieter.'),
        dict(key='tide', group='Grain clouds', name='Tide', kind='Breathing grain cloud', bench=None,
             what='A grain cloud on a slow random tide. At full tide every grain plays and the cloud feeds back into a dense wash. As the tide ebbs, more grains stay silent and the feedback drops, so the cloud thins into sparse, separate fragments. The tide wanders on its own.',
             mix='noon floats the cloud under the guitar. Fully wet is the cloud alone.',
             knobs=[('Rate', 'tide smoothing', lambda p: secs(1 / (EXP(ti['R_LO'] + ti['R_SPAN'] * p) * FS))),
                    ('Amount', 'how far it ebbs', lambda p: pct(p)),
                    ('X', 'how far back it reaches', lambda p: ms(EXP(ti['REACH_LO'] + ti['REACH_SPAN'] * p) * 1000))],
             presets=[('Slow breath', 9, 14, 13, 13), ('Restless sea', 14, 15, 12, 13), ('Dense haze', 11, 8, 14, 13)],
             corner='Grains are 150 ms. At full tide the feedback is 70 %. At the lowest tide about 1 grain in 7 plays and the feedback stops. The level is set at full tide, so an ebbing tide is quieter as well as sparser.'),
        dict(key='catch', group='Glitch and cut-up', name='Catch', kind='Your notes caught in an echo', bench=None,
             what='Each new note you play gets caught in an echo: the next slice of it gets in, and nothing else does. Each grain of the echo plays its slice forwards or backwards, 50/50, and the repeats smear through two diffusers into a wash.',
             mix='noon layers the catches over the guitar. Fully wet is the catches alone, silent until a note is caught.',
             knobs=[('Rate', 'echo time', lambda p: ms(EXP(ca['D_LO'] + ca['D_SPAN'] * p) * 1000)),
                    ('Amount', 'jump that counts as a new note', lambda p: '%.0f dB' % (16 * 20 * math.log10(2) * (ca['J_LO'] - ca['J_SPAN'] * p))),
                    ('X', 'repeats, feedback', lambda p: pct(ca['FB_MAX'] * p))],
             presets=[('Every note echoes', 11, 14, 12, 13), ('Only hard picks', 9, 9, 14, 13), ('Note wash', 13, 13, 16, 12)],
             corner='A slice is half the echo time. A catch starts at the next slice after the note, so it holds the note just after its attack. A note counts once, however long its attack. If notes go uncaught, turn Amount up. If chorus or sustain trigger catches, turn it down.'),
        dict(key='undertow', group='Grain clouds', name='Undertow', kind='Reversed cloud that ducks', bench=None,
             what='The reversed grain cloud of Backwash. Each grain plays with the odds that Amount sets, so the cloud runs from sparse swells to an unbroken cloud. Each new note pushes the cloud down, further the harder the note starts, up to 20 dB. It stays down for 445 ms, then rises back over half a second. Keep playing and the guitar sits on top. Hold a note or stop, and the cloud comes up around it.',
             mix='noon floats the cloud under the guitar. Fully wet is the cloud alone, which goes quiet while you play.',
             knobs=[('Rate', 'grain length', lambda p: ms(0.5 / EXP(un['INC_LO'] + un['INC_SPAN'] * p) / FS * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(min(1, 0.5 + 0.51 * p))),
                    ('X', 'wash, feedback', lambda p: pct(un['FB_MAX'] * p))],
             presets=[('Fills the gaps', 11, 17, 13, 13), ('Slow undertow', 9.5, 17, 15, 14), ('Sparse swells', 13.5, 8, 11, 13)],
             corner='A new note is the level jumping 2 dB within 15 ms. A 3.5 dB jump sinks the cloud halfway and 5 dB sinks it fully, so a chorused note that wavers barely moves it. The cloud keeps forming while it is down, so it rises full. Unlike Backwash, the grains reach a fixed 150 ms to 350 ms back, and there is no wow.'),
        dict(key='splinter', group='Glitch and cut-up', name='Splinter', kind='Cut-up with octave bends', bench=None,
             what='Shards, with some fragments bent. One voice plays fragments of the last second back to back, each from a random point 50 to 450 ms back, and some stay silent. As X rises, more fragments are bent: half of those play backwards, a quarter an octave up and a quarter an octave down.',
             mix='noon scatters the fragments over the guitar. Fully wet is the cut-up alone, silent in the gaps.',
             knobs=[('Rate', 'fragment length', lambda p: ms(0.5 / EXP(sl['INC_LO'] + sl['INC_SPAN'] * p) / FS * 1000)),
                    ('Amount', 'fragments that play', lambda p: pct(min(1, 0.25 + 0.76 * p))),
                    ('X', 'share bent', lambda p: pct(sl['BEND_MAX'] * p))],
             presets=[('Splintered tape', 12, 15, 14, 14), ('Sparse bends', 10, 10, 11, 13), ('Octave confetti', 15, 14, 17, 13)],
             corner='An octave-up fragment starts one fragment further back, so it ends where a plain one starts. A lowpass at 5 kHz smooths the octave-down steps. The level is set with every fragment playing, so at lower Amounts Splinter sits quieter.'),
        dict(key='cloud', group='Grain clouds', name='Grain Cloud', kind='Random grains at random speeds', bench="Walrus Audio Qi's Grain Cloud",
             what='Two grains take turns, and each new grain draws three things at random. Whether it plays, so the cloud runs from sparse accents to a dense swarm. Where it starts, anywhere in the last second, so the cloud scrambles your last phrase. And how it plays: forwards, backwards, at half speed an octave down, or at double speed an octave up, like a tape. The cloud feeds back through two diffusers, so later grains catch earlier ones.',
             mix='noon sets the cloud around the guitar. Fully wet is the cloud alone, silent between sparse grains.',
             knobs=[('Rate', 'grain length', lambda p: ms(EXP(gc['LEN_LO'] + gc['LEN_SPAN'] * p) * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(gc['P_LO'] + gc['P_SPAN'] * p)),
                    ('X', 'speeds', lambda p: 'x1 %s, x2 %s' % (pct((1 - p) ** 2), pct(p * p)))],
             presets=[('RNDM swarm', 12, 14, 12, 12), ('x2 sparkle', 14, 12, 17, 12), ('Sparse accents', 10, 8, 12, 13)],
             corner="At noon X plays the Qi's RNDM: x1, backwards, x0.5 and x2 a quarter of the grains each. Full X plays every grain at x2, the Qi's x2. Each grain fades over an eighth of its length. The feedback is fixed at 45 %, through a 3.6 kHz lowpass."),
        dict(key='freezeshards', group='Freezes and drones', name='Freeze Shards', kind='Your last note, frozen into fragments', bench="Chase Bliss Onward's Freeze side",
             what="Each new note is recorded for a quarter second, and then the recording freezes. The frozen note plays back as fragments, each from a random point in the note, at normal speed or an octave down, like the Qi's Grain Cloud on a frozen note. The freeze swells in over about half a second, holds for 2 seconds after the note and fades out over 1 more, so it rises when you leave space and ends by itself. Your next note starts a new freeze.",
             mix='noon sets the freeze around the guitar. Fully wet is the freeze alone, silent while you play.',
             knobs=[('Rate', 'fragment length', lambda p: ms(EXP(fs['LEN_LO'] + fs['LEN_SPAN'] * (1 - p)) * 1000)),
                    ('Amount', 'fragments that play', lambda p: pct(fs['P_LO'] + fs['P_SPAN'] * p)),
                    ('X', 'fragments an octave down', lambda p: pct(p))],
             presets=[('Long shards', 8, 13, 7, 12), ('Dense freeze', 10, 16, 9, 12), ('Octave freeze', 9, 14, 15, 12)],
             corner='A new note mutes the freeze within 10 ms. Notes closer than 0.25 s apart never freeze, so the freeze waits for a pause.'),
        dict(key='chanceloop', group='Glitch and cut-up', name='Chance Looper', kind='A loop that catches random slices', bench="OBNE Parting's Chance above noon",
             what='A loop of eight slices runs all the time. At each slice, with the odds that Amount sets, the loop records what you play now in place of what it held, so it slowly turns into a mosaic of the last things you played. At each slice the playback may also glitch: backwards, an octave down or an octave up. A glitch changes only what you hear, never the loop.',
             mix='noon sets the loop around the guitar. Fully wet is the loop alone.',
             knobs=[('Rate', 'loop length', lambda p: secs(8 * EXP(cl['S_LO'] + cl['S_SPAN'] * (1 - p)))),
                    ('Amount', 'chance: slices that record', lambda p: odds(p * p, never='none, the loop holds')),
                    ('X', 'glitch: odds a slice glitches', lambda p: odds(0.5 * p * p, never='never'))],
             presets=[('Slow mosaic', 10, 11, 11, 12), ('Glitch loop', 12, 12, 15, 13), ('Catch and hold', 11, 9, 12, 12)],
             corner='When you stop playing, random slices record silence and the loop empties. Turn Amount down to hold what the loop has. Half the glitches play backwards and a quarter each play an octave down and an octave up. The slice after a glitch always plays plain, so at full X a third of the slices glitch.'),
        dict(key='tempofreeze', group='Freezes and drones', name='Tempo Freeze', kind='Your last note, frozen into fragments on your beat', bench="Chase Bliss Onward's Freeze side",
             what="Each new note is recorded for a quarter second, and then the recording freezes. The frozen note plays back as fragments, each from a random point in the note, at normal speed, an octave down or an octave up. The fragments start on a grid. The grid's beat is the time between your last two notes, and the grid restarts at each note, so the freeze grooves with what you just played. A step longer than 200 ms plays a 200 ms fragment and then rests until the next step. The freeze swells in over about half a second. Two seconds after your last note it fades out over one second, so it ends by itself.",
             mix='noon sets the freeze around the guitar. Fully wet is the freeze alone, silent while you play.',
             knobs=[('Rate', 'grid step', lambda p: ('a quarter beat', 'a third of a beat', 'half a beat', 'a whole beat')[min(int(4 * (1 - p)), 3)]),
                    ('Amount', 'fragments that play', lambda p: pct(tf['P_LO'] + tf['P_SPAN'] * p)),
                    ('X', 'fragments an octave down, up', lambda p: '%s, %s' % (pct(p / 2), pct(p / 2)))],
             presets=[('Quarter beats, dense', 16, 15, 7, 12), ('Triplets with octaves', 13, 14, 13, 12), ('Sparse half beats', 11, 10, 9, 12)],
             corner='The beat is the time between your last two notes when it is 150 ms to 1.95 s. Before your second note the beat is about 500 ms. A note within 150 ms of the last one, such as a strum or a double hit, counts as the same note. A pause longer than 1.95 s keeps the old beat. Each fragment lasts 15/16 of its step, at most 200 ms, and an octave-up fragment lasts half that. A new note mutes the freeze within 10 ms and starts it again. Notes closer than 0.25 s apart never freeze.'),
        dict(key='swarm', group='Freezes and drones', name='Swarm', kind='Cloud of short echoes', bench='EarthQuaker Devices Afterneath',
             what='Up to six echoes sit along one delay line, close together for a cavern or far apart for scattered repeats. The farthest echo feeds back through two diffusers, so the swarm builds into a wash. The spacing glides behind the knob, so turning Rate bends the whole cloud in pitch.',
             mix='noon sets the swarm around the guitar. Fully wet is the swarm alone.',
             knobs=[('Rate', 'echo spacing', lambda p: '%.0f ms' % (EXP(sm['SP_LO'] + sm['SP_SPAN'] * (1 - p)) / 6 * 1000)),
                    ('Amount', 'echoes that play', lambda p: '%.1f' % (1 + 5 * p)),
                    ('X', 'feedback', lambda p: pct(sm['FB_MAX'] * (1 - (1 - p) ** 2)))],
             presets=[('Cavern', 15, 14, 13, 13), ('Scattered repeats', 8, 12, 9, 12), ('Endless swarm', 12, 17, 17, 14)],
             corner='Each echo also has a fixed offset of 0 to 61 ms, so short spacings still scatter instead of ringing as a comb. The echoes are read without interpolation, so a gliding swarm is grainy. The sum is turned down as Amount adds echoes, so the level stays about the same.'),
        dict(key='accentfreeze', group='Freezes and drones', name='Accent Freeze', kind='Freeze that a hard pick replaces', bench="Chase Bliss Dark World's Black mode",
             what='A reverb that holds a frozen pad. Play softly and the pad stays, so you play over it. Pick hard and the old pad clears, and what you play next freezes in its place, so you change the drone by digging in. The first note after a pause counts as a hard pick too.',
             mix='noon plays you over the pad. Fully wet is the pad alone, silent until the first note.',
             knobs=[('Rate', 'how far a pick must rise over your recent picks', lambda p: '+%.1f dB' % ((af['J_LO'] + af['J_SPAN'] * p) * 16 * 6.02)),
                    ('Amount', 'pad decay', lambda p: 'endless' if p > 0.9 else secs(3 * 0.1685 / -math.log10(af['KRT_MAX'] - af['KRT_SPAN'] * (1 - p) ** 4))),
                    ('X', 'how long the pad listens after a hard pick', lambda p: secs(1 / (EXP(af['KW_LO'] + af['KW_SPAN'] * p) * FS)))],
             presets=[('Chord changer', 10, 16, 9, 13), ('Phrase sampler', 13, 14, 16, 12), ('Short-lived pads', 15, 8, 11, 14)],
             corner='The pad is a reverb with a near-unity loop. A hard pick glides the loop gain to zero over about 40 ms and holds it there until 0.4 s, which clears the old pad, then ramps it back over 0.4 s, so the pick click dies with the old pad and the ringing note freezes. No hard pick counts in the 0.8 s after another. The detector compares each pick with a held level of your recent picks, which sinks 3 dB a second.'),
        dict(key='tempostutter', group='Glitch and cut-up', name='Tempo Stutter', kind='Every note stutters on your beat', bench="Chase Bliss Onward's Glitch side",
                     what='Each new note is recorded from just before the pick. The time between your last two notes is the beat, and the slice repeats on a grid of that beat that restarts at each note, so the repeats land on the rhythm you just played. Rate picks the grid step. Each repeat is quieter than the last. X adds glitches: a repeat may play an octave down, play an octave up and half as long, or drop out. The program is silent from each note to its first repeat.',
                     mix='noon sets the repeats around the guitar. Fully wet is the repeats alone, silent between notes.',
                     knobs=[('Rate', 'grid step', lambda p: ('1/4 beat', '1/3 beat', '1/2 beat', '1 beat')[min(3, int(4 * (1 - p)))]),
                            ('Amount', 'repeats: gain each repeat', lambda p: 'endless' if p > 0.99 else pct(tt2['D_LO'] + tt2['D_SPAN'] * p)),
                            ('X', 'glitches', lambda p: odds(3 * tt2['ODD'] * p, every='every repeat'))],
                     presets=[('Sixteenths', 16, 12, 7, 13), ('Glitchy triplets', 13.5, 14, 15, 13), ('Endless half beats', 10.5, 17, 10, 12)],
                     corner='The beat is the time between your last two notes, %s to %s. A note within %s of the last one is ignored, so a strum or a double hit counts once. A gap longer than %s keeps the last beat, and the beat is 500 ms until your second note. A slice is at most 1 s, so a longer step plays the slice and then rests. Each repeat fades in and out over 4 ms.' % (ms(2000 * tt2['T_MIN']), '%.2f s' % (2 * tt2['T_MAX']), ms(2000 * tt2['T_MIN']), '%.2f s' % (2 * tt2['T_MAX']))),
        dict(key='arp', group='Grain clouds', name='Arp', kind='Arpeggiated grains', bench='Hologram Microcosm Arp',
             what='Two grains take turns replaying what you just played, stepping through root, fifth, octave, fifth. A faster grain sounds higher, so the steps come back as an arpeggio of whatever you play. Each step plays with the odds that Amount sets, and a step that does not play is a rest. X feeds the arpeggio back, and the next grains raise it again into wider cascades.',
             mix='noon sets the arpeggio around the guitar. Fully wet is the arpeggio alone.',
             knobs=[('Rate', 'one step every', lambda p: ms(EXP(ar['LEN_HI'] - ar['LEN_SPAN'] * p) * 500)),
                    ('Amount', 'steps that play', lambda p: pct(min(1, ar['P_LO'] + ar['P_SPAN'] * p))),
                    ('X', 'repeats, feedback', lambda p: pct(ar['FB_MAX'] * p))],
             presets=[('Slow arpeggio', 9, 17, 11, 13), ('Sparkle cascade', 12, 17, 15, 12), ('Fast glitter', 15, 17, 12, 12)],
             corner="The Microcosm's Arp has several patterns and follows your note onsets. This patch runs one pattern at a steady rate."),
        dict(key='hold', group='Freezes and drones', name='Hold', kind='Auto-freeze pad', bench=None,
             what='While you play, a light grain cloud follows you. When your playing falls below half its recent peak, recording stops and the grains keep scattering over the 148 ms before the stop, so that moment holds as a pad. Each grain plays with the odds that Amount sets, and a silent grain leaves a gap. A note louder than that threshold lets the pad go with a short crossfade.',
             mix='noon lays the pad under the guitar. Fully wet is the pad alone.',
             knobs=[('Rate', 'grain length', lambda p: ms(EXP(ho['LEN_HI'] - ho['LEN_SPAN'] * p) * 1000)),
                    ('Amount', 'grains that play', lambda p: pct(min(1, ho['ODDS_LO'] + ho['ODDS_SPAN'] * p))),
                    ('X', 'pad fade, time constant', lambda p: 'holds' if p > 0.99 else secs(2 / (0.999 - p) ** 2))],
             presets=[('Chord pad', 10, 17, 17, 13), ('Frozen instant', 9, 17, 17, 14), ('Fading wake', 12, 17, 12, 12)],
             corner='A ringing chord freezes about a second in, while it is still full, because the peak falls back slower than a note dies. Hum and silence below about -60 dB never restart recording, so the pad holds through a pause. The level is set with every grain playing, so with less Amount Hold sits quieter.'),
        dict(key='notestutter', group='Glitch and cut-up', name='Note Stutter', kind='Every note stutters', bench="Chase Bliss Onward's Glitch side",
             what='Each new note is recorded from just before the pick, and the slice repeats right after it, so every note you play stutters in time with your playing. Each repeat is quieter than the last. X adds errors: a repeat may drop out, play backwards, or play at half speed, an octave down. The program stays silent while a note records.',
             mix='noon sets the stutters around the guitar. Fully wet is the stutters alone, silent between notes.',
             knobs=[('Rate', 'slice length', lambda p: ms(EXP(ns['S_LO'] + ns['S_SPAN'] * p) * 1000)),
                    ('Amount', 'repeats: gain each repeat', lambda p: 'endless' if p > 0.99 else pct(ns['D_LO'] + ns['D_SPAN'] * p)),
                    ('X', 'errors', lambda p: odds(ns['ERR_MAX'] * p, every='every repeat'))],
             presets=[('Stutter', 13, 12, 10, 13), ('Broken repeats', 12, 14, 16, 13), ('Endless note', 11, 17, 12, 12)],
             corner='A new note is the treble rising 4 dB above its 100 ms level, so it catches arpeggios over ringing strings. A note is caught only after the last one has repeated twice, so fast playing skips notes. At full Amount a slice repeats until the next note.'),
        dict(key='strum', group='Glitch and cut-up', name='Strum', kind='Your last three notes, re-picked', bench="Hologram Microcosm's Strum",
             what='The program keeps your last three notes, each from just before its pick. A clock replays them in turn, newest first, one note per tick, each cut clean. So your last notes come back as a fast arpeggio or a slow chain, with no pitch shifting. Each new note takes over at the next tick and repeats while it moves into its slot, so fast playing stutters each new note, and the chain walks back through the older notes when you leave space.',
             mix='noon sets the chain around the guitar. Fully wet is the chain alone.',
             knobs=[('Rate', 'tick', lambda p: ms(EXP(sr['P_LO'] + sr['P_SPAN'] * p) * 1000)),
                    ('Amount', 'ticks that play', lambda p: pct(1 - sr['REST_MAX'] * (1 - p))),
                    ('X', 'gain each tick', lambda p: 'never fades' if p > 0.99 else pct(sr['D_LO'] + sr['D_SPAN'] * p))],
             presets=[('Quick strum', 14, 17, 12, 12), ('Broken chain', 12, 10, 14, 13), ('Endless arpeggio', 12, 15, 17, 12)],
             issue='Clicks a little when you play fast, more with Rate turned down.',
             corner='A note is caught only after the last one has moved into its slot, 200 ms later, so notes can come five a second. The rests are spread evenly, not at random. At full X the chain loops your last three notes until you play again.'),
        dict(key='roll', group='Glitch and cut-up', name='Buffer Roll', kind='Catches that roll faster and faster', bench=None,
             what='At random slice ends, the program replays the slice you just played, then its first half twice, its first quarter four times and its first eighth eight times, so the catch stutters faster and faster into a buzz. Rolls come in random lengths. Between rolls the program is silent.',
             mix='noon sets the rolls over the guitar. Fully wet is the rolls alone, silent between them.',
             knobs=[('Rate', 'slice length', lambda p: ms(EXP(ro['L_LO'] + ro['L_SPAN'] * p) * 1000)),
                    ('Amount', 'slices that roll', lambda p: pct(ro['P_MAX'] * p)),
                    ('X', 'deepest roll', lambda p: '1 stage' if p < 0.25 else 'up to %d stages' % math.ceil(4 * p - 1e-9))],
             presets=[('Rare rolls', 12, 10, 15, 12), ('Drum fill', 13, 14, 17, 13), ('Repeat the slice', 10, 12, 7, 12)],
             issue='Clicks inside a roll with X at 5:00, less often with Rate at 7:00. The click comes from freezing the buffer.',
             corner='Each stage lasts one slice, so a four-stage roll lasts four slices. Each repeat fades over 2 ms. The slices run on a free clock, not on your notes.')
    ]
    assert all(p['group'] in SLUG for p in every), 'a patch names a group that is not in GROUPS'
    assert sorted(p['key'] for p in every) == sorted(ORDER), 'ORDER must list every patch once'
    every.sort(key=lambda p: ORDER.index(p['key']))
    return every


def sentence(text):
    return text[:1].upper() + text[1:]


def dial(h):
    return '<span class="dial" style="--a:%gdeg" aria-hidden="true"></span>' % ((h - 12) * 30)


def card(pt, places=(), live=False):
    """One patch as an <article>. places lists (bank title, Mode) for each bank that holds it.
    live adds the controls that docs/player.js plays the patch with."""
    e = html.escape
    # The pedal's order is Control 1 Rate, Control 2 X, Control 3 Amount.
    rate, amount, x = pt['knobs']
    knobs = [rate, x, amount]
    rows = ''.join(
        '<tr><th scope="row"><b>%s</b><span>Control %d%s</span></th><td data-at="7:00">%s</td><td class="noon" data-at="Noon">%s</td><td data-at="5:00">%s</td></tr>'
        % (e(n), i + 1, ' · ' + e(sub) if sub else '', e(f(0.0)), e(f(0.5)), e(f(1.0)))
        for i, (n, sub, f) in enumerate(knobs))
    presets = ''
    for name, r, a, x, mix in pt['presets']:
        cells = ''
        for (label, _, f), h in zip(knobs + [('Mix', '', None)], (r, x, a, mix)):
            value = '' if f is None else '<small>%s</small>' % e(f(knob(h)))
            cells += ('<div class="cell"><span class="knob">%s</span>%s<b>%s</b>%s</div>'
                      % (label, dial(h), clock(h), value))
        presets += '<li class="preset"><span class="name">%s</span>%s</li>' % (e(name), cells)
    tags = ''.join('<span class="tag">%s bank · Mode %d</span>' % (e(b), m) for b, m in places)
    bench = '\n        <p class="bench"><span>Modelled on</span> %s</p>' % e(pt['bench']) if pt['bench'] else ''
    tags = '\n        <div class="tags">%s</div>' % tags if tags else ''
    issue = '\n      <p class="issue"><b>Known issue</b> %s</p>' % e(pt['issue']) if 'issue' in pt else ''
    hear = ''
    if live:
        sets = settings(pt)
        buttons = ''.join('<button class="set" type="button" aria-pressed="%s" data-knobs="%s">%s</button>'
                          % (str(n == 'Noon').lower(), ' '.join('%g' % k for k in ks), e(n)) for n, ks in sets)
        turns = ''.join('<label>%s<input type="range" min="0" max="1" step="0.01" value="%g" autocomplete="off"><output>%s</output></label>'
                        % (n, k, clock(7 + 10 * k)) for n, k in zip(('Rate', 'X', 'Amount', 'Mix'), dict(sets)['Noon']))
        hear = ('\n      <div class="hear" role="group" aria-label="Listen to %s"><button class="play" type="button">Play</button>'
                '<div class="turn">%s</div><div class="sets">%s</div></div>' % (e(pt['name']), turns, buttons))
    return f'''
    <article class="patch g-{SLUG[pt['group']]}" id="{e(pt['key'])}">
      <header class="head">
        <h3>{e(pt['name'])}</h3>
        <p class="kind">{e(pt['kind'])}</p>{bench}{tags}
      </header>
      <p class="what">{e(pt['what'])}</p>{hear}{issue}
      <p class="mix"><b>Mix</b> {e(sentence(pt['mix']))}</p>
      <div class="table-wrap"><table class="ranges">
        <thead><tr><th scope="col">Knob</th><th scope="col">7:00</th><th scope="col">Noon</th><th scope="col">5:00</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      <div class="presets"><h4>Presets</h4><ul>{presets}</ul></div>
      <details class="details"><summary>Details</summary><p>{e(pt['corner'])}</p></details>
    </article>'''


FONTS = '''<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:wght@400;700&family=Big+Shoulders+Display:wght@700;800&family=IBM+Plex+Mono:wght@400;500&display=swap">
<link rel="stylesheet" href="guide.css">
'''

SOURCES = (
    ('Dytronics Tri-Stereo Chorus manual (Universal Audio)', 'https://media.uaudio.com/support/manuals/dd/Dytronics%20Tri-Stereo%20Chorus%20Manual.pdf'),
    ('Fairfield Circuitry Shallow Water spec sheet', 'https://cdn.shopify.com/s/files/1/0234/8231/files/KFM-specs.pdf'),
    ('Strymon Deco manual', 'https://www.strymon.net/manuals/Deco_UserManual_REVC.pdf'),
    ('Virtins, wow and flutter measurement', 'https://www.virtins.com/doc/Wow-and-Flutter-Measurement-using-Multi-Instrument.pdf'),
    ('Hologram Electronics Microcosm', 'https://www.hologramelectronics.com/microcosm'),
    ('Old Blood Noise Endeavors Parting', 'https://coastsonic.com/products/old-blood-noise-endeavors-x-emily-hopkins-parting-glitch-device'),
    ('ElectroSmash, MXR Phase 90 analysis', 'https://web.archive.org/web/2024/https://www.electrosmash.com/mxr-phase90'),
    ('Geofex, The Technology of the Uni-Vibe', 'http://www.geofex.com/Article_Folders/univibe/univtech.htm'),
    ('Darabundit et al., Uni-Vibe model, DAFx-19', 'https://ccrma.stanford.edu/~champ/files/DAFx2019_paper_31.pdf'),
    ('Ralf Metzger, Electric Mistress measurements', 'http://www.metzgerralf.de/elekt/stomp/mistress/measure.shtml'),
    ('David Morrin, Fender harmonic vibrato', 'https://sites.google.com/site/davidmorrinoldsite/home/trouble/trouble-amps/fender-harmonic-vibrato'),
    ('Boss TR-2 Wave control', 'https://www.adorama.com/bstr2.html'),
    ('Boss SL-2 patterns', 'https://in.boss.info/products/sl-2/'),
)


def places(key):
    return [(title, keys.index(key) + 1) for _, title, _, keys in banks() if key in keys]


def page():
    """The catalogue: the banks, an index of every patch, then every card by group."""
    e = html.escape
    every = patches()
    by_key = {p['key']: p for p in every}
    groups = [(g, slug, [p for p in every if p['group'] == g]) for g, slug in GROUPS]

    bank_html = ''
    for slug, title, about, keys in banks():
        slots = ''.join('<li><a href="#%s"><span class="n">%d</span><b>%s</b><span>%s</span></a></li>'
                        % (k, i + 1, e(by_key[k]['name']), e(by_key[k]['kind'])) for i, k in enumerate(keys))
        bank_html += f'''
      <div class="bank" id="bank-{slug}">
        <h3>{e(title)}</h3>
        <p>{e(about)}</p>
        <ol class="slots">{slots}</ol>
        <p class="cmd"><code>make flash BANK={slug}</code></p>
      </div>'''

    index = ''.join('<div class="g-%s"><h3><a href="#group-%s">%s</a></h3><ul>%s</ul></div>'
                    % (slug, slug, e(g), ''.join('<li><a href="#%s">%s</a></li>' % (p['key'], e(p['name'])) for p in ps))
                    for g, slug, ps in groups)
    nav = ''.join('<a href="#group-%s">%s</a>' % (slug, e(g)) for g, slug, _ in groups)
    sections = ''.join(f'''
  <section class="group g-{slug}" id="group-{slug}" aria-labelledby="{slug}-h">
    <h2 id="{slug}-h">{e(g)}</h2>{''.join(card(p, places(p['key']), live=True) for p in ps)}
  </section>''' for g, slug, ps in groups)
    sources = ''.join('<li><a href="%s">%s</a></li>' % (e(u), e(t)) for t, u in SOURCES)
    n = len(every)
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Mischief · FV-1 programs for the PedalPCB Arachnid</title>
<meta name="description" content="{n} open-source Spin FV-1 programs for the PedalPCB Arachnid: glitch, grain clouds, freezes, chorus, phasers and tremolo. Listen to every one in the browser.">
<link rel="canonical" href="{SITE}">
<meta property="og:type" content="website">
<meta property="og:url" content="{SITE}">
<meta property="og:title" content="Mischief: {n} glitch and modulation programs for the Spin FV-1">
<meta property="og:description" content="Listen to every patch in the browser, then flash eight of them to your pedal from a Mac.">
<meta property="og:image" content="{SITE}img/social.png">
<meta property="og:image:alt" content="The Mischief catalogue">
<meta name="twitter:card" content="summary_large_image">
{FONTS}</head>
<body>
<header class="hero">
  <p class="eyebrow">PedalPCB Arachnid · Spin FV-1</p>
  <h1>Mischief</h1>
  <p class="lede">{n} programs for the Arachnid's FV-1: glitch, grain clouds, freezes, chorus, phasers and tremolo. The Arachnid holds eight at a time, one per Mode position. Listen to each one here, then flash one of the two banks or pick your own eight.</p>
  <p class="links"><a class="button" href="{REPO}">Source and flashing guide</a></p>
</header>
<nav class="jump" aria-label="Sections"><a href="#banks">Banks</a>{nav}</nav>
<main>
  <section id="banks" aria-labelledby="banks-h">
    <h2 id="banks-h">Banks</h2>
    <div class="banks">{bank_html}
    </div>
  </section>

  <section id="patches" aria-labelledby="patches-h">
    <h2 id="patches-h">All patches</h2>
    <p class="hint">Each card shows what Control 1 to 3 set, with the value at 7:00, noon and 5:00, and three settings to start from.</p>
    <p class="hint">Press Play on a card and turn its knobs while it sounds. The buttons under the knobs are the card's presets. Your browser runs the patch's own machine code in a simulator of the FV-1. The simulator was checked against recordings of a real Arachnid, but the pedal can still sound different.</p>
    <p class="hint">The guitar is synthesized. To hear the patches on your own playing, pick a recording of a dry guitar. Its first minute plays in a loop, and the file stays on your device.</p>
    <p class="own"><label for="own">Your recording</label> <input id="own" type="file" accept="audio/*"> <span id="own-status" role="status"></span></p>
    <div class="index">{index}</div>
  </section>
{sections}
</main>
<footer>
  <h2>Sources</h2>
  <p>The models lean on these manuals and measurements.</p>
  <ul>{sources}</ul>
  <p>Mischief is on <a href="{REPO}">GitHub</a>. This page is generated from the patch files by <code>tools/guide.py</code>.</p>
</footer>
<script type="module" src="player.js"></script>
</body>
</html>
'''


def main():
    import listen  # listen.py loads the simulator, which the flasher's cards do not need

    text = page()  # an error here leaves the old page in place
    Path('docs/index.html').write_text(text)
    live = {'peak': listen.PEAK, 'gain': listen.GAIN, 'patches': {p['key']: words(p['key']) for p in patches()}}
    Path('docs/live.json').write_text(json.dumps(live, separators=(',', ':')) + '\n')
    xs = listen.clip_samples('guitar')
    with wave.open('docs/guitar.wav', 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(listen.FS)
        w.writeframes(struct.pack('<%dh' % len(xs), *(round(x / listen.PEAK * 32767) for x in xs)))


if __name__ == '__main__':
    main()
