"""Check that docs/fv1.js gives the same samples as tools/fv1sim.py.

The simulator was compared with recordings of a real pedal. The site runs a
JavaScript version of it, so a difference between the two would make the site
wrong without any other check failing. This file plays the guitar clip
through both, at two knob settings, and compares every sample.

Run it for every patch, or name patches: `python3 tools/check_web.py parting`.
It needs Node.
"""
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fv1sim
import guide
import listen

SECONDS = 3
SETTINGS = ((0.5, 0.5, 0.5), (0.9, 0.2, 0.8))  # Rate, X, Amount
NODE = '''
import { FV1 } from './docs/fv1.js';
let text = '';
for await (const part of process.stdin) text += part;
const { words, knobs, xs } = JSON.parse(text);
const chip = new FV1(words);
chip.turn(...knobs);
console.log(JSON.stringify(xs.map(x => chip.step(x))));
'''


def compare(key):
    xs = listen.clip_samples('guitar')[:SECONDS * listen.FS]
    words = guide.words(key)
    prog = [fv1sim.decode(w) for w in words]
    for rate, x, amount in SETTINGS:
        want, _ = fv1sim.run(prog, (rate, amount, x), xs)
        r = subprocess.run(['node', '--input-type=module', '-e', NODE], check=True, capture_output=True, text=True,
                           input=json.dumps({'words': words, 'knobs': (rate, x, amount), 'xs': xs}))
        got = json.loads(r.stdout)
        wrong = [i for i, (a, b) in enumerate(zip(want, got)) if a != b]
        if wrong or len(got) != len(want):
            return key, 'differs at %d samples, first at %s' % (len(wrong), wrong[:1])
    return key, None


if __name__ == '__main__':
    keys = sys.argv[1:] or [p['key'] for p in guide.patches()]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(compare, keys))
    for key, problem in results:
        print('%s: %s' % (key, problem or 'the same samples'))
    sys.exit(any(problem for _, problem in results))
