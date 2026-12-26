export let audioContext: AudioContext | undefined
export function prepareRestSound() {
  if (typeof AudioContext === 'undefined') return
  audioContext ??= new AudioContext()
  void audioContext.resume().catch(() => {})
}
