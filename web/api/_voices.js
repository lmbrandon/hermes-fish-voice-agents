// Voices offered in the picker. Ids are Fish voice model ids (fish.audio > Voices > a voice > id in the URL).
// "default" uses the voice set on the agent. Override with a VOICES env var: JSON [{"id","name","note"}].
const BUILT_IN = [
  { id: "default", name: "Agent default", note: "Whatever the agent is set to" },
  { id: "92043c137df543c2af5f83bdbed2f27b", name: "Bobby", note: "Southern, warm, relaxed" },
  { id: "389037d7d2824a97a110e54e43942c15", name: "Waylon", note: "Southern, deep, calm storyteller" },
  { id: "1ce2e1095a174630acd39dd6f6c92a47", name: "Friendly Casual Male", note: "Young, relaxed, conversational" },
  { id: "9a3a69c63dbc4774ac41b03945229dc8", name: "Alistair", note: "British, natural, warm" },
];

export function voices() {
  try {
    const custom = JSON.parse(process.env.VOICES || "null");
    if (Array.isArray(custom) && custom.length) return [{ id: "default", name: "Agent default", note: "" }, ...custom];
  } catch {}
  return BUILT_IN;
}
