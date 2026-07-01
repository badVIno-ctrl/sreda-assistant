// AudioWorklet processor: режет вход на кадры по 30мс при 16кГц = 480 семплов,
// конвертирует Float32 → PCM16 LE и отправляет в main thread.
//
// Использование:
//   const ctx = new AudioContext({ sampleRate: 16000 });
//   await ctx.audioWorklet.addModule('/static/pcm-worklet.js');
//   const node = new AudioWorkletNode(ctx, 'pcm-worklet');
//   node.port.onmessage = (e) => sendToServer(e.data); // ArrayBuffer длиной 960 байт

class PCMWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frameSize = 480; // 30мс @ 16кГц
    this.buffer = new Float32Array(0);
  }

  // Конкатенация Float32Array
  _concat(a, b) {
    const out = new Float32Array(a.length + b.length);
    out.set(a, 0);
    out.set(b, a.length);
    return out;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;
    const channel = input[0]; // моно
    if (!channel) return true;

    this.buffer = this._concat(this.buffer, channel);

    while (this.buffer.length >= this.frameSize) {
      const frame = this.buffer.subarray(0, this.frameSize);
      this.buffer = this.buffer.subarray(this.frameSize);

      // Float32 → Int16 LE
      const pcm = new Int16Array(this.frameSize);
      for (let i = 0; i < this.frameSize; i++) {
        let s = Math.max(-1, Math.min(1, frame[i]));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
      }
      // отдаём в main thread — ArrayBuffer (transfer ownership = быстро)
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}

registerProcessor('pcm-worklet', PCMWorklet);
