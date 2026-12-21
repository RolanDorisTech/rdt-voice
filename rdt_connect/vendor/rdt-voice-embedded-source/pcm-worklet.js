// RDT Voice - microphone PCM capture (AudioWorklet). Readiness is signaled on the
// first non-empty input quantum; audio data remains batched to limit message overhead.
class RdtPcmCapture extends AudioWorkletProcessor {
  constructor() { super(); this.size = 8192; this.buf = new Float32Array(this.size); this.n = 0; this.readySent = false; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch && ch.length > 0) {
      if (!this.readySent) {
        this.readySent = true;
        this.port.postMessage({type:"capture-ready", frameCount:ch.length});
      }
      let o = 0;
      while (o < ch.length) {
        const c = Math.min(ch.length - o, this.size - this.n);
        this.buf.set(ch.subarray(o, o + c), this.n);
        this.n += c; o += c;
        if (this.n === this.size) {
          // Transfer the completed batch instead of cloning its full backing buffer.
          const batch=this.buf;
          this.buf=new Float32Array(this.size);
          this.port.postMessage(batch,[batch.buffer]);
          this.n=0;
        }
      }
    }
    return true;
  }
}
registerProcessor("rdt-pcm-capture", RdtPcmCapture);
