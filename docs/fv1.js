// The FV-1 in the browser. A patch runs here while the visitor turns its knobs.
//
// This is tools/fv1sim.py in JavaScript, and it must give the same samples.
// tools/check_web.py compares the two. Every product fits in the 53 bits that
// a JavaScript number holds exactly, so Math.floor does what >> does in Python.
//
// The page loads this file as an AudioWorklet, and tools/check_web.py loads it
// in Node.

const ONE = 1 << 23, MAX = ONE - 1, MIN = -ONE;
const POT0 = 0x10, POT1 = 0x11, POT2 = 0x12, ADCL = 0x14, ADCR = 0x15, DACL = 0x16, ADDR_PTR = 0x18;

const sat = v => v > MAX ? MAX : v < MIN ? MIN : v;
const sext = (v, bits) => v << (32 - bits) >> (32 - bits);
const pot = p => Math.min(Math.trunc(p * ONE), MAX);

function decode(word) {
  const op = word & 0x1F;
  if (op <= 3) return [op, op === 1 ? 0 : word >>> 5 & 0x7FFF, sext(word >>> 21, 11)];  // rda rmpa wra wrap
  if ([4, 5, 6, 9, 10].includes(op)) return [op, word >>> 5 & 0x3F, sext(word >>> 16, 16)];  // rdax rdfx wrax maxx mulx
  if ([11, 12, 13].includes(op)) return [op, sext(word >>> 5 & 0x7FF, 11) * 8192, sext(word >>> 16, 16)];  // log exp sof
  if ([14, 15, 16].includes(op)) return [op, word >>> 8, 0];  // and or xor
  if (op === 17) return [op, word >>> 27, word >>> 21 & 0x3F];  // skp
  throw new Error('instruction 0x' + (word >>> 0).toString(16) + ' is not simulated');
}

export class FV1 {
  constructor(words) {
    this.prog = words.map(decode);
    this.regs = new Int32Array(64);
    this.mem = new Int32Array(32768);
    this.ptr = 0;
    this.first = true;
  }

  // The knobs in the pedal's order, each from 0 to 1.
  turn(rate, x, amount) {
    this.regs[POT0] = pot(rate);
    this.regs[POT1] = pot(x);
    this.regs[POT2] = pot(amount);
  }

  // One sample in, one sample out, both as floats.
  step(input) {
    const { prog, regs, mem, ptr } = this;
    regs[ADCL] = regs[ADCR] = sat(Math.trunc(input * ONE));
    let acc = 0, pacc = 0, lr = 0;
    for (let pc = 0; pc < prog.length;) {
      const ins = prog[pc++], op = ins[0], a = ins[1], c = ins[2];
      const prev = acc;
      switch (op) {
        case 0:  // rda
          lr = mem[a + ptr & 0x7FFF];
          acc = sat(acc + Math.floor(lr * c / 512));
          break;
        case 1:  // rmpa
          lr = mem[(regs[ADDR_PTR] >> 8 & 0x7FFF) + ptr & 0x7FFF];
          acc = sat(acc + Math.floor(lr * c / 512));
          break;
        case 2:  // wra
          mem[a + ptr & 0x7FFF] = acc;
          acc = sat(Math.floor(acc * c / 512));
          break;
        case 3:  // wrap
          mem[a + ptr & 0x7FFF] = acc;
          acc = sat(Math.floor(acc * c / 512) + lr);
          break;
        case 4:  // rdax
          acc = sat(acc + Math.floor(regs[a] * c / 16384));
          break;
        case 5:  // rdfx
          acc = sat(Math.floor((acc - regs[a]) * c / 16384) + regs[a]);
          break;
        case 6:  // wrax
          regs[a] = acc;
          acc = sat(Math.floor(acc * c / 16384));
          break;
        case 9:  // maxx
          acc = Math.max(Math.abs(Math.floor(regs[a] * c / 16384)), Math.abs(acc));
          break;
        case 10:  // mulx
          acc = sat(Math.floor(acc * regs[a] / ONE));
          break;
        case 11: {  // log
          const l2 = acc ? Math.log2(Math.abs(acc) / ONE) : -16;
          acc = sat(Math.floor(c / 16384 * Math.max(l2, -16) / 16 * ONE) + a);
          break;
        }
        case 12:  // exp
          acc = sat(Math.floor(c / 16384 * 2 ** (16 * acc / ONE) * ONE) + a);
          break;
        case 13:  // sof
          acc = sat(Math.floor(acc * c / 16384) + a);
          break;
        case 14: acc = sext(acc & a, 24); break;
        case 15: acc = sext(acc | a, 24); break;
        case 16: acc = sext(acc ^ a, 24); break;
        case 17: {  // skp
          const flags = (acc < 0 ? 1 : 2) | (acc === 0 ? 4 : 0) | (acc < 0 !== pacc < 0 ? 8 : 0) | (this.first ? 0 : 16);
          if ((a & flags) === a) pc += c;
          break;
        }
      }
      if (op !== 17) pacc = prev;
    }
    this.ptr = ptr - 1 & 0x7FFF;
    this.first = false;
    return regs[DACL] / ONE;
  }
}

// Loops a clip through one patch. Messages from the page set the clip, the
// knobs or the patch, and a new patch starts the clip from its beginning.
if (typeof registerProcessor === 'function') {
  registerProcessor('fv1', class extends AudioWorkletProcessor {
    constructor() {
      super();
      this.knobs = [0.5, 0.5, 0.5, 0.5];
      this.port.onmessage = ({ data }) => {
        if (data.gain) this.gain = data.gain;
        if (data.clip) { this.clip = data.clip; this.at = 0; }
        if (data.knobs) this.knobs = data.knobs;
        if (data.words || data.stop) this.chip = null;
        if (!data.words) return;
        try {
          this.chip = new FV1(data.words);
        } catch (err) {
          this.port.postMessage({ error: err.message });
        }
        this.at = 0;
        this.mix = this.knobs[3];
      };
    }

    process(_, [[out]]) {
      if (!this.chip || !this.clip) return true;
      const [rate, x, amount, mix] = this.knobs;
      this.chip.turn(rate, x, amount);
      for (let i = 0; i < out.length; i++) {
        const dry = this.clip[this.at];
        this.at = (this.at + 1) % this.clip.length;
        this.mix += (mix - this.mix) * 0.002;  // a jump in Mix would click
        out[i] = Math.max(-1, Math.min(1, this.gain * ((1 - this.mix) * dry + this.mix * this.chip.step(dry))));
      }
      return true;
    }
  });
}
