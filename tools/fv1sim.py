"""Run assembled FV-1 machine code in software and check each patch.

The FV-1 has no debugger. A wrong scale factor or sign only shows up as a bad
sound after a chip swap. This file executes the assembled program with the
FV-1's fixed-point rules: a 24-bit accumulator that saturates at +-1.0,
truncating multiplies, and delay addresses relative to a pointer that moves
one sample per sample. It implements only the instructions the patches use.

Run it with `make check`, or name patches: `python3 tools/fv1sim.py phaser vibe`.
"""
import itertools
import math
import random
import struct
import subprocess
import sys
import tempfile

ONE = 1 << 23
TARGET_DB = 0.9  # Julia's wet level for a guitar-like signal, which matched the dry level by ear
MAX, MIN = ONE - 1, -ONE
ADCL, ADCR, DACL, DACR, ADDR_PTR = 0x14, 0x15, 0x16, 0x17, 0x18
REG0 = 0x20


def sext(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def sat(v):
    return MAX if v > MAX else MIN if v < MIN else v


def to24(v):
    return v & 0xFFFFFF


def from24(v):
    return sext(v, 24)


def decode(word):
    op = word & 0x1F
    if op in (0b00000, 0b00010, 0b00011):  # rda, wra, wrap
        return op, (word >> 5) & 0x7FFF, sext(word >> 21, 11), 9
    if op == 0b00001:  # rmpa
        return op, 0, sext(word >> 21, 11), 9
    if op in (0b00100, 0b00101, 0b00110, 0b01001, 0b01010):  # rdax rdfx wrax maxx mulx
        return op, (word >> 5) & 0x3F, sext(word >> 16, 16), 14
    if op in (0b01011, 0b01100, 0b01101):  # log exp sof
        return op, sext((word >> 5) & 0x7FF, 11) << 13, sext(word >> 16, 16), 14
    if op in (0b01110, 0b01111, 0b10000):  # and or xor
        return op, (word >> 8) & 0xFFFFFF, 0, 0
    if op == 0b10001:  # skp
        return op, (word >> 27) & 0x1F, (word >> 21) & 0x3F, 0
    raise ValueError('instruction 0x%08x is not simulated' % word)


def load(asm):
    with tempfile.NamedTemporaryFile(suffix='.bin') as f:
        subprocess.run(['asfv1', '-q', '-b', asm, f.name], check=True)
        words = struct.unpack('>128I', f.read())
    return [decode(w) for w in words]


def run(prog, pots, samples, probe=()):
    """Run prog on input samples (floats). Returns DACL and probed registers per sample.

    pots is (Rate, Amount, X). Rate is on POT0, X on POT1 and Amount on POT2,
    the Arachnid's knob order.
    """
    regs = [0] * 64
    mem = [0] * 32768
    ptr = 0
    out, probed = [], []
    for n, x in enumerate(samples):
        for pot, p in zip((0x10, 0x12, 0x11), pots):
            regs[pot] = min(int(p * ONE), MAX)
        regs[ADCL] = regs[ADCR] = sat(int(x * ONE))
        acc = pacc = lr = 0
        pc = 0
        while pc < len(prog):
            op, a, c, fb = prog[pc]
            pc += 1
            prev = acc
            if op == 0b00000:
                lr = mem[(a + ptr) & 0x7FFF]
                acc = sat(acc + ((lr * c) >> fb))
            elif op == 0b00001:
                lr = mem[(((regs[ADDR_PTR] >> 8) & 0x7FFF) + ptr) & 0x7FFF]
                acc = sat(acc + ((lr * c) >> fb))
            elif op == 0b00010:
                mem[(a + ptr) & 0x7FFF] = acc
                acc = sat((acc * c) >> fb)
            elif op == 0b00011:
                # wrap: the allpass write, ACC * C plus the last value read
                mem[(a + ptr) & 0x7FFF] = acc
                acc = sat(((acc * c) >> fb) + lr)
            elif op == 0b00100:
                acc = sat(acc + ((regs[a] * c) >> fb))
            elif op == 0b00101:
                acc = sat((((acc - regs[a]) * c) >> fb) + regs[a])
            elif op == 0b00110:
                regs[a] = acc
                acc = sat((acc * c) >> fb)
            elif op == 0b01001:
                acc = max(abs((regs[a] * c) >> fb), abs(acc))
            elif op == 0b01010:
                acc = sat((acc * regs[a]) >> 23)
            elif op == 0b01011:
                # log2(|ACC|) / 16, floored at -16 like the hardware's S4.19 range.
                l2 = math.log2(abs(acc) / ONE) if acc else -16.0
                acc = sat(int(math.floor(c / 16384 * max(l2, -16.0) / 16 * ONE)) + a)
            elif op == 0b01100:
                acc = sat(int(math.floor(c / 16384 * 2.0 ** (16 * acc / ONE) * ONE)) + a)
            elif op == 0b01101:
                acc = sat(((acc * c) >> fb) + a)
            elif op == 0b01110:
                acc = from24(to24(acc) & a)
            elif op == 0b01111:
                acc = from24(to24(acc) | a)
            elif op == 0b10000:
                acc = from24(to24(acc) ^ a)
            elif op == 0b10001:
                flags = (
                    (acc < 0) * 0x01 | (acc >= 0) * 0x02 | (acc == 0) * 0x04
                    | ((acc < 0) != (pacc < 0)) * 0x08 | (n > 0) * 0x10
                )
                if a & flags == a:
                    pc += c
            pacc = prev if op != 0b10001 else pacc
        out.append(regs[DACL] / ONE)
        probed.append([regs[r] for r in probe])
        ptr = (ptr - 1) & 0x7FFF
    return out, probed


def onepole(xs, k):
    y, ys = 0.0, []
    for x in xs:
        y += k * (x - y)
        ys.append(y)
    return ys


def sine(f, amp, n):
    return [amp * math.sin(2 * math.pi * f * i / 32768) for i in range(n)]


def rms(xs):
    return math.sqrt(sum(v * v for v in xs) / len(xs))


def guitarish(n, level=0.2):
    """White noise through two 1.2 kHz lowpass stages, scaled to an RMS of level."""
    rng = random.Random(1)
    xs = onepole(onepole([rng.uniform(-1, 1) for _ in range(n)], 0.2), 0.2)
    k = level / rms(xs)
    return [x * k for x in xs]


def level_db(prog, pots, n=16000):
    """Wet level over input level, in dB, for a guitar-like signal."""
    x = guitarish(n)
    out, _ = run(prog, pots, x)
    return 20 * math.log10(rms(out[n // 2:]) / rms(x[n // 2:]))


def peak_delay(out, at):
    return max(range(len(out)), key=lambda i: out[i]) - at


def holds(probed):
    """Whether the first probed register, a repeat gain, ends where it peaked."""
    return probed[-1][0] > 0.9999 * max(p[0] for p in probed)


def check_headroom(prog):
    # A hot humbucker, 1.4 V peak to peak, must not clip at the knob extremes.
    for pots in ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0), (1.0, 1.0, 0.0)):
        out, _ = run(prog, pots, sine(150, 0.5, 12000))
        assert max(abs(v) for v in out) < 0.99, 'clips at knobs %s' % (pots,)


def check_julia(prog):
    raddr = REG0 + 7
    phase = REG0

    # Amount at zero leaves a plain delay that X sets: 32 samples, 210 at noon, 388 at full.
    for lag, want in ((0.0, 32), (0.5, 210), (1.0, 388)):
        imp = [0.0] * 10 + [0.5] + [0.0] * 500
        out, _ = run(prog, (0.5, 0.0, lag), imp)
        got = max(range(len(out)), key=lambda i: out[i]) - 10
        assert abs(got - want) <= 1, 'lag %.1f: delay %d, want %d' % (lag, got, want)

    # A fractional delay must interpolate between samples, not jump.
    tone = [0.5 * math.sin(2 * math.pi * 1000 * n / 32768) for n in range(3000)]
    out, probed = run(prog, (0.5, 0.0, 0.3), tone, probe=(raddr,))
    d = probed[-1][0] / 256
    assert 0.2 < d % 1 < 0.8, 'pick an X with a clearly fractional delay, got %.3f' % d
    filt = onepole(tone, 0.784)
    i = int(d)
    ref = onepole([0.0] * (i + 1) + [
        filt[n - i] + (d - i) * (filt[n - i - 1] - filt[n - i]) for n in range(i + 1, len(tone))
    ], 0.784)
    err = max(abs(a - 1.122 * b) for a, b in zip(out[2000:], ref[2000:]))
    assert err < 1e-3, 'interpolated delay off by %.4f' % err

    # Full Amount swings the delay to X's delay * (1 +- 0.729) at the Rate frequency.
    out, probed = run(prog, (1.0, 1.0, 1.0), [0.0] * 24000, probe=(raddr,))
    ds = [p[0] / 256 for p in probed]
    lo, hi = min(ds), max(ds)
    assert abs(lo - 388 * 0.271) < 2 and abs(hi - 388 * 1.729) < 3, 'swing %.1f..%.1f' % (lo, hi)
    mid = (lo + hi) / 2
    ups = [n for n in range(1, len(ds)) if ds[n - 1] < mid <= ds[n]]
    hz = (len(ups) - 1) * 32768 / (ups[-1] - ups[0])
    assert abs(hz - 7.84) < 0.25, 'rate at full is %.2f Hz' % hz

    # The Rate knob covers 0.1 Hz to 7.8 Hz with about 1.8 Hz at noon.
    for pot, want in ((0.0, 0.1), (0.5, 1.84)):
        _, probed = run(prog, (pot, 0.0, 0.0), [0.0] * 64, probe=(phase,))
        step = probed[-1][0] - probed[-2][0]
        hz = step * 65536 / ONE
        assert abs(hz - want) < want * 0.1, 'rate at %.1f is %.3f Hz, want %.2f' % (pot, hz, want)

    # The wet signal comes out 1 dB above the input, without clipping.
    out, _ = run(prog, (0.5, 0.5, 0.5), [0.8 * math.sin(2 * math.pi * 100 * n / 32768) for n in range(4000)])
    peak = max(abs(v) for v in out[2000:])
    assert abs(peak - 0.8 * 1.122) < 0.03, 'output peak %.3f for a 0.8 input' % peak


def check_ensemble(prog):
    lag_d, depth = 387, 0.729
    # Amount at zero stacks all three voices on the centre delay, Julia's 1 ms to 11.8 ms.
    for lag, want in ((0.0, 32), (0.5, 210), (1.0, lag_d)):
        out, _ = run(prog, (0.5, 0.0, lag), [0.0] * 10 + [0.5] + [0.0] * 400)
        assert abs(peak_delay(out, 10) - want) <= 1, 'lag %.1f' % lag

    # At phase 0 the triangles sit at 1, -1/3 and -1/3, 120 degrees apart.
    out, _ = run(prog, (0.0, 1.0, 1.0), [0.0] * 10 + [0.5] + [0.0] * 800)
    early = max(range(250, 350), key=lambda i: out[i]) - 10
    late = max(range(600, len(out)), key=lambda i: out[i]) - 10
    assert abs(late - lag_d * (1 + depth)) <= 3 and abs(early - lag_d * (1 - depth / 3)) <= 3, 'voices at %d, %d' % (early, late)
    # Those two voices drift a couple of samples apart within the impulse's
    # travel time, so compare the energy around each tap, not single peaks.
    near = lambda i: sum(abs(v) for v in out[i + 6:i + 15])
    assert near(early) > 1.5 * near(late), 'two voices should share the earlier tap'

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_warble(prog):
    rnd, u = REG0 + 6, REG0 + 12
    # Full Rate ticks every 0.1 to 0.2 s, and each tick holds a new target.
    _, probed = run(prog, (1.0, 1.0, 1.0), [0.0] * 65536, probe=(rnd, u))
    ticks = sum(1 for a, b in zip(probed, probed[1:]) if a[0] != b[0])
    assert 10 <= ticks <= 20, '%d ticks in 2 s' % ticks
    # Full X is 786 samples, and full Amount lets the drift reach 70 % either way.
    ds = [p[1] / ONE * 2048 for p in probed[8000:]]
    assert 786 * 0.3 - 1 < min(ds) and max(ds) < 786 * 1.7 + 1, 'drift %.0f..%.0f' % (min(ds), max(ds))
    assert max(ds) - min(ds) > 300, 'drift spans only %.0f samples' % (max(ds) - min(ds))

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def notch_db(prog, pots, f):
    """Amount of the dry + wet sum at f, which is what Mix at noon hears."""
    x = sine(f, 0.3, 6000)
    out, _ = run(prog, pots, x)
    return 20 * math.log10(rms([a + b / 1.122 for a, b in zip(x[3000:], out[3000:])]) / rms(x[3000:]) / 2 + 1e-9)


def check_phaser(prog):
    # The upper notch is at 2.41 times the stage frequency: 390 Hz at no X, 3.1 kHz at full.
    assert notch_db(prog, (0.5, 0.0, 0.0), 400) < -15
    assert notch_db(prog, (0.5, 0.0, 1.0), 3000) < -10
    assert notch_db(prog, (0.5, 0.0, 0.0), 3000) > -3

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_flanger(prog):
    # Amount at zero leaves the Manual delay, then feedback repeats it at twice the delay.
    for lag, want in ((0.0, 16), (1.0, 197)):
        out, _ = run(prog, (0.0, 0.0, lag), [0.0] * 10 + [0.5] + [0.0] * 400)
        assert abs(peak_delay(out, 10) - want) <= 1, 'lag %.1f' % lag
        echo = out[10 + 2 * want - 3:10 + 2 * want + 4]
        assert 0.25 < max(echo) / max(out) < 0.5, 'feedback echo %.2f' % (max(echo) / max(out))

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def envelope(prog, pots, f, n=40000, blk=256):
    out, _ = run(prog, pots, sine(f, 0.4, n))
    return [max(abs(v) for v in out[i:i + blk]) for i in range(0, n - blk, blk)]


def wave_share(prog, time, f):
    """Share of the tremolo cycle within 10 % of its loudest or quietest level."""
    env = envelope(prog, (0.5, 1.0, time), f, blk=64)
    lo, hi = min(env), max(env)
    return sum(v < lo + 0.1 * (hi - lo) or v > hi - 0.1 * (hi - lo) for v in env) / len(env)


def check_wave(prog, f, rest):
    # X morphs the LFO into a square, like the Boss TR-2's Wave knob. With
    # no X, a sine spends 0.4 of each cycle within 10 % of its top or
    # bottom, and a triangle spends 0.2 there. A square spends nearly all of
    # it there. Noon must stay well short of a square, or most of the knob
    # sounds the same.
    shares = [wave_share(prog, t, f) for t in (0.0, 0.5, 1.0)]
    assert abs(shares[0] - rest) < 0.07 and shares[1] < 0.75 and shares[2] > 0.9, 'wave shares %.2f %.2f %.2f' % tuple(shares)


def check_harmonic(prog, rest):
    # At full Amount the low and high bands dip in turn.
    low, high = envelope(prog, (0.5, 1.0, 0.5), 50), envelope(prog, (0.5, 1.0, 0.5), 4000)
    assert min(low) < 0.1 and min(high) < 0.1 and max(low) > 0.4 and max(high) > 0.4
    lo_mid = (min(low) + max(low)) / 2
    hi_mid = (min(high) + max(high)) / 2
    assert sum((a > lo_mid) == (b > hi_mid) for a, b in zip(low, high)) < len(low) * 0.1, 'bands move together'

    check_wave(prog, 4000, rest)

    # No Amount still dips a little, and the level stays within 1 dB of Julia's.
    db = level_db(prog, (0.5, 0.0, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at no Amount is %.1f dB' % db


def check_tremolo(prog, rest):
    # At full Amount the volume dips to silence and back.
    env = envelope(prog, (0.5, 1.0, 0.5), 1000, blk=64)
    assert min(env) < 0.01 and max(env) > 0.4, 'volume swings %.3f to %.3f' % (min(env), max(env))

    check_wave(prog, 1000, rest)

    # No Amount still dips a little, and the level stays within 1 dB of Julia's.
    db = level_db(prog, (0.5, 0.0, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at no Amount is %.1f dB' % db


SLICES = ('x..x..x..x..x..x', 'x.xxx.xxx.xxx.xx', 'xxx.xxx.xxx.xxx.', 'x..x..x.x..x..x.',
          'x..x..x...x.x...', 'x..x..x...x..x..', 'x.xx..x.x.xx..x.', 'xxxx......x.x...')


def check_slicer(prog):
    ph, step = REG0, REG0 + 1

    def bar(pots):
        """(phase, gain) through each step of the first bar, for a steady input."""
        out, probed = run(prog, pots, [0.5] * 48000, probe=(ph, step))
        steps, last = [[] for _ in range(16)], 0
        for v, (p, s) in zip(out, probed):
            if s >> 18 < last:
                break
            last = s >> 18
            steps[last].append((p, v / (0.5 * 1.122)))
        return steps
    mid = lambda st: next(g for p, g in st if p >= ONE // 4)

    # Rate is Tremolo's, one step per cycle.
    for rate_, want in ((0.0, 1.1), (0.5, 4.32), (1.0, 11.0)):
        _, probed = run(prog, (rate_, 0.0, 0.0), [0.0] * 2000, probe=(ph,))
        f = tremolo_hz(probed, 999, 1999)
        assert abs(f - want) < want * 0.03, '%.2f Hz at Rate %.1f' % (f, rate_)

    # X picks one pattern per eighth of the knob. At full Amount the middle
    # of each step is fully up on a slice and silent on a rest.
    for z, want in enumerate(SLICES):
        got = ''.join('x' if mid(st) > 0.95 else '.' if mid(st) < 0.02 else '?' for st in bar((1.0, 1.0, (z + 0.5) / 8)))
        assert got == want, 'pattern %d plays %s' % (z + 1, got)

    # A slice is one cycle of Tremolo's square: up for half the step, and
    # nearly all of the step within 10 % of up or down.
    steps = bar((1.0, 1.0, 0.0))
    up = sum(g > 0.5 for _, g in steps[0]) / len(steps[0])
    edges = sum(0.1 < g < 0.9 for _, g in steps[0]) / len(steps[0])
    assert abs(up - 0.5) < 0.05 and edges < 0.1, 'a slice is up for %.2f of its step, %.2f on its edges' % (up, edges)

    # Amount sets how far a rest dips, 15 % to 100 %, as on Tremolo.
    for amount, want in ((0.0, 0.85), (1.0, 0.0)):
        rest = mid(bar((1.0, amount, 0.0))[1])
        assert abs(rest - want) < 0.02, 'a rest sits at %.2f with Amount %.1f' % (rest, amount)

    out, _ = run(prog, (1.0, 1.0, 0.0), [0.5] * 4000)
    db = 20 * math.log10(max(out) / 0.5)
    assert abs(db - TARGET_DB) < 1.0, 'level while a slice plays is %.1f dB' % db


def tremolo_hz(probed, a, b):
    """The mean LFO speed from probed phases, one cycle per 0.5."""
    steps = [(probed[n + 1][0] - probed[n][0]) % (ONE // 2) for n in range(a, b)]
    return sum(steps) / len(steps) * 65536 / ONE


def check_ratchet(prog):
    ph, mult = REG0, REG0 + 6
    for rate_, want in ((0.0, 1.1), (0.5, 4.32), (1.0, 11.0)):
        _, probed = run(prog, (rate_, 1.0, 0.0), [0.0] * 3000, probe=(ph,))
        f = tremolo_hz(probed, 1000, 2999)
        assert abs(f - want) < want * 0.03, '%.2f Hz at Rate %.1f' % (f, rate_)

    def cycles(time):
        """(pulses, gain through the cycle) for each cycle after the first."""
        out, probed = run(prog, (1.0, 1.0, time), [0.5] * 120000, probe=(ph, mult))
        g = [v / (0.5 * 1.122) for v in out]
        wraps = [n for n in range(1, len(probed)) if probed[n][0] < probed[n - 1][0]]
        return [(round(4 * probed[a][1] / ONE), g[a:b]) for a, b in zip(wraps, wraps[1:])], g

    # With no X every cycle is one plain pulse. At noon about 1 in 4
    # rolls, and at full X every cycle does, spread over 2, 3, 4 and rests.
    cs, _ = cycles(0.0)
    assert all(n == 1 for n, _ in cs), 'cycles roll with no X'
    cs, _ = cycles(0.5)
    rolled = sum(n != 1 for n, _ in cs) / len(cs)
    assert 0.1 < rolled < 0.4, '%.2f of cycles roll at noon' % rolled
    cs, g = cycles(1.0)
    kinds = [n for n, _ in cs]
    assert 1 not in kinds and all(kinds.count(n) >= 4 for n in (0, 2, 3, 4)), 'rolls at full X: %s' % kinds
    # A roll of n plays n pulses in its cycle, and nothing clicks.
    for n, seg in cs:
        pulses = sum(1 for a, b in zip(seg, seg[1:]) if a < 0.5 <= b)
        assert pulses == n, 'a roll of %d plays %d pulses' % (n, pulses)
    jump = max(abs(a - b) for a, b in zip(g, g[1:]))
    assert jump < 0.03, 'the gain jumps %.3f in one sample' % jump

    env = envelope(prog, (0.5, 1.0, 0.0), 1000, blk=64)
    assert min(env) < 0.01 and max(env) > 0.4, 'volume swings %.3f to %.3f' % (min(env), max(env))
    db = level_db(prog, (0.5, 0.0, 0.0))
    assert abs(db - TARGET_DB) < 1.0, 'level at no Amount is %.1f dB' % db


def strings(picks, n, f=196):
    """Karplus-Strong strings, one per (time in s, gain) pick, n samples long."""
    import listen
    rng = random.Random(3)
    out = [0.0] * n
    for t, g in picks:
        one = [0.0] * n
        listen.pluck(one, int(t * 32768), f, 2.0, rng)
        out = [o + g * v for o, v in zip(out, one)]
    return out


def check_vibe(prog):
    cell, lp = REG0 + 8, REG0 + 9
    # Amount swings the 15 nF stage 0.4 to 2.4 octaves either side of log2(p) = -4.
    for depth, want in ((0.0, 0.4), (1.0, 2.4)):
        _, probed = run(prog, (0.5, depth, 0.0), [0.0] * 60000, probe=(lp,))
        lps = [p[0] / ONE * 16 for p in probed[8000:]]
        assert abs(min(lps) + 4 + want) < 0.3 and abs(max(lps) + 4 - want) < 0.3, 'sweep %.2f..%.2f' % (min(lps), max(lps))
    # With full X the photocell rises in short jumps and falls slowly, so
    # the sweep hangs near its top: its mean sits about half an octave higher
    # than with no X. Rate 0.34 is a 1.7 Hz lamp.
    _, probed = run(prog, (0.34, 0.6, 1.0), [0.0] * 60000, probe=(cell, lp))
    cells = [p[0] for p in probed[8000:]]
    rising = sum(1 for a, b in zip(cells, cells[1:]) if b > a)
    assert rising < 0.45 * len(cells), 'photocell rises %.0f%% of the time' % (100 * rising / len(cells))
    _, fast = run(prog, (0.34, 0.6, 0.0), [0.0] * 60000, probe=(lp,))
    mean = lambda pr, i: sum(p[i] for p in pr[8000:]) / ONE * 16 / (len(pr) - 8000)
    assert mean(probed, 1) - mean(fast, 0) > 0.4, 'X moves the mean sweep %.2f octaves' % (mean(probed, 1) - mean(fast, 0))

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_tape(prog):
    u = REG0 + 9
    # X is exponential: 5 ms, 12 ms at noon, 30 ms.
    for lag, want in ((0.0, 164), (0.5, 402), (1.0, 983)):
        out, _ = run(prog, (0.5, 0.0, lag), [0.0] * 10 + [0.5] + [0.0] * 1100)
        assert abs(peak_delay(out, 10) - want) <= 3, 'lag %.1f' % lag
    # Full Amount swings the head up to 131 samples either side, whatever the X.
    # The full 131 needs a wow peak and a flutter peak at once, so expect at least 105.
    for lag, centre in ((0.0, 164), (1.0, 983)):
        _, probed = run(prog, (1.0, 1.0, lag), [0.0] * 30000, probe=(u,))
        ds = [p[0] / ONE * 2048 for p in probed[5000:]]
        assert centre - 132 < min(ds) < centre - 105 and centre + 105 < max(ds) < centre + 132, 'swing %.0f..%.0f' % (min(ds), max(ds))

    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def grain_ms(prog, pots, inc_reg):
    _, probed = run(prog, pots, [0.0] * 4, probe=(inc_reg,))
    return 0.5 / (probed[-1][0] / ONE) / 32.768


def zc_hz(seg):
    ups = [i for i in range(1, len(seg)) if seg[i - 1] < 0 <= seg[i]]
    return (len(ups) - 1) * 32768 / (ups[-1] - ups[0])


def changed(prog, pots, gain=1.122):
    """How much the output differs from the input at the wet gain, relative to the input."""
    x = guitarish(32768 * 2)
    out, _ = run(prog, pots, x)
    return rms([o - gain * i for o, i in zip(out[16000:], x[16000:])]) / rms(x)


def check_detune(prog):
    # A 440 Hz tone comes out sharp by Amount's cents, plus up to 30 % drift.
    x = sine(440, 0.3, 32768 * 2)
    for depth, lo, hi in ((0.0, -1, 1), (0.5, 24, 34), (1.0, 50, 66)):
        out, _ = run(prog, (0.0, depth, 0.0), x)
        cents = 1200 * math.log2(zc_hz(out[8000:]) / 440)
        assert lo < cents < hi, '%.1f cents at Amount %.1f' % (cents, depth)
    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def pluck(f, n, amp=0.4):
    return [amp * math.exp(-i / 32768 / 1.2) * math.sin(2 * math.pi * f * i / 32768) for i in range(n)]


def check_filter(prog):
    def gain(f, pots, amp=0.05):
        x = sine(f, amp, 12000)
        out, _ = run(prog, pots, x)
        return 20 * math.log10(rms(out[6000:]) / rms(x[6000:]))
    # A quiet signal: lows pass, 2 kHz is cut. Picking hard opens 2 kHz up.
    assert gain(200, (0.5, 0.0, 0.5)) > -3 and gain(2000, (0.5, 0.0, 0.5)) < -15, 'not a lowpass'
    assert gain(2000, (0.5, 0.0, 0.0), 0.4) - gain(2000, (0.5, 0.0, 0.0), 0.05) > 15, 'picking does not open it'
    # Full Amount sweeps a 1 kHz tone through more than 20 dB.
    out, _ = run(prog, (0.5, 1.0, 0.5), sine(1000, 0.05, 32768 * 3))
    env = [max(abs(v) for v in out[i:i + 512]) for i in range(8000, len(out) - 512, 512)]
    assert max(env) > 10 * min(env), 'the LFO barely sweeps'
    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.5, 'level at noon is %.1f dB' % db


def check_warp(prog):
    u = REG0 + 10
    # X shrinks the rising part of each cycle from a half to a tenth.
    for lag, lo, hi in ((0.0, 0.45, 0.55), (1.0, 0.07, 0.14)):
        _, probed = run(prog, (0.8, 1.0, lag), [0.0] * 32768, probe=(u,))
        ds = [p[0] / ONE * 1024 for p in probed[4000:]]
        rising = sum(1 for a, b in zip(ds, ds[1:]) if b > a) / len(ds)
        assert lo < rising < hi, 'rising %.2f of the time at X %.0f' % (rising, lag)
        assert abs(min(ds) - 229 * 0.271) < 3 and abs(max(ds) - 229 * 1.729) < 3, 'swing %.0f..%.0f' % (min(ds), max(ds))
    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_tunnel(prog):
    loop = REG0 + 5
    for rate, want in ((1.0, 60), (0.5, 173), (0.0, 500)):
        _, probed = run(prog, (rate, 0.0, 0.0), [0.0] * 4, probe=(loop,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.02, 'loop at Rate %.1f' % rate
    # A burst dies within a second with no Amount, and holds as a drone at full Amount.
    x = guitarish(9830) + [0.0] * 32768 * 6
    after = lambda out, t: rms(out[9830 + int(t * 32768):9830 + int(t * 32768) + 3000])
    out, _ = run(prog, (0.5, 0.0, 0.3), x)
    assert after(out, 1) < 0.01, 'no Amount still holds'
    out, _ = run(prog, (0.5, 1.0, 0.3), x)
    assert after(out, 5) > 0.3 * after(out, 1), 'full Amount does not hold'
    # The wander glides between samples. A read that jumps whole samples adds
    # a hash, which shows in the fourth difference of a clean 500 Hz tone.
    for pots in ((0.5, 0.0, 1.0), (0.7, 1.0, 0.3)):
        out, _ = run(prog, pots, sine(500, 0.3, 32768))
        seg = out[16384:]
        d4 = [seg[i - 2] - 4 * seg[i - 1] + 6 * seg[i] - 4 * seg[i + 1] + seg[i + 2] for i in range(2, len(seg) - 2)]
        assert rms(d4) < 0.003 * rms(seg), 'hash at knobs %s' % (pots,)
    db = level_db(prog, (0.5, 0.5, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_juliasq(prog):
    check_julia(prog)
    # The rounded square rests the delay for about two thirds of each cycle.
    _, probed = run(prog, (0.8, 1.0, 0.5), [0.0] * 32768, probe=(REG0 + 7,))
    d = [p[0] / ONE * 32768 for p in probed[4000:]]
    resting = sum(1 for a, b in zip(d, d[1:]) if abs(b - a) < 0.002) / len(d)
    assert 0.6 < resting < 0.72, 'resting %.2f of the time' % resting


def check_arp(prog):
    pha, ka = REG0, REG0 + 19
    # A 220 Hz tone comes back as root, fifth, octave, fifth: 220, 330, 440, 330 Hz.
    x = sine(220, 0.3, 32768 * 3)
    out, probed = run(prog, (0.5, 1.0, 0.0), x, probe=(pha, ka))
    heard = {220: [], 330: [], 440: []}
    key, seg = None, []
    for i in range(20000, len(out)):
        ph, k = probed[i][0] / ONE, probed[i][1] / ONE
        now = (440 if k < -0.5 else 220) if abs(ph - 0.25) < 0.04 else 330 if ph < 0.02 or ph > 0.48 else None
        if now != key:
            if key and len(seg) > 200:
                heard[key].append(zc_hz(seg))
            key, seg = now, []
        if now:
            seg.append(out[i])
    for want, got in heard.items():
        assert got and all(abs(f - want) < 3 for f in got), 'step %d Hz came out at %s' % (want, got)

    # At zero Amount about a quarter of grain A's steps sound at their peak, where grain B is silent.
    out, probed = run(prog, (1.0, 0.0, 0.0), sine(220, 0.3, 32768 * 6), probe=(pha,))
    ph = [p[0] / ONE for p in probed]
    st = [i for i in starts(probed, 0) if i > 16384]
    loud = [rms([out[i] for i in range(s, e) if abs(ph[i] - 0.25) < 0.04]) > 0.05 for s, e in zip(st, st[1:])]
    assert 0.15 < sum(loud) / len(loud) < 0.35, '%d of %d steps play at zero Amount' % (sum(loud), len(loud))

    db = level_db(prog, (0.5, 1.0, 0.0))
    assert abs(db - TARGET_DB) < 1.0, 'level with no feedback is %.1f dB' % db


def starts(probed, ph):
    """Sample indices where the phase in probe column ph wraps, so a grain starts."""
    return [i for i in range(1, len(probed)) if probed[i][ph] < probed[i - 1][ph]]


def secs(out, t, dur=0.25):
    return rms(out[int(t * 32768):int((t + dur) * 32768)])


def wow_cents(prog, pots, u_reg):
    """The largest pitch swing of a wow line whose read position u is in d / 2048."""
    _, probed = run(prog, pots, [0.0] * 32768 * 3, probe=(u_reg,))
    u = [p[0] / ONE * 2048 for p in probed[4000:]]
    speed = max(abs(u[i + 64] - u[i]) / 64 for i in range(0, len(u) - 64, 64))
    return 1200 * math.log2(1 + speed)


def falling(prog, pots):
    """The share of the output that runs backwards when the input is a rising sawtooth.

    A 100 Hz sawtooth rises steeply enough that its slope outweighs the
    crossfade between two grains that read unrelated points.
    """
    out, _ = run(prog, pots, [((i % 328) / 328 - 0.5) * 0.6 for i in range(32768 * 4)])
    steps = [b - a for a, b in zip(out[32768:], out[32769:]) if 1e-5 < abs(b - a) < 0.01]
    return sum(1 for d in steps if d < 0) / len(steps)


def band_db(prog, pots, f, g, secs_=4):
    """Power at f over power at g for a 220 Hz tone, summed over 2048-sample blocks."""
    out, _ = run(prog, pots, sine(220, 0.3, 32768 * secs_))

    def power(freq):
        tot = 0.0
        for a in range(32768, len(out) - 2048, 2048):
            c = sum(out[a + i] * math.cos(2 * math.pi * freq * i / 32768) for i in range(2048))
            s = sum(out[a + i] * math.sin(2 * math.pi * freq * i / 32768) for i in range(2048))
            tot += c * c + s * s
        return tot
    return 10 * math.log10(power(f) / power(g))


def check_hold(prog):
    pha, inc, ga, rec = REG0, REG0 + 2, REG0 + 4, REG0 + 9
    for rate, want in ((0.0, 400), (0.5, 141), (1.0, 50)):
        assert abs(grain_ms(prog, (rate, 1.0, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    # Amount sets the odds that a grain plays: 1 in 4, 5 in 8 at noon, every grain.
    for amount, lo, hi in ((0.0, 0.17, 0.33), (0.5, 0.53, 0.72), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.5), [0.0] * 32768 * 4, probe=(pha, ga))
        ss = starts(probed, 0)
        plays = sum(1 for i in ss if probed[i][1] < 0) / len(ss)
        assert lo <= plays <= hi, '%.2f of grains play at Amount %.1f' % (plays, amount)

    # Playing, then a stop with only hum at -60 dB. The hum never restarts
    # recording. Full X holds the pad, and no X fades it with a 2 s time
    # constant.
    x = guitarish(32768) + [0.001 * math.sin(2 * math.pi * 50 * i / 32768) for i in range(5 * 32768)]
    out, probed = run(prog, (0.5, 1.0, 1.0), x, probe=(rec,))
    assert max(p[0] for p in probed[2 * 32768:]) < ONE // 100, 'the hum restarts recording'
    assert secs(out, 5) > 0.8 * secs(out, 0.5), 'full X lets the pad go'
    out, _ = run(prog, (0.5, 1.0, 0.0), x)
    assert 0.28 < secs(out, 4) / secs(out, 2) < 0.48, 'no X fades by %.2f in 2 s' % (secs(out, 4) / secs(out, 2))

    # A plucked note that rings out freezes while it is still full, so the pad
    # stays loud long after the note has died.
    x = pluck(220, 6 * 32768)
    out, _ = run(prog, (0.5, 1.0, 1.0), x)
    assert secs(out, 5) > 0.5 * secs(out, 0.25) and secs(out, 5) > 10 * secs(x, 5), 'the pad holds a faded note'

    # A new note after a freeze starts recording again, and the pad follows it.
    x = guitarish(32768) + [0.0] * 32768 + sine(440, 0.2, 2 * 32768)
    out, probed = run(prog, (0.5, 1.0, 1.0), x, probe=(rec,))
    assert probed[-1][0] > ONE * 0.99 and abs(zc_hz(out[int(3.5 * 32768):]) - 440) < 10, 'the pad does not let go'

    db = level_db(prog, (0.5, 1.0, 0.5))
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_octavecloud(prog):
    pha, phb, inc, offa, offb, stpa, stpb = REG0, REG0 + 1, REG0 + 2, REG0 + 8, REG0 + 9, REG0 + 10, REG0 + 11
    ona, onb = REG0 + 15, REG0 + 16
    for rate, want in ((1.0, 50), (0.5, 141), (0.0, 400)):
        assert abs(grain_ms(prog, (rate, 1.0, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    # When the program loads, nothing plays until a grain has started.
    out, _ = run(prog, (1.0, 1.0, 0.0), sine(440, 0.18, 1600))
    assert not any(out), 'the input plays before the first grain'
    # Grains start a grain length plus 106 ms * (1 +- 0.8) back.
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768 * 2, probe=(offa,))
    ms = {p[0] / ONE * 1000 for p in probed[2000:]}
    assert len(ms) > 15 and 50 + 0.2 * 106 - 1 < min(ms) and max(ms) < 50 + 1.8 * 106 + 1, 'starts %.0f..%.0f ms' % (min(ms), max(ms))
    # Amount sets the odds that a grain plays: 1 in 4 at zero, every grain at full.
    for amount, lo, hi in ((0.0, 0.17, 0.33), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 4, probe=(pha, ona, phb, onb))
        on = [probed[i][1] > 0 for i in starts(probed, 0)] + [probed[i][3] > 0 for i in starts(probed, 2)]
        assert lo <= sum(on) / len(on) <= hi, '%.2f of grains play at Amount %.0f' % (sum(on) / len(on), amount)
    # X sets the odds of an octave grain: none, up to 1 in 3. One octave
    # grain in eight steps one sample nearer each sample, an octave up. The
    # rest step half a sample further back, an octave down.
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768 * 4, probe=(pha, stpa))
    assert all(probed[i][1] == 0 for i in starts(probed, 0)), 'octave grains with no X'
    _, probed = run(prog, (1.0, 1.0, 1.0), [0.0] * 32768 * 16, probe=(pha, stpa, phb, stpb))
    steps = [probed[i][1] for i in starts(probed, 0)] + [probed[i][3] for i in starts(probed, 2)]
    octs = [s for s in steps if s]
    assert set(octs) == {ONE >> 16, -(ONE >> 15)}, 'octave steps %s' % set(octs)
    assert 0.18 <= len(octs) / len(steps) <= 0.32, '%.2f octave grains at full X' % (len(octs) / len(steps))
    up = sum(s < 0 for s in octs) / len(octs)
    assert 0.06 <= up <= 0.2, '%.2f of octave grains go up' % up
    # Every read stays inside the 26000-sample buffer and behind the write
    # point, with the longest grains and every octave grain choice.
    _, probed = run(prog, (0.0, 1.0, 1.0), [0.0] * 32768 * 20, probe=(pha, phb, offa, offb))
    first = max(starts(probed, 0)[0], starts(probed, 1)[0])
    reads = [v >> 8 for p in probed[first:] for v in p[2:]]
    assert 0 < min(reads) and max(reads) < 26000, 'reads %d..%d samples back' % (min(reads), max(reads))
    # The octave down is heard, but below the note: none with no X, and at
    # noon 5 to 14 dB under the note. The octave up shows at full X, under
    # the octave down.
    assert band_db(prog, (0.5, 1.0, 0.0), 110, 220) < -25, 'an octave down with no X'
    db = band_db(prog, (0.5, 1.0, 0.5), 110, 220)
    assert -14 < db < -5, 'octave down at noon is %.1f dB under the note' % -db
    down, up = band_db(prog, (0.5, 1.0, 1.0), 110, 220), band_db(prog, (0.5, 1.0, 1.0), 440, 220)
    assert -20 < up < down, 'octave up %.1f dB, octave down %.1f dB at full X' % (up, down)

    db = level_db(prog, (0.5, 1.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_octaveupcloud(prog):
    pha, phb, inc, offa, offb, upa, upb = REG0, REG0 + 1, REG0 + 2, REG0 + 8, REG0 + 9, REG0 + 10, REG0 + 11
    ona, onb = REG0 + 15, REG0 + 16
    for rate, want in ((1.0, 50), (0.5, 141), (0.0, 400)):
        assert abs(grain_ms(prog, (rate, 1.0, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    # When the program loads, nothing plays until a grain has started.
    out, _ = run(prog, (1.0, 1.0, 0.0), sine(440, 0.18, 1600))
    assert not any(out), 'the input plays before the first grain'
    # Grains start a grain length plus 106 ms * (1 +- 0.8) back.
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768 * 2, probe=(offa,))
    ms = {p[0] / ONE * 1000 for p in probed[2000:]}
    assert len(ms) > 15 and 50 + 0.2 * 106 - 1 < min(ms) and max(ms) < 50 + 1.8 * 106 + 1, 'starts %.0f..%.0f ms' % (min(ms), max(ms))
    # Amount sets the odds that a grain plays: 1 in 4 at zero, every grain at full.
    for amount, lo, hi in ((0.0, 0.17, 0.33), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 4, probe=(pha, ona, phb, onb))
        on = [probed[i][1] > 0 for i in starts(probed, 0)] + [probed[i][3] > 0 for i in starts(probed, 2)]
        assert lo <= sum(on) / len(on) <= hi, '%.2f of grains play at Amount %.0f' % (sum(on) / len(on), amount)
    # X sets the odds of an octave grain: none, up to 1 in 4.
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768 * 4, probe=(pha, upa))
    assert all(probed[i][1] == 0 for i in starts(probed, 0)), 'octave grains with no X'
    _, probed = run(prog, (1.0, 1.0, 1.0), [0.0] * 32768 * 16, probe=(pha, upa, phb, upb))
    ups = [probed[i][1] for i in starts(probed, 0)] + [probed[i][3] for i in starts(probed, 2)]
    assert set(ups) == {0, -ONE}, 'octave flags %s' % set(ups)
    assert 0.25 <= ups.count(-ONE) / len(ups) <= 0.42, '%.2f octave grains at full X' % (ups.count(-ONE) / len(ups))
    # An octave grain moves its read point one sample nearer each sample. A
    # grain starts where its phase wraps, and its new read point can lie
    # anywhere, so those samples are left out.
    _, probed = run(prog, (1.0, 1.0, 1.0), [0.0] * 32768 * 4, probe=(offa, upa, pha))
    moves = {probed[i - 1][0] - probed[i][0] for i in range(2000, len(probed))
             if probed[i][1] and probed[i - 1][1] and probed[i][2] >= probed[i - 1][2]}
    assert moves == {ONE >> 15}, 'octave grains move %s per sample' % moves
    # Every read stays inside the 19500-sample buffer and behind the write
    # point, with the longest grains and every octave grain choice.
    _, probed = run(prog, (0.0, 1.0, 1.0), [0.0] * 32768 * 20, probe=(pha, phb, offa, offb))
    first = max(starts(probed, 0)[0], starts(probed, 1)[0])
    reads = [v >> 8 for p in probed[first:] for v in p[2:]]
    assert 0 < min(reads) and max(reads) < 19500, 'reads %d..%d samples back' % (min(reads), max(reads))
    # The octave up is heard, but below the note: none with no X, and at
    # noon 6 to 14 dB under the note. Octave grains never feed back, so two
    # octaves up stays absent even at full X.
    assert band_db(prog, (0.5, 1.0, 0.0), 440, 220) < -25, 'an octave up with no X'
    db = band_db(prog, (0.5, 1.0, 0.5), 440, 220)
    assert -14 < db < -6, 'octave up at noon is %.1f dB under the note' % -db
    assert band_db(prog, (0.5, 1.0, 1.0), 880, 220) < -30, 'two octaves up at full X'

    db = level_db(prog, (0.5, 1.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_chance(prog):
    ph, dly, catch, stpa = REG0, REG0 + 2, REG0 + 12, REG0 + 16
    for rate, want in ((1.0, 100), (0.5, 253), (0.0, 640)):
        _, probed = run(prog, (rate, 0.5, 0.0), [0.0] * 16384, probe=(dly,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.02, 'echo at Rate %.1f' % rate
    # Amount squared sets the odds that a slice is caught. Slices tick when grain
    # B starts, as the phase passes a quarter. Half the grains play backwards.
    _, probed = run(prog, (1.0, 0.5, 0.0), [0.0] * 32768 * 8, probe=(ph, catch, stpa))
    ticks = [i for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
    caught = sum(1 for i in ticks if probed[i][1] > 0) / len(ticks)
    assert 0.17 < caught < 0.33, '%.2f of slices caught at noon' % caught
    back = [probed[i][2] > 0 for i in starts(probed, 0)]
    assert 0.38 < sum(back) / len(back) < 0.62, '%.2f of grains backwards' % (sum(back) / len(back))
    out, _ = run(prog, (0.5, 0.0, 1.0), guitarish(32768))
    assert max(abs(v) for v in out) < 1e-3, 'Amount at zero still catches'
    # On a rising ramp, the backward grains run down.
    assert 0.4 < falling(prog, (0.5, 1.0, 0.0)) < 0.8, 'the echo does not reverse'
    # With a 640 ms echo, a caught burst plays once with no X. Full X still
    # repeats it 2 s later.
    x = guitarish(16384) + [0.0] * 32768 * 3
    out, _ = run(prog, (0.0, 1.0, 0.0), x)
    assert secs(out, 1.5) < 1e-3, 'no X still repeats'
    out, _ = run(prog, (0.0, 1.0, 1.0), x)
    assert secs(out, 2.5) > 0.1 * secs(out, 0.75), 'full X does not repeat'

    assert changed(prog, (0.5, 0.5, 0.5)) > 0.5, 'the echo sounds like the input'
    db = level_db(prog, (0.5, 1.0, 0.0))
    assert abs(db - TARGET_DB) < 1.0, 'level with every slice caught is %.1f dB' % db


def check_shards(prog):
    ph, inc, off, on = REG0, REG0 + 1, REG0 + 3, REG0 + 5
    for rate, want in ((0.0, 250), (0.5, 100), (1.0, 40)):
        assert abs(grain_ms(prog, (rate, 0.5, 0.5), inc) - want) < want * 0.03, 'fragment at Rate %.1f' % rate
    # Amount sets the odds that a fragment plays, and fragments start 50 ms to
    # 450 ms back.
    for amount, lo, hi in ((0.0, 0.4, 0.6), (0.5, 0.65, 0.85), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 4, probe=(ph, on, off))
        ss = starts(probed, 0)
        plays = sum(1 for i in ss if probed[i][1] > 0) / len(ss)
        assert lo <= plays <= hi, '%.2f of fragments play at Amount %.1f' % (plays, amount)
    ms = [probed[i][2] / ONE * 1000 for i in ss]
    assert 49 < min(ms) and max(ms) < 451 and max(ms) - min(ms) > 300, 'starts %.0f..%.0f ms' % (min(ms), max(ms))
    # X sets the share played backwards, 3 in 8 to 3 in 4.
    lo, hi = falling(prog, (0.5, 1.0, 0.0)), falling(prog, (0.5, 1.0, 1.0))
    assert 0.2 < lo < 0.5, '%.2f reverses with no X' % lo
    assert hi > 0.55, 'full X barely reverses'

    assert changed(prog, (0.5, 0.5, 0.5)) > 0.5, 'the fragments sound like the input'
    # Fragments reach 450 ms back, so measure once the buffer holds the signal.
    db = level_db(prog, (0.5, 1.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level with every fragment playing is %.1f dB' % db


def octave_db(prog, pots, f):
    """Power at f against the note, for a 220 Hz tone."""
    return band_db(prog, pots, f, 220)


def check_parting(prog):
    ph, dly, catch, kq = REG0, REG0 + 2, REG0 + 10, REG0 + 16
    for rate, want in ((1.0, 100), (0.5, 253), (0.0, 640)):
        _, probed = run(prog, (rate, 0.5, 0.0), [0.0] * 16384, probe=(dly,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.02, 'echo at Rate %.1f' % rate
    # Amount squared sets the odds that a slice is caught, ticking as grain B
    # starts. X squared times 1/2 sets the odds that the clock jumps as
    # grain A starts, half up and half down.
    _, probed = run(prog, (1.0, 0.5, 1.0), [0.0] * 32768 * 8, probe=(ph, catch, kq))
    ticks = [i for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
    caught = sum(1 for i in ticks if probed[i][1] > 0) / len(ticks)
    assert 0.17 < caught < 0.33, '%.2f of slices caught at noon' % caught
    jumps = [probed[i][2] for i in starts(probed, 0)]
    ups, downs = sum(1 for k in jumps if k < 0), sum(1 for k in jumps if k > 0)
    assert 0.38 < (ups + downs) / len(jumps) < 0.62 and ups > 0.3 * (ups + downs) and downs > 0.3 * (ups + downs), '%d up, %d down of %d' % (ups, downs, len(jumps))
    out, _ = run(prog, (0.5, 0.0, 1.0), guitarish(32768))
    assert max(abs(v) for v in out) < 1e-3, 'Amount at zero still catches'
    # The jumps are heard: an octave up and an octave down sit about 8 dB
    # under the note at noon, and are gone with no X.
    for f in (440, 110):
        assert octave_db(prog, (0.5, 1.0, 0.0), f) < -25, 'octaves with no X'
        db = octave_db(prog, (0.5, 1.0, 0.5), f)
        assert -12 < db < -4, '%d Hz at noon is %.1f dB under the note' % (f, -db)

    db = level_db(prog, (0.5, 1.0, 0.0), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level with every slice caught is %.1f dB' % db


def check_backwash(prog):
    ph, inc, offa, u = REG0, REG0 + 1, REG0 + 6, REG0 + 14
    ona, onb = REG0 + 8, REG0 + 9
    for rate, want in ((1.0, 72), (0.5, 147), (0.0, 300)):
        assert abs(grain_ms(prog, (rate, 1.0, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    # Grains start within 86 ms * (1 +- 0.4).
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768, probe=(ph, offa))
    ms = [probed[i][1] / ONE * 1000 for i in starts(probed, 0)]
    assert 0.6 * 86 - 1 < min(ms) and max(ms) < 1.4 * 86 + 1 and max(ms) - min(ms) > 35, 'starts %.0f..%.0f ms' % (min(ms), max(ms))
    # Amount sets the odds that a grain plays: over half at zero, every grain
    # at full. Grain A starts when the phase wraps, grain B when it passes a quarter.
    for amount, lo, hi in ((0.0, 0.45, 0.68), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 4, probe=(ph, ona, onb))
        on = [probed[i][1] > 0 for i in starts(probed, 0)]
        on += [probed[i][2] > 0 for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
        assert lo <= sum(on) / len(on) <= hi, '%.2f of grains play at Amount %.0f' % (sum(on) / len(on), amount)
    assert falling(prog, (0.5, 1.0, 0.0)) > 0.9, 'grains play forwards'
    cents = wow_cents(prog, (0.5, 1.0, 0.5), u)
    assert abs(cents - 4) < 0.5, 'wow %.1f cents' % cents
    # A burst dies within a second with no X, and full X washes it on.
    x = guitarish(9830) + [0.0] * 32768 * 3
    out, _ = run(prog, (0.5, 1.0, 0.0), x)
    assert secs(out, 1.5) < 1e-3, 'no X still repeats'
    out, _ = run(prog, (0.5, 1.0, 1.0), x)
    assert secs(out, 1.5) > 0.05 * secs(out, 0.3), 'full X does not wash'

    assert changed(prog, (0.5, 1.0, 0.5)) > 0.5, 'the cloud sounds like the input'
    db = level_db(prog, (0.5, 1.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_tide(prog):
    inc, tide = REG0 + 1, REG0 + 18
    assert abs(grain_ms(prog, (0.5, 0.5, 0.5), inc) - 150) < 2, 'grains are not 150 ms'
    # No Amount holds the tide full. Full Amount lets it ebb low and fill again,
    # and a faster Rate turns it more often.
    def tides(pots):
        _, probed = run(prog, pots, [0.0] * 32768 * 16, probe=(tide,))
        return [p[0] / ONE for p in probed[32768::64]]
    assert min(tides((0.5, 0.0, 0.5))) > 0.99, 'no Amount moves the tide'
    turns = {}
    for rate in (0.5, 1.0):
        t = tides((rate, 1.0, 0.5))
        assert min(t) < 0.3 and max(t) > 0.8, 'the tide spans %.2f..%.2f' % (min(t), max(t))
        turns[rate] = sum(1 for a, b in zip(t, t[1:]) if (a < 0.5) != (b < 0.5))
    assert turns[1.0] > 2 * turns[0.5], 'Rate does not speed the tide: %s' % turns
    # Low tide is quieter and sparser than full tide.
    x = guitarish(32768 * 6)
    out, probed = run(prog, (1.0, 1.0, 0.5), x, probe=(tide,))
    low = [o for o, p in zip(out[32768:], probed[32768:]) if p[0] < ONE * 0.3]
    high = [o for o, p in zip(out[32768:], probed[32768:]) if p[0] > ONE * 0.8]
    assert rms(low) < 0.7 * rms(high), 'low tide is as full as high tide'

    assert changed(prog, (0.5, 0.5, 0.5)) > 0.5, 'the cloud sounds like the input'
    db = level_db(prog, (0.5, 0.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at full tide is %.1f dB' % db


def check_catch(prog):
    ph, dly, catch = REG0, REG0 + 2, REG0 + 12
    for rate, want in ((1.0, 100), (0.5, 253), (0.0, 637)):
        _, probed = run(prog, (rate, 0.5, 0.0), [0.0] * 16384, probe=(dly,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.02, 'echo at Rate %.1f' % rate

    def caught(pots, x):
        """The times, in seconds, of the slice ticks that catch."""
        _, probed = run(prog, pots, x, probe=(ph, catch))
        return [i / 32768 for i in range(1, len(probed))
                if probed[i - 1][0] < ONE // 4 <= probed[i][0] and probed[i][1] > 0]
    # Each pluck is caught once, within a slice of its start.
    plucks = []
    for f in (196, 247, 294, 220, 262, 330):
        plucks += pluck(f, 32768, amp=0.1)
    for rate, slice_ in ((1.0, 0.05), (0.0, 0.32)):
        ts = caught((rate, 0.5, 0.0), plucks)
        assert len(ts) == 6 and all(0 < t - k < slice_ + 0.03 for k, t in enumerate(ts)), 'catches at %s' % ['%.2f' % t for t in ts]
    # A steady tone is caught once, at its start. Noise at -70 dB never is.
    assert len(caught((0.5, 1.0, 0.0), sine(330, 0.2, 32768 * 3))) == 1, 'a steady tone is caught again'
    assert not caught((0.5, 1.0, 0.0), [v * 0.0015 for v in guitarish(32768 * 2)]), 'noise is caught'
    # Amount sets how sharply a note must start. A held tone re-picked 3 dB
    # louder is caught every time at full Amount, and only at its start at 7:00.
    x = []
    for _ in range(4):
        x += [0.1 * (1 + 0.41 * math.exp(-i / 3277)) * math.sin(2 * math.pi * 330 * i / 32768) for i in range(24576)]
    assert len(caught((0.5, 0.0, 0.0), x)) == 1, 're-picks are caught at 7:00'
    assert len(caught((0.5, 1.0, 0.0), x)) == 4, 're-picks are missed at full Amount'
    # With a 637 ms echo, a caught burst plays once with no X. Full X still
    # repeats it 2 s later.
    x = guitarish(16384) + [0.0] * 32768 * 3
    out, _ = run(prog, (0.0, 0.5, 0.0), x)
    assert secs(out, 1.5) < 1e-3, 'no X still repeats'
    out, _ = run(prog, (0.0, 0.5, 1.0), x)
    assert secs(out, 2.5) > 0.1 * secs(out, 0.75), 'full X does not repeat'


def check_duck(prog, gain):
    """Undertow's duck, with every grain playing and Rate and X at noon."""
    # A held tone, re-picked louder at 3 s. The output sinks by the jump: a
    # level that wavers 3 dB does not move it, a re-pick 6 dB louder sinks it
    # partway, and one 12 dB louder sinks it 20 dB.
    def repick(db):
        k = 10 ** (db / 20) - 1
        return sine(330, 0.1, 32768 * 3) + [0.1 * (1 + k * math.exp(-i / 3277)) * math.sin(2 * math.pi * 330 * i / 32768) for i in range(32768 * 3)]
    waver = [0.1 * 10 ** (1.5 * math.sin(2 * math.pi * 2 * i / 32768) / 20) * math.sin(2 * math.pi * 330 * i / 32768) for i in range(32768 * 4)]
    for name, x, lo, hi in (('a 3 dB waver', waver, 0.95, 1.0), ('a 6 dB re-pick', repick(6), 0.3, 0.7), ('a 12 dB re-pick', repick(12), 0.0, 0.12)):
        _, probed = run(prog, (0.5, 1.0, 0.5), x, probe=(gain,))
        g = min(p[0] for p in probed[65536:]) / ONE
        assert lo < g <= hi, '%s leaves the gain at %.2f' % (name, g)
    # The 12 dB re-pick keeps the output down for the 445 ms hold, and it
    # comes back while the note rings. The gain shows it, because grains
    # that reach a short way back replay the louder re-pick at once.
    x = repick(12)
    _, probed = run(prog, (0.5, 1.0, 0.5), x, probe=(gain,))
    def g(t):
        return probed[int(t * 32768)][0] / ONE
    assert g(3.1) < 0.3, 'a new note does not duck'
    assert g(3.445 - 0.08) < 0.3, 'up before the hold ends'
    assert g(3.445 + 0.6) > 0.9, 'not back after the hold'
    # Noise trips the duck now and then, so measure the level where it is up.
    x = guitarish(65536)
    out, probed = run(prog, (0.5, 1.0, 0.5), x, probe=(gain,))
    up = [i for i in range(32768, 65536) if probed[i][0] > 0.99 * ONE]
    db = 20 * math.log10(rms([out[i] for i in up]) / rms([x[i] for i in up]))
    assert len(up) > 8192 and abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_undertow(prog):
    ph, inc, offa, offb, gain = REG0, REG0 + 1, REG0 + 6, REG0 + 7, REG0 + 14
    for rate, want in ((1.0, 72), (0.5, 147), (0.0, 300)):
        assert abs(grain_ms(prog, (rate, 1.0, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    _, probed = run(prog, (1.0, 1.0, 0.0), [0.0] * 32768, probe=(ph, offa))
    ms = [probed[i][1] / ONE * 1000 for i in starts(probed, 0)]
    assert 149 < min(ms) and max(ms) < 351 and max(ms) - min(ms) > 100, 'starts %.0f..%.0f ms' % (min(ms), max(ms))
    # Amount sets the odds that each grain plays, from over half to every grain.
    for amount, lo, hi in ((0.0, 0.45, 0.68), (0.5, 0.68, 0.88), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 6, probe=(ph, offa, offb))
        sa = starts(probed, 0)
        sb = [i for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
        for name, ss, col in (('A', sa, 1), ('B', sb, 2)):
            plays = sum(1 for i in ss if probed[i][col] > 0) / len(ss)
            assert lo <= plays <= hi, '%.2f of grains %s play at Amount %.1f' % (plays, name, amount)
    assert falling(prog, (0.5, 1.0, 0.0)) > 0.9, 'grains play forwards'
    check_duck(prog, gain)


def check_splinter(prog):
    ph, inc, off, stp, on = REG0, REG0 + 1, REG0 + 3, REG0 + 4, REG0 + 5
    for rate, want in ((0.0, 250), (0.5, 100), (1.0, 40)):
        assert abs(grain_ms(prog, (rate, 0.5, 0.5), inc) - want) < want * 0.03, 'fragment at Rate %.1f' % rate
    # Amount sets the odds that a fragment plays, from 1 in 4. X sets the
    # odds that it is bent, up to 3 in 4: half of those play backwards, a
    # quarter an octave up and a quarter an octave down.
    for amount, bend, plo, phi, blo, bhi in ((0.0, 0.0, 0.15, 0.35, 0.0, 0.0), (0.5, 0.5, 0.52, 0.73, 0.27, 0.48), (1.0, 1.0, 1.0, 1.0, 0.65, 0.85)):
        _, probed = run(prog, (1.0, amount, bend), [0.0] * 32768 * 6, probe=(ph, on, stp))
        ss = starts(probed, 0)
        plays = sum(1 for i in ss if probed[i][1] > 0) / len(ss)
        assert plo <= plays <= phi, '%.2f of fragments play at Amount %.1f' % (plays, amount)
        kinds = [probed[i][2] for i in ss]
        bent = [k for k in kinds if k]
        assert blo <= len(bent) / len(kinds) <= bhi, '%.2f of fragments bent at X %.1f' % (len(bent) / len(kinds), bend)
        if bend == 1.0:
            back, up, down = bent.count(0x200), sum(1 for k in bent if k < 0), bent.count(0x80)
            assert back + up + down == len(bent) and 0.35 < back / len(bent) < 0.65 and up > 0.15 * len(bent) and down > 0.15 * len(bent), '%d back, %d up, %d down' % (back, up, down)
    # Every read stays between 50 ms back and 450 ms plus two fragments back,
    # so an octave-up fragment never reaches the write point.
    _, probed = run(prog, (0.0, 1.0, 1.0), [0.0] * 32768 * 6, probe=(ph, off))
    ms = [p[1] / ONE * 1000 for p in probed[starts(probed, 0)[0]:]]
    assert 49 < min(ms) and max(ms) < 951, 'reads %.0f..%.0f ms back' % (min(ms), max(ms))
    # The bends are heard: octaves sit about 5 dB under the note at full X,
    # and nothing runs backwards or shifts with no X.
    for f in (440, 110):
        assert octave_db(prog, (0.5, 1.0, 0.0), f) < -25, 'octaves with no X'
        assert octave_db(prog, (0.5, 1.0, 1.0), f) > -9, 'octaves at full X are faint'
    assert falling(prog, (0.5, 1.0, 0.0)) < 0.05, 'fragments reverse with no X'
    assert falling(prog, (0.5, 1.0, 1.0)) > 0.2, 'full X barely reverses'

    assert changed(prog, (0.5, 0.5, 0.5)) > 0.5, 'the fragments sound like the input'
    db = level_db(prog, (0.5, 1.0, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level with every fragment playing is %.1f dB' % db


def phrase():
    """Karplus-Strong strings, 14 picks in 8 s, peaking at -15 dBFS."""
    import listen
    return listen.phrase()


PICKS = (0.0, 0.22, 0.44, 0.66, 0.88, 1.10, 1.32, 1.54, 2.06, 2.36, 2.66, 3.26, 3.56, 4.61)


def rises(probed, col=0):
    """The times, in seconds, at which probe column col becomes positive."""
    return [i / 32768 for i in range(1, len(probed)) if probed[i][col] > 0 >= probed[i - 1][col]]


def on_picks(ts, late=0.03):
    """Whether each pick of the phrase starts exactly one of the times, within late."""
    return len(ts) == len(PICKS) and all(0 <= t - k < late for k, t in zip(PICKS, ts))


def on_freezes(ts):
    """Whether the times are one freeze 0.25 s after each pick that no other pick follows by then."""
    due = [k for k, after in zip(PICKS, PICKS[1:] + (math.inf,)) if after - k > 0.25]
    return len(ts) == len(due) and all(0.22 < t - k < 0.32 for k, t in zip(due, ts))


def check_cloud(prog):
    ph, inc, ona, onb = REG0, REG0 + 1, REG0 + 14, REG0 + 17
    for rate, want in ((1.0, 50), (0.5, 112), (0.0, 250)):
        assert abs(grain_ms(prog, (rate, 0.5, 0.5), inc) - want) < want * 0.03, 'grain at Rate %.1f' % rate
    # Amount sets the odds that a grain plays, 1 in 10 to every grain. Grain A
    # starts when the phase wraps, grain B when it passes a quarter.
    for amount, lo, hi in ((0.0, 0.03, 0.2), (0.5, 0.45, 0.65), (1.0, 1.0, 1.0)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 4, probe=(ph, ona, onb))
        on = [probed[i][1] < 0 for i in starts(probed, 0)]
        on += [probed[i][2] < 0 for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
        plays = sum(on) / len(on)
        assert lo <= plays <= hi, '%.2f of grains play at Amount %.1f' % (plays, amount)
    # X sets the speeds: all x1 at zero, three grains in four at another
    # speed at noon, all x2 at full. Grain A's other speed is backwards and
    # grain B's is x0.5. The feedback smears a sawtooth, so the check reads
    # the grains' steps instead of the output.
    for x, x1, x2 in ((0.0, 1.0, 0.0), (0.5, 0.25, 0.25), (1.0, 0.0, 1.0)):
        _, probed = run(prog, (1.0, 1.0, x), [0.0] * 32768 * 4, probe=(ph, REG0 + 13, REG0 + 16))
        a = [probed[i + 1][1] for i in starts(probed, 0)]
        b = [probed[i][2] for i in range(1, len(probed)) if probed[i - 1][0] < ONE // 4 <= probed[i][0]]
        for grain, steps, other in (('A', a, 0x200), ('B', b, 0x80)):
            share1, share2 = steps.count(0) / len(steps), steps.count(-256) / len(steps)
            assert abs(share1 - x1) < 0.12 and abs(share2 - x2) < 0.12, 'grain %s: x1 %.2f, x2 %.2f at X %.1f' % (grain, share1, share2, x)
            assert set(steps) <= {0, -256, other}, 'grain %s steps by %s at X %.1f' % (grain, sorted(set(steps)), x)
    assert changed(prog, (0.5, 0.5, 0.5)) > 0.5, 'the cloud sounds like the input'
    db = level_db(prog, (0.5, 1.0, 0.0), n=65536)
    assert abs(db - TARGET_DB) < 1.5, 'level with every grain playing is %.1f dB' % db


def check_notestutter(prog):
    capf, sl, g, rg, off, live = (REG0 + r for r in (7, 8, 10, 11, 12, 15))
    x = phrase()
    # With the shortest slice every pick of the phrase is caught once, on time.
    _, probed = run(prog, (1.0, 0.5, 0.0), x, probe=(capf,))
    ts = rises(probed)
    assert on_picks(ts), 'catches at %s' % ['%.2f' % t for t in ts]
    # Rate sets the slice, 400 ms to 40 ms.
    for rate, want in ((0.0, 400), (0.5, 126), (1.0, 40)):
        _, probed = run(prog, (rate, 0.5, 0.0), x[:8192], probe=(sl,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.04, 'slice at Rate %.1f' % rate
    # Amount sets the repeats: they die out at noon and go on at full Amount.
    for amount, alive in ((0.5, False), (1.0, True)):
        out, probed = run(prog, (0.5, amount, 0.0), x + [0.0] * 32768 * 2, probe=(g,))
        assert (secs(out, 9.5) > 1e-3) == alive == holds(probed), 'repeats at Amount %.1f' % amount
    # X sets the errors: no dropouts at zero, some at full.
    for err, lo, hi in ((0.0, 0, 0), (1.0, 3, 1000)):
        _, probed = run(prog, (1.0, 0.75, err), x, probe=(g, rg))
        drops = sum(1 for i in range(1, len(probed)) if probed[i][1] == 0 < probed[i][0] and probed[i - 1][1] > 0)
        assert lo <= drops <= hi, '%d dropouts at X %.1f' % (drops, err)
    # While it is heard, the longest backwards repeat reads only the loop. The
    # delayed input, the delay line that starts last, lies after the loop.
    pre = max(a for op, a, _, _ in prog if op == 0b00010)
    _, probed = run(prog, (0.0, 1.0, 1.0), x, probe=(off, live, sl))
    far, size = max(p[0] >> 8 for p in probed if p[1] > ONE // 1000), probed[-1][2] >> 8
    assert 2 * size <= far < pre, 'reads %d samples back, and the delayed input starts at %d' % (far, pre)


def check_strum(prog):
    capf, pp, gate, gain = REG0 + 7, REG0 + 11, REG0 + 16, REG0 + 14
    x = phrase()
    _, probed = run(prog, (0.5, 1.0, 0.5), x, probe=(capf,))
    ts = rises(probed)
    assert on_picks(ts), 'catches at %s' % ['%.2f' % t for t in ts]
    # Rate sets the tick, 200 ms to 60 ms.
    for rate, want in ((0.0, 200), (0.5, 110), (1.0, 60)):
        _, probed = run(prog, (rate, 1.0, 0.5), [0.0] * 4, probe=(pp,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.03, 'tick at Rate %.1f' % rate
    # X sets how long the chain lasts: it dies out at noon and holds at full.
    for chain, alive in ((0.5, False), (1.0, True)):
        out, probed = run(prog, (0.5, 1.0, chain), x + [0.0] * 32768 * 2, probe=(gain,))
        assert (secs(out, 9.5) > 1e-3) == alive == holds(probed), 'chain at X %.1f' % chain
    # Amount sets the ticks that play, 1 in 2 to all of them.
    for amount, lo, hi in ((1.0, 0.0, 0.0), (0.0, 0.4, 0.6)):
        _, probed = run(prog, (1.0, amount, 1.0), [0.0] * 32768 * 3, probe=(gate,))
        quiet = sum(1 for p in probed if p[0] < ONE // 2) / len(probed)
        assert lo <= quiet <= hi, '%.2f of the time rests at Amount %.1f' % (quiet, amount)


def check_roll(prog):
    L, rf, ls = REG0 + 1, REG0 + 3, REG0 + 6
    for rate, want in ((0.0, 450), (0.5, 190), (1.0, 80)):
        _, probed = run(prog, (rate, 0.5, 0.5), [0.0] * 4, probe=(L,))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.04, 'slice at Rate %.1f' % rate
    x = guitarish(32768 * 6)

    def rolls(pots):
        """For each roll, the repeat lengths it plays in order, in samples."""
        _, probed = run(prog, pots, x, probe=(rf, ls, L))
        out, i = [], 1
        while i < len(probed):
            if probed[i][0] > 0:
                j = i
                while j < len(probed) and probed[j][0] > 0:
                    j += 1
                out.append([n for n, _ in itertools.groupby(p[1] >> 8 for p in probed[i:j])])
                assert out[-1][0] == probed[i][2] >> 8, 'a roll starts with a repeat of %d samples' % out[-1][0]
                i = j
            i += 1
        return out
    # Amount sets the odds of a roll: none at zero.
    assert not rolls((0.5, 0.0, 1.0)), 'rolls at Amount zero'
    # X sets the depth: one stage at zero, up to four at full, each half the
    # last.
    assert all(len(r) == 1 for r in rolls((0.5, 0.7, 0.0))), 'deep rolls at X zero'
    rs = rolls((0.5, 0.7, 1.0))
    assert {len(r) for r in rs} == {1, 2, 3, 4}, 'depths %s' % sorted({len(r) for r in rs})
    assert all(r[k + 1] * 2 == r[k] for r in rs for k in range(len(r) - 1)), 'stages do not halve'
    # A roll replays the slice at the input's level.
    out, probed = run(prog, (0.5, 1.0, 0.0), x, probe=(rf,))
    on = [o for o, p in zip(out[32768:], probed[32768:]) if p[0] > 0]
    db = 20 * math.log10(rms(on) / rms(x))
    assert -2.5 < db < 1.5, 'roll level %.1f dB' % db


def check_freezeshards(prog):
    fz, inc, stp, on = REG0 + 4, REG0 + 14, REG0 + 17, REG0 + 18
    for rate, want in ((0.0, 200), (0.5, 110), (1.0, 60)):
        assert abs(grain_ms(prog, (rate, 0.5, 0.5), inc) - want) < want * 0.03, 'fragment at Rate %.1f' % rate
    x = phrase() + [0.0] * 32768 * 3
    out, probed = run(prog, (0.5, 1.0, 0.0), x, probe=(fz,))
    # The buffer freezes 0.25 s after a pick that no other pick follows within
    # 0.25 s. A strummed chord freezes 0.25 s after its last strings.
    frz = rises(probed)
    assert on_freezes(frz), 'freezes at %s' % ['%.2f' % f for f in frz]
    # The freeze holds the chord after the guitar stops, then fades out from
    # 2 s to 3 s after the last pick.
    last = PICKS[-1]
    assert secs(out, last + 1.5) > 0.2 * secs(x, 5.0), 'the freeze fades too soon'
    assert secs(out, last + 3.2) < 0.01 * secs(out, last + 1.5), 'the freeze has not ended 3 s after the pick'
    # The freeze swells in: its first 50 ms are far quieter than its level 0.6 s in.
    f = frz[-1]
    assert secs(out, f, 0.05) < 0.3 * secs(out, f + 0.6), 'the freeze starts at full level'
    # While the arpeggio plays every 220 ms, nothing freezes and the output is quiet.
    assert secs(out, 0.5, 1.0) < 0.1 * secs(x, 0.5, 1.0), 'sound during the arpeggio'
    # Amount sets the odds that a fragment plays.
    for amount, lo, hi in ((0.0, 0.03, 0.2), (1.0, 0.7, 0.95)):
        _, probed = run(prog, (1.0, amount, 0.0), [0.0] * 32768 * 3, probe=(REG0 + 15, on))
        ss = starts(probed, 0)
        plays = sum(1 for i in ss if probed[i][1] < 0) / len(ss)
        assert lo <= plays <= hi, '%.2f of fragments play at Amount %.1f' % (plays, amount)
    # X sets the odds of x0.5: none at zero, some at noon, all at full.
    for x_, want in ((0.0, {0}), (0.5, {0, 0x80}), (1.0, {0x80})):
        _, probed = run(prog, (1.0, 1.0, x_), [0.0] * 32768 * 3, probe=(stp,))
        speeds = {p[0] for p in probed[16384:]}  # stp is 0 until the first fragment
        assert speeds == want, 'read steps %s at X %.1f' % (sorted(hex(v) for v in speeds), x_)


def check_chanceloop(prog):
    S, L, gl = REG0 + 2, REG0 + 3, REG0 + 8
    # Rate is smoothed over 60 ms, so read the slice after a second.
    for rate, want in ((1.0, 40), (0.5, 66), (0.0, 108)):
        _, probed = run(prog, (rate, 0.5, 0.5), [0.0] * 32768, probe=(S, L))
        assert abs(probed[-1][0] / ONE * 1000 - want) < want * 0.04, 'slice at Rate %.1f' % rate
        assert probed[-1][1] == 8 * probed[-1][0], 'loop is not 8 slices'
    x = guitarish(32768) + [0.0] * 32768 * 2
    # At zero Amount nothing records. At full every slice records, so the loop
    # is an echo one loop long at the input's level, and the silence after
    # the input empties it.
    out, _ = run(prog, (0.5, 0.0, 0.0), x)
    assert max(abs(v) for v in out) < 1e-3, 'records at Amount zero'
    out, _ = run(prog, (0.5, 1.0, 0.0), x)
    assert abs(20 * math.log10(secs(out, 0.7) / secs(x, 0.2)) - 0) < 1.0, 'loop level'
    assert secs(out, 2.5) < 1e-3, 'the loop holds the silence back'
    # At Amount noon the loop keeps some of the input after it stops.
    out, _ = run(prog, (0.5, 0.5, 0.0), x)
    assert secs(out, 1.5) > 0.05 * secs(x, 0.2), 'the loop empties at once'
    # X sets the glitches: none at zero, about a third of the slices at full,
    # because the slice after a glitch always plays plain.
    for glitch, lo, hi in ((0.0, 0.0, 0.0), (1.0, 0.22, 0.45)):
        _, probed = run(prog, (0.5, 0.5, glitch), [0.0] * 32768 * 3, probe=(gl,))
        share = sum(1 for p in probed if p[0] > 0) / len(probed)
        assert lo <= share <= hi, '%.2f of slices glitch at X %.1f' % (share, glitch)


def check_tempofreeze(prog):
    import listen
    c, pg, g, len_, ex, inc, r, stp = REG0 + 4, REG0 + 5, REG0 + 11, REG0 + 12, REG0 + 13, REG0 + 14, REG0 + 15, REG0 + 17
    frozen = 0.078125 * ONE  # c at the freeze
    default = 2 ** 23 / 85 * 2 ** (-16 * 166 / 1024)  # the 499 ms beat before the second pick, in samples
    zones = ((0.1, 1.0), (0.38, 1 / 2), (0.63, 1 / 3), (0.9, 1 / 4))

    def grid(pots, x):
        """The output, the probes, the picks, the grid steps and the fragments that play, in samples."""
        out, p = run(prog, pots, x, probe=(c, g, r, pg, stp, ex))
        n = range(1, len(p))
        picks = [i for i in n if p[i][0] < p[i - 1][0]]
        steps = [i for i in n if p[i][1] < p[i - 1][1] and p[i][0] >= p[i - 1][0]]
        plays = [i for i in n if p[i][2] < p[i - 1][2]]
        return out, p, picks, steps, plays

    def on_grid(picks, steps, f, end):
        """Whether the steps are exactly the grid of each pick, at f times the
        beat: the last pick interval from 150 ms to 1.95 s, 499 ms before that."""
        beat, want, last = default, [], None
        for k, i in enumerate(picks):
            if last is not None and 0.15 * 32768 <= i - last < 1.95 * 32768:
                beat = i - last
            last = i
            stop = picks[k + 1] if k + 1 < len(picks) else end
            m = 1
            while i + m * beat * f < stop - 2:
                want.append(i + m * beat * f)
                m += 1
        return len(want) == len(steps) and all(abs(s - w) <= 2 for s, w in zip(steps, want))

    # Rate sets the step. On the phrase, each pick's grid has the step of the
    # last pick interval, and every fragment that plays starts on a step. The
    # phrase ends with a 1.05 s interval and a chord that freezes.
    x = phrase() + [0.0] * 32768 * 3
    for rate, f in zones:
        out, p, picks, steps, plays = grid((rate, 1.0, 0.0), x)
        assert on_picks([i / 32768 for i in picks]), 'picks at %s' % ['%.2f' % (i / 32768) for i in picks]
        assert abs((picks[-1] - picks[-2]) / 32768 - 1.05) < 0.01, 'last interval %.3f s' % ((picks[-1] - picks[-2]) / 32768)
        assert on_grid(picks, steps, f, len(x)), 'steps off the grid at Rate %.2f' % rate
        assert set(plays) <= set(steps), 'a fragment starts off the grid at Rate %.2f' % rate
        after = [i for i in steps if i > picks[-1] + 0.25 * 32768]
        assert len(after) >= 3 and abs(after[1] - after[0] - 1.05 * f * 32768) < 0.01 * 32768, 'step after the chord at Rate %.2f' % rate
        if f == 1 / 4:
            # The buffer freezes 0.25 s after a pick that no other pick
            # follows within 0.25 s.
            frz = [i / 32768 for i in range(1, len(p)) if p[i][0] >= frozen > p[i - 1][0]]
            assert on_freezes(frz), 'freezes at %s' % ['%.2f' % t for t in frz]
            # The freeze swells in: its gain pg squared is far lower 50 ms in
            # than 0.6 s in.
            t = int(frz[-1] * 32768)
            assert (p[t + 1638][3] / ONE) ** 2 < 0.3 * (p[t + 19661][3] / ONE) ** 2, 'the freeze starts at full level'
            # The freeze holds the chord after the guitar stops, then fades out
            # from 2 s to 3 s after the last pick. The arpeggio, a pick every
            # 220 ms, never freezes.
            last = picks[-1] / 32768
            assert secs(out, last + 1.5, 0.5) > 0.2 * secs(x, 5.0), 'the freeze fades too soon'
            assert secs(out, last + 3.2) < 0.01 * secs(out, last + 1.5, 0.5), 'the freeze has not ended 3.2 s after the pick'
            assert secs(out, 0.5, 1.0) < 0.1 * secs(x, 0.5, 1.0), 'sound during the arpeggio'

    # A 499 ms beat before the second pick, a 600 ms interval that sets the
    # beat, a double hit 100 ms later that is the same pick, and a 2.8 s pause
    # that keeps the beat.
    rng = random.Random(2)
    y = [0.0] * (6 * 32768)
    for t, f0 in ((0.05, 196), (0.65, 247), (0.75, 247), (3.55, 165)):
        listen.pluck(y, int(t * 32768), f0, 1.5, rng)
    k = listen.PEAK / max(map(abs, y))
    y = [v * k for v in y]
    _, _, picks, steps, _ = grid((0.1, 1.0, 0.0), y)
    assert [round(i / 32768, 2) for i in picks] == [0.05, 0.65, 3.55], 'picks at %s' % ['%.3f' % (i / 32768) for i in picks]
    want = [0.55, 1.25, 1.85, 2.45, 3.05, 4.15, 4.75, 5.35, 5.95]
    assert len(steps) == len(want) and all(abs(i - w * 32768) < 0.005 * 32768 for i, w in zip(steps, want)), 'steps at %s' % ['%.3f' % (i / 32768) for i in steps]

    # Each fragment lasts 15/16 of its step, at most 199 ms. The beat is
    # 499 ms before the second pick.
    for rate, f in zones:
        want = min(default * f * 15 / 16 / 32.768, 199.2)
        _, p = run(prog, (rate, 0.5, 0.5), [0.0] * 4, probe=(len_, inc))
        assert abs(p[-1][0] / ONE * 1000 - want) < 1, 'fragment %.1f ms at Rate %.2f' % (p[-1][0] / ONE * 1000, rate)
        assert abs(2 / (p[-1][1] / ONE) / 32.768 - want) < want * 0.01, 'phase step at Rate %.2f' % rate

    silence = [0.0] * 32768 * 8
    # Amount sets the odds that a fragment plays.
    for amount, lo, hi in ((0.0, 0.03, 0.2), (1.0, 0.7, 0.95)):
        _, _, _, steps, plays = grid((0.9, amount, 0.0), silence)
        share = len(plays) / len(steps)
        assert lo <= share <= hi, '%.2f of fragments play at Amount %.1f' % (share, amount)

    # X sets the odds of x0.5 and x2: none at zero, some of each at noon,
    # all at full, half each. An x2 fragment is half as long.
    for x_, want in ((0.0, {0}), (0.5, {0, 0x80, -0x100}), (1.0, {0x80, -0x100})):
        _, p, _, steps, plays = grid((0.63, 1.0, x_), silence)
        speeds = [p[i][4] for i in steps]
        assert set(speeds) == want, 'read steps %s at X %.1f' % (sorted(set(speeds)), x_)
        if x_ == 1.0:
            assert 0.35 < speeds.count(-0x100) / len(speeds) < 0.65, 'x2 share'
            for i in plays[:-1]:
                n = next(j for j in range(i, len(p)) if p[j][2] == MAX) - i
                want_n = 0.15625 * 32768 / (2 if p[i][5] else 1)
                assert abs(n - want_n) < 0.01 * want_n, 'fragment of %d samples at speed %d' % (n, p[i][4])


def check_tempostutter(prog):
    import listen
    e, c, rg, stp = REG0 + 2, REG0 + 12, REG0 + 14, REG0 + 17
    x = phrase()
    # Every pick of the phrase is caught once, on time.
    _, probed = run(prog, (1.0, 0.5, 0.0), x, probe=(e,))
    ts = rises(probed)
    assert on_picks(ts), 'catches at %s' % ['%.2f' % t for t in ts]
    # A phrase with known intervals. The first beat is 500 ms. A 2.2 s gap
    # keeps the 400 ms beat, a note 80 ms after another is ignored, and a
    # 1.8 s gap sets a 1.8 s beat.
    notes = (0.0, 0.4, 0.8, 3.0, 3.08, 4.8)
    caught = (0.0, 0.4, 0.8, 3.0, 4.8)
    rng = random.Random(2)
    y = [0.0] * (9 * 32768)
    for k, t in enumerate(notes):
        listen.pluck(y, int(t * 32768), listen.hz((52, 59, 64, 55, 62, 57)[k]), 2.0, rng)
    peak = max(map(abs, y))
    y = [v * 0.178 / peak for v in y]
    # Rate picks the step: a whole beat, a half, a third or a quarter. Each
    # repeat starts a whole number of steps after its pick, until the next pick.
    for rate, f in ((0.1, 1.0), (0.4, 1 / 2), (0.65, 1 / 3), (0.9, 1 / 4)):
        out, probed = run(prog, (rate, 1.0, 0.0), y, probe=(e, c, rg, stp))
        ts = rises(probed)
        assert len(ts) == 5 and all(0 <= t - n < 0.03 for t, n in zip(ts, caught)), 'catches at %s' % ['%.3f' % t for t in ts]
        reps = [i for i in range(1, len(probed)) if probed[i][1] > probed[i - 1][1]]
        want = []
        for k, t in enumerate(ts):
            beat = (0.5, ts[1] - ts[0], ts[2] - ts[1], ts[2] - ts[1], ts[4] - ts[3])[k]
            s, n = beat * f, 1
            end = ts[k + 1] if k + 1 < len(ts) else len(y) / 32768
            while t + n * s < end - 0.001:
                want.append(t + n * s)
                n += 1
        got = [i / 32768 for i in reps]
        assert len(got) == len(want) and all(abs(a - b) < 0.001 for a, b in zip(got, want)), \
            'repeats at Rate %.2f: %s, want %s' % (rate, ['%.3f' % v for v in got], ['%.3f' % v for v in want])
        # With no X every repeat plays at x1.
        assert all(probed[i][2] > 0 and probed[i][3] == 0 for i in reps), 'glitches with no X'
        if f == 1 / 2:
            # The first repeat after the second pick is the slice from 512
            # samples before the pick, at the input's level.
            p = int(ts[1] * 32768) - 512
            r = next(i for i in reps if i > p)
            seg = out[r + 600:r + 6000]
            lag_, ref = max(((d, x_) for d in range(-6, 7) for x_ in [y[p + 600 + d:p + 6000 + d]]),
                            key=lambda q: sum(a * b for a, b in zip(seg, q[1])))
            corr = sum(a * b for a, b in zip(seg, ref)) / math.sqrt(sum(a * a for a in seg) * sum(b * b for b in ref))
            assert abs(lag_) <= 3 and corr > 0.99, 'first repeat is the input %d samples off, correlation %.3f' % (lag_, corr)
            db = 20 * math.log10(rms(seg) / rms(ref))
            assert abs(db) < 0.5, 'first repeat at %.1f dB' % db
        if f == 1.0:
            # A 1.8 s step plays the 1 s slice and then rests.
            r = reps[-2]
            assert secs(out, r / 32768 + 0.1, 0.8) > 0.01 and secs(out, r / 32768 + 1.02, 0.7) < 1e-4, 'no rest after the slice'
    # Amount sets the repeats: they die out at noon and go on at full Amount.
    for amount, alive in ((0.5, False), (1.0, True)):
        out, probed = run(prog, (1.0, amount, 0.0), x + [0.0] * 32768 * 2, probe=(REG0 + 13,))
        assert (secs(out, 9.5) > 1e-3) == alive == holds(probed), 'repeats at Amount %.1f' % amount
    # One note repeats for 10 s. X sets the glitches. At full X about half the repeats glitch, a
    # third of them each as a dropout, x0.5 and x2. An x2 repeat is half as long.
    out, probed = run(prog, (1.0, 1.0, 1.0), y[:11000] + [0.0] * 32768 * 10, probe=(c, rg, stp))
    reps = [i for i in range(1, len(probed)) if probed[i][0] > probed[i - 1][0]]
    full = max(probed[i][0] for i in reps)
    kinds = [('drop' if probed[i][1] == 0 else 'half' if probed[i][2] == 0x80 else
              'x2' if probed[i][2] == -256 else 'x1') for i in reps]
    assert all(probed[i][0] * 2 == full for i, k in zip(reps, kinds) if k == 'x2'), 'x2 repeats are not half as long'
    share = {k: kinds.count(k) / len(kinds) for k in ('drop', 'half', 'x2', 'x1')}
    assert 0.35 < 1 - share['x1'] < 0.65 and all(0.08 < share[k] < 0.3 for k in ('drop', 'half', 'x2')), \
        'glitch shares %s of %d repeats' % (share, len(kinds))


def check_accentfreeze(prog):
    import listen
    cl = REG0 + 20

    def play(notes, secs):
        # Each note is (time, midi note, dB over a pick that peaks at -15 dBFS).
        y = [0.0] * int(secs * 32768)
        for k, (t, m, g) in enumerate(notes):
            z = [0.0] * len(y)
            listen.pluck(z, int(t * 32768), listen.hz(m), 1.5, random.Random(k))
            s = 0.178 * 10 ** (g / 20) / max(map(abs, z))
            y = [a + b * s for a, b in zip(y, z)]
        return y

    def opens(x, pots):
        # Each accent restarts the clear.
        _, p = run(prog, pots, x, probe=(cl,))
        return [round(i / 32768, 1) for i in range(1, len(p)) if p[i][0] > p[i - 1][0]]

    # Picks that vary by 1.5 dB, then one 9 dB harder. At noon the first pick
    # after silence and the hard one are accents, and the others are not. At
    # no Rate the hard one is not, and at full Rate most picks are, at most
    # one each 0.8 s.
    rng = random.Random(7)
    x = play([(0.5 + 0.5 * k, (40, 47, 52, 55, 59, 64)[k % 6], rng.uniform(-1.5, 1.5)) for k in range(8)] + [(4.6, 45, 9.0)], 5.0)
    assert opens(x, (0.5, 0.5, 0.5)) == [0.5, 4.6], 'noon accents at %s' % opens(x, (0.5, 0.5, 0.5))
    assert opens(x, (0.0, 0.5, 0.5)) == [0.5], 'no Rate accents at %s' % opens(x, (0.0, 0.5, 0.5))
    assert len(opens(x, (1.0, 0.5, 0.5))) >= 4, 'full Rate accents at %s' % opens(x, (1.0, 0.5, 0.5))
    # Silence after a note never counts as an accent.
    x = play([(0.3, 52, 0.0)], 1.0) + [0.0] * (3 * 32768)
    assert opens(x, (1.0, 0.5, 0.5)) == [0.3], 'silence accents at %s' % opens(x, (1.0, 0.5, 0.5))
    # Amount sets how long the pad lasts: at noon it holds within 6 dB over
    # 6 s, and at none it dies.
    x = play([(0.2, 52, 0.0)], 1.5) + [0.0] * (7 * 32768)
    for amount, frozen in ((0.5, True), (0.0, False)):
        out, _ = run(prog, (0.5, amount, 0.5), x)
        drop = 20 * math.log10(rms(out[2 * 32768:3 * 32768]) / (rms(out[-32768:]) + 1e-12))
        assert (drop < 6) == frozen, 'Amount %.1f drops %.0f dB in 6 s' % (amount, drop)
    # A hard click clears the old pad, and the click itself is too short to
    # freeze.
    x = play([(0.2, 52, 0.0)], 4.5)
    for i in range(64):
        x[3 * 32768 + i] = 0.5 if i % 2 == 0 else -0.5
    out, _ = run(prog, (0.5, 0.5, 0.5), x)
    cut = 20 * math.log10(rms(out[2 * 32768:int(2.9 * 32768)]) / (rms(out[4 * 32768:]) + 1e-12))
    assert cut > 40, 'the click cut the pad by only %.0f dB' % cut
    db = level_db(prog, (0.5, 0.5, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


def check_swarm(prog):
    settle = 3 * 32768  # the spacing starts at zero and glides to the knob

    def hits(pots):
        out, _ = run(prog, pots, [0.0] * settle + [0.5] + [0.0] * 32768)
        return [i for i, v in enumerate(out[settle:]) if abs(v) > 0.02]

    # Rate sets the spacing: the first tap is 150 ms back at none, 27 ms at
    # noon and 5 ms at full.
    for rate, want in ((0.0, 4915), (0.5, 896), (1.0, 164)):
        got = hits((rate, 0.0, 0.0))[0]
        assert abs(got - want) < want * 0.1, 'Rate %.1f: first tap at %d samples' % (rate, got)
    # Amount sets how many taps play: one at none, six at full. At zero Rate
    # each tap is a cluster of its own.
    for amount, want in ((0.0, 1), (0.5, 4), (1.0, 6)):
        h = hits((0.0, amount, 0.0))
        n = sum(1 for k in range(len(h)) if k == 0 or h[k] - h[k - 1] > 2000)
        assert n == want, 'Amount %.1f plays %d taps' % (amount, n)
    # The spacing glides: it takes most of a second to settle.
    _, p = run(prog, (0.0, 0.5, 0.5), [0.0] * 65536, probe=(REG0,))
    t90 = next(i for i, v in enumerate(p) if v[0] > 0.9 * p[-1][0]) / 32768
    assert 0.6 < t90 < 1.5, 'the spacing settles in %.2f s' % t90
    # X is the feedback: none ends after the last tap, noon keeps going.
    for x_, alive in ((0.0, False), (0.5, True)):
        out, _ = run(prog, (0.5, 0.5, x_), [0.0] * settle + [0.5] + [0.0] * 32768)
        tail = 20 * math.log10(rms(out[settle + 16384:]) + 1e-12)
        assert (tail > -90) == alive, 'X %.1f: tail after 0.5 s at %.0f dB' % (x_, tail)
    db = level_db(prog, (0.5, 0.5, 0.5), n=65536)
    assert abs(db - TARGET_DB) < 1.0, 'level at noon is %.1f dB' % db


CHECKS = {
    'swarm': check_swarm,
    'accentfreeze': check_accentfreeze,
    'tempostutter': check_tempostutter,
    'tempofreeze': check_tempofreeze,
    'julia': check_julia,
    'juliatri': check_julia,
    'juliasq': check_juliasq,
    'arp': check_arp,
    'ensemble': check_ensemble,
    'warble': check_warble,
    'phaser': check_phaser,
    'flanger': check_flanger,
    'harmonic': lambda prog: check_harmonic(prog, 0.4),
    'harmonictri': lambda prog: check_harmonic(prog, 0.2),
    'tremolo': lambda prog: check_tremolo(prog, 0.4),
    'tremolotri': lambda prog: check_tremolo(prog, 0.2),
    'slicer': check_slicer,
    'ratchet': check_ratchet,
    'vibe': check_vibe,
    'tape': check_tape,
    'detune': check_detune,
    'filter': check_filter,
    'warp': check_warp,
    'tunnel': check_tunnel,
    'hold': check_hold,
    'octavecloud': check_octavecloud,
    'octaveupcloud': check_octaveupcloud,
    'chance': check_chance,
    'shards': check_shards,
    'parting': check_parting,
    'backwash': check_backwash,
    'tide': check_tide,
    'catch': check_catch,
    'undertow': check_undertow,
    'splinter': check_splinter,
    'cloud': check_cloud,
    'notestutter': check_notestutter,
    'strum': check_strum,
    'roll': check_roll,
    'freezeshards': check_freezeshards,
    'chanceloop': check_chanceloop,
}


if __name__ == '__main__':
    for name in sys.argv[1:] or CHECKS:
        prog = load('patches/%s.asm' % name)
        CHECKS[name](prog)
        check_headroom(prog)
        print('%s: ok' % name)
