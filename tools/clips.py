"""Render the clips that the catalogue's cards play, into docs/audio/.

A visitor has no simulator, so the site plays files. Each card gets the
guitar clip of tools/listen.py through its patch with the knobs at noon and
at each preset. dry.m4a is the same clip without a patch.

guide.site_clips() names each file by a hash of the patch's code and the knob
settings. This script renders the files that are missing and deletes the
files that no card plays. The hash does not cover the guitar clip or
tools/fv1sim.py, so delete docs/audio/ after a change to either.

`make docs` runs it. A full render takes a few minutes. It needs macOS for
afconvert.
"""
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guide
import listen

AUDIO = Path('docs/audio')


def render(job):
    name, key, knobs = job
    with tempfile.TemporaryDirectory() as tmp:
        wav, m4a = Path(tmp, 'clip.wav'), Path(tmp, 'clip.m4a')
        wav.write_bytes(listen.render(key, 'guitar', *knobs))
        subprocess.run(['afconvert', '-f', 'm4af', '-d', 'aac@44100', '-b', '64000', str(wav), str(m4a)], check=True)
        # A clip that exists is never rendered again, so only a whole file may get the name.
        part = AUDIO / (name + '.part')
        part.write_bytes(m4a.read_bytes())
        part.replace(AUDIO / name)
    return name


def main():
    AUDIO.mkdir(exist_ok=True)
    jobs = [(f, p['key'], k) for p in guide.patches() for _, f, k in guide.site_clips(p)]
    jobs.append(('dry.m4a', 'julia', (0.5, 0.5, 0.5, 0.0)))  # Mix at 0 plays the guitar alone
    for old in {f.name for f in AUDIO.glob('*.m4a')} - {j[0] for j in jobs}:
        (AUDIO / old).unlink()
    with ProcessPoolExecutor() as pool:
        for name in pool.map(render, [j for j in jobs if not (AUDIO / j[0]).exists()]):
            print(name)


if __name__ == '__main__':
    main()
